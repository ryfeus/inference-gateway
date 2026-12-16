"""Loopback chat versus frontend token dispatch, with a finite text grammar."""

import hashlib
import json
import re
import sys
import time
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path

import httpx
from decision_cases import CODES
from engine_contract import TOKENIZER, Dispatch, adapter, check, translate
from gateway_trial import cases, prepare
from prefill_contention import payloads
from pressure_cases import digest

ARMS = ("chat", "tokens", "bare")
SCOPE = "single-synthetic-owner"
PROFILE = "finite-text-v1"


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True)
class Offer:
    index: int
    form: str
    api: dict
    answers: dict
    acceptable: list
    tier: str
    budget: int


def workload(rep):
    pool = cases()
    for base in (0, 24):
        for i in (0, 4, 8, 12, 16, 18, 20, 22):
            case = pool[base + i]
            keys = list(case["question"]["criteria"])
            codes = dict(zip(CODES[: len(keys)], keys, strict=True))
            formats = {
                "choice": (codes, ""),
                "object": (
                    {compact(dict(action=k)): k for k in keys},
                    'Use the action name after the equals sign. Output only {"action":"NAME"}.',
                ),
                "tool": (
                    {
                        compact(dict(name="choose_action", arguments=dict(action=k))): k
                        for k in keys
                    },
                    "Use the action name after the equals sign. Output only "
                    '{"name":"choose_action","arguments":{"action":"NAME"}}.',
                ),
            }
            for form, (answers, instruction) in formats.items():
                _, api = prepare("chat", case, {})
                if instruction:
                    msg = api["messages"][0]
                    msg["content"] = instruction + "\n" + msg["content"].split("\n", 1)[1]
                api["max_tokens"] = 32
                yield Offer(
                    base + i, form, api, answers, case["acceptable"], case["kind"], case["deadline"]
                )
    for i, api in enumerate(payloads(4, rep)[0]):
        api["max_tokens"] = 24
        api.pop("return_token_ids")
        yield Offer(i, "stream", api, {}, [], "interactive", 2000)


def pattern(strings):
    check(
        isinstance(strings, list)
        and all(isinstance(s, str) and s and s.isascii() and s.isprintable() for s in strings)
        and len(set(strings)) == len(strings),
        "Invalid finite language",
    )
    return "(" + "|".join(map(re.escape, strings)) + ")" if strings else None


def bind(engine, raw):
    data = json.loads(raw)
    check(
        set(data) == {"profile", "dispatch", "language"} and data["profile"] == PROFILE,
        "Unknown wire profile",
    )
    job = Dispatch.load(compact(data["dispatch"]))
    check(job.scope == SCOPE and not job.request.grammar, "Unsupported scope or token grammar")
    payload = adapter(engine, job.request)
    regex = pattern(data["language"])
    if engine == "sglang":
        if regex:
            payload["sampling_params"]["regex"] = regex
        return "/generate", payload
    if regex:
        payload["structured_outputs"] = dict(regex=regex)
    return "/v1/completions", payload


def build(engine, arm, offer, encode):
    check(engine in ("vllm", "sglang") and arm in ARMS, "Invalid path")
    language = list(offer.answers) if arm != "bare" else []
    if arm == "chat":
        api = dict(offer.api, stream_options=dict(include_usage=True))
        if engine == "vllm":
            api["return_token_ids"] = True
            if language:
                api["structured_outputs"] = dict(regex=pattern(language))
        elif language:
            api["regex"] = pattern(language)
        return "/v1/chat/completions", api, 0
    job = Dispatch(translate(offer.api, encode), offer.tier, offer.budget, SCOPE)
    wire = compact(
        dict(profile=PROFILE, dispatch=json.loads(job.dump()), language=language)
    ).encode()
    path, payload = bind(engine, wire)
    return path, payload, len(wire)


def now():
    return 1000 * time.perf_counter()


def read_stream(lines, native, start, cancel=False):
    events, prompt, usage, reason = [], None, None, None
    for line in lines:
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            check(reason and events and usage and not cancel, "Incomplete response")
            return events, prompt, usage, reason
        part = json.loads(data)
        check("error" not in part, "Engine error")
        if native:
            meta = part["meta_info"]
            finish = meta.get("finish_reason")
            check(reason is None, "Duplicate native finish")
            if finish:
                reason = finish["type"]
                usage = meta
            content = part.get("text")
            ids = part.get("output_ids")
        else:
            if part.get("prompt_token_ids") is not None:
                check(prompt is None, "Duplicate prompt")
                prompt = part["prompt_token_ids"]
            if part.get("usage"):
                check(usage is None, "Duplicate usage")
                usage = part["usage"]
            if not part["choices"]:
                continue
            check(reason is None and len(part["choices"]) == 1, "Unexpected choice after stop")
            choice = part["choices"][0]
            reason = choice.get("finish_reason")
            content = choice.get("text") or choice.get("delta", {}).get("content")
            ids = choice.get("token_ids")
        if content or ids:
            events.append(dict(text=content or "", ids=ids or [], ms=now() - start))
            if cancel and content:
                return events, prompt, None, "disconnect"
    raise ValueError("Missing stream terminator")


def issue(client, engine, arm, offer, encode, cancel=False):
    start = now()
    path, payload, internal = build(engine, arm, offer, encode)
    wire = compact(payload).encode()
    ready = now()
    with client.stream(
        "POST", path, content=wire, headers={"content-type": "application/json"}
    ) as r:
        if r.is_error:
            raise ValueError(f"HTTP {r.status_code} {r.read()[:500]!r}")
        events, prompt, usage, reason = read_stream(
            r.iter_lines(), path == "/generate", start, cancel
        )
    text = "".join(e["text"] for e in events)
    elapsed = now() - start
    check(text, "Empty text")
    return dict(
        index=offer.index,
        form=offer.form,
        arm=arm,
        events=events,
        prompt=prompt,
        usage=usage,
        reason=reason,
        ms=elapsed,
        frontend_ms=ready - start,
        engine_bytes=len(wire),
        contract_bytes=internal,
        text=text,
    )


def flush(client, engine):
    if engine == "vllm":
        response = client.post("/reset_prefix_cache", params={"reset_external": "false"})
    else:
        response = client.post("/flush_cache", params={"timeout": 20})
    response.raise_for_status()


def prompt_check(client, engine, tokenizer, encode, offer):
    messages = offer.api["messages"]
    ids = translate(offer.api, encode).prompt
    rendered = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    ref = tokenizer.encode(rendered, add_special_tokens=False)
    check(ids == tuple(ref), "Template drift")
    result = dict(index=offer.index, form=offer.form, tokens=len(ids), sha=digest(ids))
    response = client.post(
        "/tokenize", json=dict(model="qwen", messages=messages, add_generation_prompt=True)
    )
    result["status"] = response.status_code
    if response.is_success:
        data = response.json()
        values = data.get("tokens") or data.get("token_ids")
        if values:
            result["server_sha"] = digest(values)
            check(list(ids) == values, "Engine tokenizer drift")
    return result


def save(root, name, data):
    (root / f"{name}.json").write_text(compact(data) + "\n")
    print(name, flush=True)


def run(client, engine, root, tokenizer, encode):
    cohort = list(workload(0))
    distinct = {tuple(o.answers): o for o in cohort if o.answers}
    for i, offer in enumerate(distinct.values()):
        rows = []
        for _ in range(2):
            flush(client, engine)
            rows.append(issue(client, engine, "tokens", offer, encode))
        save(root, f"grammar-{i}", rows)

    conflict = Offer(
        -1,
        "challenge",
        dict(
            cohort[0].api,
            messages=[
                dict(role="user", content="Respond with the single word ILLEGAL. No other text.")
            ],
        ),
        {"A": "A", "B": "B"},
        [],
        "regular",
        1000,
    )
    for arm in ARMS:
        flush(client, engine)
        row = issue(client, engine, arm, conflict, encode)
        save(root, f"challenge-{arm}", row)
        check(arm == "bare" or row["text"] in conflict.answers, "Ignored grammar")

    for rep in range(3):
        offers = list(workload(rep))
        save(
            root,
            f"inputs-{rep}",
            [prompt_check(client, engine, tokenizer, encode, o) for o in offers],
        )
        for arm in ARMS[rep:] + ARMS[:rep]:
            for kind, samples in (("decision", offers[:-4]), ("stream", offers[-4:])):
                flush(client, engine)
                start = now()
                rows = [issue(client, engine, arm, o, encode) for o in samples]
                elapsed = now() - start
                save(root, f"{kind}-{rep}-{arm}", dict(rows=rows, ms=elapsed))
    for arm in ("chat", "tokens"):
        flush(client, engine)
        long = Offer(
            -1, "cancel", dict(cohort[-1].api, max_tokens=512), {}, [], "interactive", 2000
        )
        start = now()
        partial = issue(client, engine, arm, long, encode, True)
        follow = issue(client, engine, arm, cohort[0], encode)
        elapsed = now() - start
        flush(client, engine)
        save(
            root,
            f"cancel-{arm}",
            dict(partial=partial, follow=follow, ms=elapsed, drained_ms=now() - start),
        )


def main(engine, root):
    from tokenizers import Tokenizer
    from transformers import AutoTokenizer

    build = {name: version(name) for name in (engine, "torch", "tokenizers", "transformers")}
    check(build[engine] == {"sglang": "1.0.0", "vllm": "0.35.0"}[engine], "Engine drift")
    path = Path("/model/tokenizer.json")
    check(hashlib.sha256(path.read_bytes()).hexdigest() == TOKENIZER, "Tokenizer drift")
    tok = Tokenizer.from_file(str(path))
    tokenizer = AutoTokenizer.from_pretrained("/model", local_files_only=True)
    save(root, "versions", build)
    with httpx.Client(base_url="http://127.0.0.1:8000", timeout=90, trust_env=False) as client:
        for key in ("openapi.json", "metrics"):
            (root / key).write_bytes(client.get("/" + key).content)
        run(client, engine, root, tokenizer, lambda s: tok.encode(s, add_special_tokens=False).ids)
        (root / "metrics-final").write_bytes(client.get("/metrics").raise_for_status().content)


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
