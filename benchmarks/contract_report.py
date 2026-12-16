"""Score matched Phase 16 restores. Export digests and counts only."""

import argparse
import hashlib
import json
from itertools import zip_longest
from pathlib import Path

from contract_trial import ARMS, workload
from engine_contract import TOKENIZER, check
from fleet_calibration import sha
from fleet_report import write
from pressure_cases import digest
from report import percentile
from split_report import manifest


def read(path):
    return json.loads(path.read_bytes())


def difference(a, b):
    return next((i for i, (x, y) in enumerate(zip_longest(a, b), 1) if x != y), None)


def timing(row):
    events = row["events"]
    visible = [e["ms"] for e in events if e["text"]]
    times = [e["ms"] for e in events]
    check(
        visible
        and times == sorted(times)
        and row["frontend_ms"] <= times[0] <= times[-1] <= row["ms"]
        and row["text"] == "".join(e["text"] for e in events),
        "Invalid stream",
    )
    ids = [x for e in events for x in e["ids"]]
    arrivals = [e["ms"] for e in events for _ in e["ids"]]
    usage = row["usage"]
    count = usage["completion_tokens"]
    check(count > 0 and row["reason"] in ("stop", "length"), "Invalid terminal usage")
    check(not ids or len(ids) == count, "Token delta count drift")
    check(
        usage.get("total_tokens", usage["prompt_tokens"] + count) == usage["prompt_tokens"] + count,
        "Invalid total",
    )
    hit = usage.get(
        "cached_tokens", (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
    )
    check(hit is None or 0 <= hit <= usage["prompt_tokens"], "Impossible cache hit")
    return dict(
        frontend_ms=row["frontend_ms"],
        first_ms=visible[0],
        gap_ms=visible[1] - visible[0] if len(visible) > 1 else None,
        first_id_ms=arrivals[0] if arrivals else None,
        id_gap_ms=arrivals[1] - arrivals[0] if len(arrivals) > 1 else None,
        ms=row["ms"],
        chunks=len(visible),
        cached=hit,
        output_tokens=count,
        returned_ids=len(ids),
        reason=row["reason"],
        engine_bytes=row["engine_bytes"],
        contract_bytes=row["contract_bytes"],
    )


def violation(text, offer):
    """Classify a failed exact match without publishing the generated argument."""
    if offer.form == "choice":
        return "unlisted_choice"
    try:
        obj = json.loads(text)
    except ValueError:
        return "malformed_json"
    if offer.form == "tool":
        if not isinstance(obj, dict) or obj.get("name") != "choose_action":
            return "wrong_tool"
        obj = obj.get("arguments")
    if not isinstance(obj, dict) or not isinstance(obj.get("action"), str):
        return "missing_action"
    if obj["action"] in offer.answers.values():
        return "other_format"
    return "code_for_name" if obj["action"] in ("A", "B", "C", "D") else "unlisted_action"


def output_ids(row):
    return [i for e in row["events"] for i in e["ids"]]


def score(row, baseline, offer, ref):
    key = (offer.index, offer.form)
    check(all((x["index"], x["form"]) == key for x in (row, baseline, ref)), "Unpaired offer")
    check(row["usage"]["prompt_tokens"] == ref["tokens"], "Input length drift")
    if row["prompt"] is not None:
        check(digest(row["prompt"]) == ref["sha"], "Returned prompt differs")
    check(ref.get("server_sha", ref["sha"]) == ref["sha"], "Server tokenizer differs")
    timing_data = timing(row)
    output = row["text"]
    parsed = offer.answers.get(output)
    fixed = offer.form == "stream"
    if fixed:
        check(timing_data["output_tokens"] == 24 and row["reason"] == "length", "Stream truncated")
    valid = fixed or parsed is not None
    correct = fixed or parsed in offer.acceptable
    ids = [output_ids(r) for r in (baseline, row)]
    id_match = all(ids)
    return dict(
        index=offer.index,
        form=offer.form,
        tier=offer.tier,
        budget=offer.budget,
        tokens=ref["tokens"],
        prompt_sha=ref["sha"],
        tokenize_match=int("server_sha" in ref),
        returned_prompt=int(row["prompt"] is not None),
        output_sha=hashlib.sha256(output.encode()).hexdigest(),
        valid=int(valid),
        violation=None if valid else violation(output, offer),
        correct=int(correct),
        win=int(correct and row["ms"] <= offer.budget),
        first_character_difference=difference(baseline["text"], output),
        comparable_ids=int(id_match),
        first_id_difference=difference(*ids) if id_match else None,
        stop_match=int(row["reason"] == baseline["reason"]),
        count_match=int(timing_data["output_tokens"] == baseline["usage"]["completion_tokens"]),
        **timing_data,
    )


def summarize(rows, elapsed):
    def tail(field):
        return percentile([r[field] for r in rows if r[field] is not None], 0.95)

    wins = sum(r["win"] for r in rows)
    hits = [r["cached"] for r in rows if r["cached"] is not None]
    return dict(
        offers=len(rows),
        valid=sum(r["valid"] for r in rows),
        correct=sum(r["correct"] for r in rows),
        wins=wins,
        seconds=elapsed,
        useful_s=wins / elapsed,
        p95_first_ms=tail("first_ms"),
        p95_ms=tail("ms"),
        p95_gap_ms=tail("gap_ms"),
        p95_first_id_ms=tail("first_id_ms"),
        p95_id_gap_ms=tail("id_gap_ms"),
        gaps=sum(r["gap_ms"] is not None for r in rows),
        p95_frontend_ms=tail("frontend_ms"),
        hits_reported=len(hits),
        cached_tokens=sum(hits) if hits else None,
        engine_bytes=sum(r["engine_bytes"] for r in rows),
        contract_bytes=sum(r["contract_bytes"] for r in rows),
        text_matches=sum(r["first_character_difference"] is None for r in rows),
        same_stop=sum(r["stop_match"] for r in rows),
        same_count=sum(r["count_match"] for r in rows),
        comparable_ids=sum(r["comparable_ids"] for r in rows),
        id_differences=sum(r["first_id_difference"] is not None for r in rows),
    )


def checks(root, engine):
    grammars = {tuple(o.answers): o for o in workload(0) if o.answers}
    for i, offer in enumerate(grammars.values()):
        rows = read(root / f"grammar-{i}.json")
        check(
            len(rows) == 2
            and all(r["arm"] == "tokens" and r["text"] in offer.answers for r in rows),
            "Invalid first-use/reuse probe",
        )
        for name, row in zip(("first", "reuse"), rows, strict=True):
            yield dict(
                engine=engine,
                case=name,
                index=i,
                form=offer.form,
                arm="tokens",
                legal=1,
                drained_ms=None,
                **timing(row),
            )
    for arm in ARMS:
        row = read(root / f"challenge-{arm}.json")
        legal = row["text"] in ("A", "B")
        check(arm == "bare" or legal, "Grammar challenge failed")
        yield dict(
            engine=engine,
            case="challenge",
            index=-1,
            form=row["form"],
            arm=arm,
            legal=int(legal),
            drained_ms=None,
            **timing(row),
        )
        if arm != "bare":
            c = read(root / f"cancel-{arm}.json")
            check(
                c["partial"]["reason"] == "disconnect"
                and c["partial"]["usage"] is None
                and c["drained_ms"] >= c["ms"] > c["follow"]["ms"],
                "Disconnect failure",
            )
            yield dict(
                engine=engine,
                case="follow",
                index=-1,
                form=c["follow"]["form"],
                arm=arm,
                legal=int(c["follow"]["text"] in next(workload(0)).answers),
                drained_ms=c["drained_ms"],
                **timing(c["follow"]),
            )


def restore(runs):
    seen = set()
    for run in runs:
        for role, engine in (("trial", "vllm"), ("peer", "sglang")):
            out = run / role / "out"
            manifest(out)
            check(
                (out / "source-sha256.txt").read_text().strip() == sha(run / "source.tar.gz"),
                "Source mismatch",
            )
            if not (out / engine).is_dir() or (out / "exit-code.txt").read_text().strip() != "0":
                continue
            check(engine not in seen, "Duplicate scored engine")
            seen.add(engine)
            check(
                "NVIDIA L4" in (out / "gpu.txt").read_text()
                and (out / "model.sha256").read_text().split()[0] == TOKENIZER
                and all(
                    (out / f).read_bytes() == (Path("serving") / f).read_bytes()
                    for f in ("models.env", "phase10.env")
                ),
                "Build drift",
            )
            versions = read(out / engine / "versions.json")
            check(versions[engine] == {"vllm": "0.35.0", "sglang": "1.0.0"}[engine], "Engine drift")
            yield engine, out / engine
    check(seen == {"vllm", "sglang"}, "Incomplete contract matrix")


def reduce_trials(runs, dest):
    samples, summary, controls = [], [], []
    prompts = {}
    paired = {}
    for engine, root in restore(runs):
        controls.extend(checks(root, engine))
        for kind, subset in (("decision", slice(None, -4)), ("stream", slice(-4, None))):
            for arm in ARMS:
                group = dict(engine=engine, kind=kind, arm=arm)
                pool = []
                elapsed = 0
                for rep in range(3):

                    def load(a, rep=rep, kind=kind, root=root):
                        return read(root / f"{kind}-{rep}-{a}.json")

                    baseline = load("chat")["rows"]
                    block = load(arm)
                    refs = read(root / f"inputs-{rep}.json")[subset]
                    offers = list(workload(rep))[subset]
                    batch = []
                    for row, base, offer, ref in zip(
                        block["rows"], baseline, offers, refs, strict=True
                    ):
                        key = (rep, offer.index, offer.form)
                        check(
                            prompts.setdefault(key, ref["sha"]) == ref["sha"] and row["arm"] == arm,
                            "Different engine inputs",
                        )
                        batch.append(dict(**group, repeat=rep, **score(row, base, offer, ref)))
                        if arm == "tokens":
                            paired.setdefault(key, {})[engine] = row
                    check(sum(r["ms"] for r in batch) <= block["ms"], "Overlapping serial requests")
                    seconds = block["ms"] / 1000
                    summary.append(dict(**group, repeat=rep, **summarize(batch, seconds)))
                    elapsed += seconds
                    pool.extend(batch)
                samples.extend(pool)
                summary.append(dict(**group, repeat="all", **summarize(pool, elapsed)))
    dest.mkdir(exist_ok=True, parents=True)
    comparisons = []
    for (rep, index, form), pair in paired.items():
        a, b = pair["vllm"], pair["sglang"]
        left, right = output_ids(a), output_ids(b)
        check(left and right, "Missing native output IDs")
        comparisons.append(
            dict(
                repeat=rep,
                index=index,
                form=form,
                first_id_difference=difference(left, right),
                first_character_difference=difference(a["text"], b["text"]),
                same_stop=int(a["reason"] == b["reason"]),
                same_count=int(len(left) == len(right)),
            )
        )
    for name, rows in (
        ("offers", samples),
        ("summary", summary),
        ("controls", controls),
        ("cross-engine", comparisons),
    ):
        write(dest / f"{name}.csv", rows)
    print("Verified", len(samples), "offers and", len(controls), "controls")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("runs", type=Path, nargs="+")
    args = parser.parse_args()
    reduce_trials(args.runs, args.dest)
