"""Materialize only the observations available at each Phase 9C release."""

import json
from pathlib import Path

from decision_cases import fingerprint

FIXTURE = Path("experiments/agent-replay-v1.json")
DATA = json.loads(FIXTURE.read_bytes())
TRACES = DATA["traces"]
ARMS = {
    "decider": ("fresh", "joint", "registered"),
    "qwen35-off": ("full",),
    "qwen35-on": ("full", "latest"),
    "clm": ("fresh", "cached"),
}


def snapshot(trace, index, view="full"):
    records = []
    stages = trace["stages"]
    for stage in stages[: index + 1]:
        for op, key, text in stage["mutations"]:
            keys = [k for k, _ in records]
            if op == "edit":
                records[keys.index(key)] = (key, text)
            elif key in keys or op not in ("append", "prepend"):
                raise ValueError("Invalid trace mutation")
            else:
                records.insert(0 if op == "prepend" else len(records), (key, text))
    if view == "latest":
        current = {k for _, k, _ in stages[index]["mutations"]}
        records = [(k, v) for k, v in records if k in current]
    facts = "\n".join(f"{k}: {text}" for k, text in records)
    state = "Operating policy: follow the assigned task and all recorded acceptance conditions."
    history = "\n".join(
        f"Archived unrelated item {n}: receipt inspected, "
        "no pending action or change in authorization."
        for n in range(trace["history_lines"])
    )
    if view == "full":
        state += "\n" + history
    if trace["layout"] == "evolving":
        state += "\n" + facts
    result = {}
    for q in stages[index]["questions"]:
        fam = q["family"]
        instruction, catalog = DATA["catalogs"][fam]
        criteria = dict(catalog)
        if stages[index]["catalog_revision"] == 2:
            criteria.update(DATA["catalog_edits"].get(fam, {}))
        if trace["layout"] == "immutable":
            instruction = facts + "\n" + instruction
        question = dict(type="choice", instructions=instruction, criteria=criteria)
        result[fam] = dict(
            state=state,
            question=question,
            visible=[k for k, _ in records],
            digest=fingerprint(dict(state=state, questions={"action": question})),
        )
    return result
