"""Compare matched joint and sequential single-question Qwen replays against primary receipts."""

import argparse
import math
from pathlib import Path

from decision_report import load, scores, write_table


def compare(primary, diagnostic, out):
    folder = diagnostic / "qwen"
    paths = list(folder.glob("representation-*.json"))
    if len(paths) != 16:
        raise ValueError("Expected four shapes and four lanes per shape")
    rows = []
    for size in (1024, 16384):
        for n in (4, 16):
            group = f"{size}-{n}-8-4"
            initial = load(primary / "qwen" / f"grid-{group}.json")["rows"]
            for lane in range(4):
                base = f"{group}-{lane}"
                run = load(folder / f"representation-{base}.json")
                (joint,) = run["joint"]["rows"]
                ref = initial[lane]
                order = ["joint", "split"] if lane % 2 == 0 else ["split", "joint"]
                if run["order"] != order or ref["id"] != base:
                    raise ValueError("Unexpected case or measurement order")
                if (run["lane"], run["shape"], joint["id"], joint["digest"], joint["gold"]) != (
                    lane,
                    [size, n, 8, 4],
                    ref["id"],
                    ref["digest"],
                    ref["gold"],
                ):
                    raise ValueError("Joint replay does not match the primary case")
                projections = []
                for i, (w, expected) in enumerate(zip(run["split"], joint["gold"], strict=True), 1):
                    (single,) = w["rows"]
                    if single["id"] != f"{base}-ticket{i}" or single["gold"] != [expected]:
                        raise ValueError("Single-question replay lost the answer mapping")
                    (answer,) = single["answers"]
                    projections.append(answer)
                if len(projections) != n:
                    raise ValueError("Missing split results")
                for j, s, r in zip(joint["answers"], projections, ref["answers"], strict=True):
                    if len(j["keys"]) != 8 or j["keys"] != s["keys"] or j["keys"] != r["keys"]:
                        raise ValueError("Options changed across representations")
                agrees = sum(
                    a["choice"] == b["choice"]
                    for a, b in zip(joint["answers"], ref["answers"], strict=True)
                )
                for mode, answers, seconds, inputs in (
                    ("joint", joint["answers"], run["joint"]["seconds"], joint["input_tokens"]),
                    (
                        "split",
                        projections,
                        run["split_seconds"],
                        sum(w["rows"][0]["input_tokens"] for w in run["split"]),
                    ),
                ):
                    if not math.isfinite(seconds) or seconds <= 0:
                        raise ValueError("Invalid elapsed time")
                    rows.append(
                        dict(
                            state_tokens=size,
                            questions=n,
                            lane=lane,
                            order=run["order"][0],
                            mode=mode,
                            seconds=seconds,
                            input_tokens=inputs,
                            matched_primary_joint_choices=agrees,
                            **scores(list(zip(answers, joint["gold"], strict=True))),
                        )
                    )
    out.mkdir(parents=True, exist_ok=True)
    write_table(out, "representation", rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("primary", "diagnostic", "out"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    compare(args.primary, args.diagnostic, args.out)
