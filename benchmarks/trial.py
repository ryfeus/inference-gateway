"""Seeded load and matched native/gateway trials. All times use a monotonic clock."""

import argparse
import asyncio
import json
import math
import os
import random
import subprocess
import time
from pathlib import Path

import httpx
from report import pairs, summarize, track

CONFIG = json.loads(Path("experiments/baseline.json").read_text())
GEN = os.environ.get("INFERENCE_LAB_GENERATION_URL", "http://127.0.0.1:8001")
DEC = "http://127.0.0.1:8002"
GW = "http://127.0.0.1:8080"


def prompt(words, index):
    rng = random.Random(CONFIG["seed"] + index)
    vocabulary = [
        "red",
        "blue",
        "green",
        "violet",
        "gold",
        "bronze",
        "white",
        "orange",
        "gray",
        "silver",
    ]
    return "Summarize this sequence of colors. " + " ".join(rng.choices(vocabulary, k=words))


def generation(words, index):
    return {
        "model": "qwen",
        "messages": [{"role": "user", "content": prompt(words, index)}],
        "temperature": 0,
        "ignore_eos": True,
        "max_tokens": CONFIG["output_tokens"],
        "stream": True,
        "stream_options": {"include_usage": True},
        "return_token_ids": True,
    }


def decision(count):
    questions = {
        "tool": {
            "type": "choice",
            "instructions": "Which tool should handle the request?",
            "criteria": {"calendar": "Appointments and meetings", "mail": "Sending email"},
        },
        "intent": {
            "type": "choice",
            "instructions": "What is the requested action?",
            "criteria": {"create": "Make a new entry", "cancel": "Remove an existing entry"},
        },
    }
    return {
        "state": "Please schedule a project meeting on Monday morning.",
        "questions": dict(list(questions.items())[:count]),
    }


def validate_decision(payload, result):
    answers = result["answers"]
    if answers.keys() != payload["questions"].keys():
        raise ValueError("Incomplete set of answers")
    for key, answer in answers.items():
        probs = answer["probabilities"]
        options = payload["questions"][key]["criteria"]
        if (
            answer["choice"] not in options
            or probs.keys() != options.keys()
            or not all(math.isfinite(x) and 0 <= x <= 1 for x in probs.values())
            or not math.isclose(sum(probs.values()), 1, abs_tol=0.002)
        ):
            raise ValueError("Invalid choice distribution")


async def sample(client, base, payload, *, kind, on_tokens=None):
    start = time.perf_counter()
    row = {"kind": kind, "route": "gateway" if base == GW else "direct", "ok": False}
    if on_tokens is not None:
        row["start_s"] = start
    try:
        if kind == "decision":
            resp = await client.post(base + "/v1/systemone", json=payload)
            resp.raise_for_status()
            result = resp.json()
            validate_decision(payload, result)
            row.update(
                answers=result["answers"],
                usage=result.get("usage"),
                questions=len(result["answers"]),
            )
        else:
            events = []
            chunks = []
            done = False
            usage = {}
            path = "/v1/completions" if kind == "completion" else "/v1/chat/completions"
            async with client.stream("POST", base + path, json=payload) as response:
                if response.is_error:
                    raise ValueError(f"{response.status_code} {(await response.aread())[:500]!r}")
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    event = line.removeprefix("data:").strip()
                    if event == "[DONE]":
                        done = True
                        break
                    data = json.loads(event)
                    usage = data.get("usage") or usage
                    for choice in data.get("choices", []):
                        delta = choice.get("delta", {})
                        content = (
                            choice.get("text")
                            or delta.get("content")
                            or delta.get("reasoning")
                            or ""
                        )
                        ids = choice.get("token_ids") or delta.get("token_ids") or []
                        if content or ids:
                            now = time.perf_counter()
                            events.append({"ms": 1000 * (now - start), "ids": ids})
                            if on_tokens is not None and ids:
                                on_tokens(len(ids))
                            chunks.append(content)
            if (
                not done
                or not events
                or (kind != "completion" and not "".join(chunks).strip())
                or not usage.get("completion_tokens")
            ):
                raise ValueError("Incomplete generated stream or missing usage")
            row.update(events=events, text="".join(chunks), usage=usage, ttft_ms=events[0]["ms"])
            if usage["completion_tokens"] > 1 and events[-1]["ms"] > events[0]["ms"]:
                row["decode_tps"] = (
                    (usage["completion_tokens"] - 1) * 1000 / (events[-1]["ms"] - events[0]["ms"])
                )
        row["ok"] = True
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        row["error"] = repr(exc)
    row["latency_ms"] = 1000 * (time.perf_counter() - start)
    return row


def write(out, name, data):
    (out / name).write_text(json.dumps(data, indent=2) + "\n")


def persist(out):
    if uri := os.getenv("ARTIFACT_URI"):
        subprocess.run(["aws", "s3", "sync", str(out), uri, "--only-show-errors"], check=True)


async def run_group(client, out, label, workload, capacity, words, repeat):
    from tokenizers import Tokenizer

    directory = out / label
    directory.mkdir()
    tokenizer = Tokenizer.from_file(
        str(Path(os.environ["LAB_MODELS"]) / "generation/tokenizer.json")
    )
    bodies = [generation(words, i) for i in range(CONFIG["requests"])]
    tokenization = []
    for body in bodies:
        start = time.perf_counter()
        tokens = tokenizer.encode(body["messages"][0]["content"]).ids
        tokenization.append([len(tokens), (time.perf_counter() - start) * 1000])
    warm = await sample(client, GEN, bodies[0], kind="generation")
    write(directory, "warmup.json", warm)
    if not warm["ok"]:
        raise RuntimeError(warm)
    rng = random.Random(CONFIG["seed"] + repeat)
    times = [0.0]
    for i in range(1, len(bodies)):
        if workload == "burst":
            times.append((i // 8) * 8 / CONFIG["arrival_rate"])
        else:
            times.append(times[-1] + rng.expovariate(CONFIG["arrival_rate"]))
    response = await client.get(GEN + "/metrics")
    response.raise_for_status()
    (directory / "metrics-before.prom").write_text(response.text)
    wall_start = time.time()
    epoch = time.perf_counter()
    slots = asyncio.Semaphore(capacity or len(bodies))

    async def send(i, log):
        if workload != "fixed":
            await asyncio.sleep(max(0, epoch + times[i] - time.perf_counter()))
        async with slots:
            started = time.perf_counter() - epoch
            row = await sample(client, GEN, bodies[i], kind="generation")
            row.update(
                index=i,
                started_s=started,
                arrival_s=times[i] if workload != "fixed" else started,
                tokenizer_content_tokens=tokenization[i][0],
                tokenizer_content_ms=tokenization[i][1],
            )
            log.write(json.dumps(row) + "\n")
            log.flush()
            return row

    with (directory / "requests.jsonl").open("w") as log:
        rows = await asyncio.gather(*(send(i, log) for i in range(len(bodies))))
    elapsed = time.perf_counter() - epoch
    response = await client.get(GEN + "/metrics")
    response.raise_for_status()
    (directory / "metrics-after.prom").write_text(response.text)
    write(
        directory,
        "group.json",
        {
            "label": label,
            "workload": workload,
            "concurrency": capacity,
            "prompt_words": words,
            "repeat": repeat,
            "elapsed_s": elapsed,
            "start_unix": wall_start,
            "end_unix": wall_start + elapsed,
            "requests": len(rows),
            "seed": CONFIG["seed"],
            "output_tokens": CONFIG["output_tokens"],
        },
    )
    track(
        out,
        label,
        summarize(directory),
        {
            "arrival": workload,
            "concurrency": capacity or "open",
            "prompt_words": words,
            "model_revision": os.environ["GEN_REV"],
            "prefix_caching": False,
        },
    )
    persist(out)
    print(label, f"{elapsed:.2f}s", flush=True)
    if not all(row["ok"] for row in rows):
        raise RuntimeError(f"{label} has failed requests")


async def paired(client, out, kind):
    base = GEN if kind == "generation" else DEC
    sizes = [1, 2] if kind == "decision" else [CONFIG["prompt_words"]["short"]]
    for size in sizes:
        rows = []
        name = f"paired-{kind}-{size}.json"
        for i in range(-1, CONFIG["paired_repeats"]):
            body = decision(size) if kind == "decision" else generation(size, max(0, i))
            for target in [base, GW] if i % 2 == 0 else [GW, base]:
                row = await sample(client, target, body, kind=kind)
                row.update(pair=i, warmup=i < 0)
                rows.append(row)
                write(out, name, rows)
                if not row["ok"]:
                    raise RuntimeError(row)
        track(
            out,
            name,
            pairs(rows),
            {
                "workload": kind,
                "size": size,
                "model_revision": os.environ["DEC_REV" if kind == "decision" else "GEN_REV"],
            },
        )
        persist(out)


async def main(mode, out):
    async with httpx.AsyncClient(timeout=120, trust_env=False) as client:
        if mode == "matrix":
            for length, words in CONFIG["prompt_words"].items():
                for concurrency in CONFIG["concurrency"]:
                    for repeat in range(CONFIG["repeats"]):
                        label = f"{length}-c{concurrency}-r{repeat}"
                        await run_group(client, out, label, "fixed", concurrency, words, repeat)
            for workload in ["open", "burst"]:
                await run_group(
                    client, out, workload, workload, None, CONFIG["prompt_words"]["short"], 0
                )
        elif mode == "decision-smoke":
            row = await sample(client, DEC, decision(1), kind="decision")
            write(out, "decision-direct.json", row)
            if not row["ok"]:
                raise RuntimeError(row)
        elif mode == "smoke":
            body = generation(12, 0)
            body["chat_template_kwargs"] = {"enable_thinking": False}
            row = await sample(client, GEN, body, kind="generation")
            write(out, "smoke.json", row)
            if not row["ok"]:
                raise RuntimeError(row)
        else:
            await paired(client, out, mode)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "mode", choices=["matrix", "generation", "decision", "smoke", "decision-smoke"]
    )
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    asyncio.run(main(args.mode, args.out))
