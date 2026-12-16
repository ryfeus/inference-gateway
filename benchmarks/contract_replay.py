"""Offline Phase 16 replay. Archive paths are optional for a portable CPU rerun."""

import argparse
import csv
import gzip
import json
from dataclasses import replace
from pathlib import Path

from decision_cases import CODES, completion_prompt, fingerprint
from engine_contract import REVISION, TOKENIZER, VOCAB, Dispatch, Stream, adapter, check, translate
from fleet_report import write
from gateway_trial import cases, prepare
from prefill_contention import payloads
from pressure_cases import digest
from sglang_report import read, sha, verify

TEN = Path("results/2026-12-11-l4-sglang")
ELEVEN = Path("results/2026-12-11-l4-unified-gateway")
FOURTEEN = Path("results/2026-12-12-l4-disaggregation")
REFERENCE = Path("results/2026-12-12-engine-contract/references.json")


def verify_inputs(archives):
    ten, eleven, closed, fourteen = archives
    s = read(TEN / "provenance.json")
    check(
        s["build"]["tokenizer_sha256"] == TOKENIZER and s["build"]["GEN_REV"] == REVISION,
        "SGLang profile drift",
    )
    verify(ten, s["private_archives"][0]["manifest_sha256"])
    gateway = read(ELEVEN / "provenance.json")
    check(gateway["models"]["GEN_REV"] == REVISION, "Gateway model drift")
    check(
        sha(closed) == gateway["private_archives"][0]["closed_manifest_sha256"],
        "Wrong closed manifest",
    )
    for line in closed.read_text().splitlines():
        expected, name = line.split("  ", 1)
        path = (eleven / name).resolve()
        check(
            path.is_relative_to(eleven.resolve()) and sha(path) == expected,
            "Gateway checksum drift",
        )
    check(
        any(line.endswith("  ./chat.jsonl") for line in closed.read_text().splitlines()),
        "Missing chats",
    )
    verify(
        fourteen,
        read(FOURTEEN / "provenance.json")["private_archives"][1]["workers"]["trial"][
            "manifest_sha256"
        ],
    )
    return sorted(
        {
            r["request"]
            for line in (eleven / "chat.jsonl").read_text().splitlines()
            for r in json.loads(line)["rows"]
        }
    )


def archived_streams(archives, requests):
    ten, _, _, fourteen = archives
    result = []
    for rep in range(3):
        for condition, group in (("quiet", "quiet"), ("mixed", "burst")):
            baseline = {}
            for arm in ("balanced", "separate", "mixed"):
                if arm == "balanced":
                    with gzip.open(fourteen / f"balanced-{rep}" / (group + ".json.gz")) as f:
                        batch = [r for r in json.load(f)["rows"] if r["kind"] == "stream"]
                else:
                    batch = read(ten / arm / f"c4-r{rep}-{condition}" / "streams.json")[
                        "incumbents"
                    ]
                check(len(batch) == 4, "Missing active stream")
                for i, r in enumerate(batch):
                    req = requests[rep, i]
                    check(r["sha"] == digest(req.prompt), "Wrong prompt")
                    stream = Stream(req)
                    tick = 0
                    # The archives contain ordered deltas, without native offset fields.
                    for e in r["events"]:
                        check(tick <= e["ms"] <= r["latency_ms"], "Nonmonotone stream")
                        stream.append(len(stream.ids), e["ids"])
                        tick = e["ms"]
                    usage = r["usage"] if arm == "balanced" else r["meta"]
                    tokens = stream.finish(usage["prompt_tokens"], usage["completion_tokens"])
                    if arm == "balanced":
                        baseline[i] = tokens
                    first_difference = next(
                        (
                            j
                            for j, (a, b) in enumerate(zip(baseline[i], tokens, strict=True), 1)
                            if a != b
                        ),
                        None,
                    )
                    result.append(
                        dict(
                            arm=arm,
                            repeat=rep,
                            condition=condition,
                            index=i,
                            prompt_sha=r["sha"],
                            output_sha=digest(tokens),
                            first_difference_from_balanced=first_difference,
                            count=len(tokens),
                            events=len(r["events"]),
                        )
                    )
    return result


def compact(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def measure(case, payload, job):
    wire = job.dump()
    check(Dispatch.load(wire) == job, "Lossy contract serialization")
    req = job.request
    v = adapter("vllm", req)
    s = adapter("sglang", req)
    check(
        tuple(v["prompt"]) == tuple(s["input_ids"]) == req.prompt
        and v["max_tokens"] == s["sampling_params"]["max_new_tokens"] == req.max_tokens
        and v["temperature"] == s["sampling_params"]["temperature"] == req.temperature
        and v["ignore_eos"] == s["sampling_params"]["ignore_eos"] == req.ignore_eos,
        "Lost sampling field",
    )
    return dict(
        case=case,
        tier=job.tier,
        budget_ms=job.budget_ms,
        api_sha=fingerprint(payload),
        prompt_sha=digest(req.prompt),
        tokens=len(req.prompt),
        chat_bytes=len(compact(payload).encode()),
        ids_json_bytes=len(compact(req.prompt).encode()),
        ids_uint32_bytes=4 * len(req.prompt),
        contract_bytes=len(wire),
    )


def constraints(job, keys, encode):
    """Use the same prompt across three languages to isolate out-of-band restrictions."""
    choices = list(CODES[: len(keys)])
    languages = {
        "choice": choices,
        "object": [compact(dict(action=k)) for k in keys],
        "tool": [compact(dict(name="choose_action", arguments=dict(action=k))) for k in keys],
    }
    for name, strings in languages.items():
        grammar = tuple(tuple(encode(t)) for t in strings)
        req = replace(job.request, grammar=grammar, max_tokens=max(map(len, grammar)))
        changed = replace(job, request=req)
        check(Dispatch.load(changed.dump()) == changed and changed != job, "Constraint lost")
        check(changed.prefix_key(64) == job.prefix_key(64), "Unchanged prompt lost shared prefix")
        if name == "choice":
            check(
                req.max_tokens == 1
                and adapter("vllm", req)["allowed_token_ids"] == [p[0] for p in grammar],
                "Choice mask mismatch",
            )
        illegal = 0
        for path in grammar:
            stream = Stream(req)
            for offset, token in enumerate(path):
                mask = req.allowed(path[:offset])
                bad = next(i for i in range(VOCAB) if i not in mask)
                try:
                    stream.append(offset, [bad])
                except ValueError as e:
                    check(str(e) == "Out-of-grammar token", "Unexpected mask failure")
                    illegal += 1
                else:
                    raise ValueError("Illegal token accepted")
                stream.append(offset, [token])
            check(stream.finish(len(req.prompt), len(path)) == path, "Legal path failed")
        yield dict(
            grammar=name,
            alternatives=len(grammar),
            negative_steps=illegal,
            contract_bytes=len(changed.dump()),
        )


def run(dest, tokenizer, archives):
    from tokenizers import Tokenizer

    check(sha(tokenizer) == TOKENIZER, "Unexpected tokenizer")
    tok = Tokenizer.from_file(str(tokenizer))
    check(tok.get_vocab_size() == VOCAB, "Vocabulary drift")

    def encode(s):
        return tok.encode(s, add_special_tokens=False).ids

    logs, checks, requests = [], [], {}
    for i, case in enumerate(cases()):
        _, payload = prepare("chat", case, {})
        prompt = completion_prompt(
            dict(state=case["state"], questions={"action": case["question"]})
        )
        second = dict(payload, prompt=prompt)
        content = second.pop("messages")[0]["content"]
        req = translate(payload, encode)
        check(
            translate(second, encode) == req and tuple(encode(prompt)) == req.prompt,
            "API translation drift",
        )
        check(tuple(encode(content)) != req.prompt, "Missing-template control failed")
        job = Dispatch(req, case["kind"], case["deadline"], "lab")
        logs.append(measure(f"decision-{i}", payload, job))
        checks.extend(
            dict(case=i, **r) for r in constraints(job, case["question"]["criteria"], encode)
        )
    check(len(logs) == 48 and len(checks) == 144, "Decision fixture drift")
    for rep in range(3):
        for i, payload in enumerate(payloads(4, rep)[0]):
            job = Dispatch(translate(payload, encode), "interactive", 12000, "lab")
            requests[rep, i] = job.request
            logs.append(measure(f"stream-{rep}-{i}", payload, job))
    if archives:
        refs = dict(chat=verify_inputs(archives), streams=archived_streams(archives, requests))
    else:
        refs = read(REFERENCE)
    check(sorted(r["api_sha"] for r in logs[:48]) == refs["chat"], "Unmatched gateway inputs")
    with (FOURTEEN / "offers.csv").open() as f:
        actual = {
            (int(r["repeat"]), r["group"], int(r["seq"])): r
            for r in csv.DictReader(f)
            if r["arm"] == "balanced" and r["kind"] == "stream"
        }
    seen = set()
    for r in refs["streams"]:
        key = r["repeat"], r["index"]
        identity = (r["arm"], r["condition"], *key)
        check(
            identity not in seen
            and r["arm"] in ("balanced", "separate", "mixed")
            and r["condition"] in ("quiet", "mixed"),
            "Duplicate or invalid reference",
        )
        seen.add(identity)
        check(
            r["prompt_sha"] == digest(requests[key].prompt)
            and r["count"] == requests[key].max_tokens,
            "Archive mismatch",
        )
        old = actual[r["repeat"], "quiet" if r["condition"] == "quiet" else "burst", r["index"]]
        pos = r["first_difference_from_balanced"]
        check(
            old["input_sha"] == r["prompt_sha"]
            and (old["output_sha"] == r["output_sha"]) == (pos is None)
            and (pos is None or (r["arm"] != "balanced" and 1 <= pos <= r["count"])),
            "Phase 14 drift",
        )
    check(len(seen) == 72, "Incomplete streams")
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "references.json").write_text(json.dumps(refs, indent=2) + "\n")
    write(dest / "requests.csv", logs)
    write(dest / "constraints.csv", checks)
    print(len(logs), "requests,", len(seen), "stream references,", len(checks), "grammar checks")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("tokenizer", type=Path)
    parser.add_argument(
        "--archives", nargs=4, type=Path, metavar=("SGLANG", "GATEWAY", "CLOSED", "PAIR")
    )
    args = parser.parse_args()
    run(args.dest, args.tokenizer, args.archives)
