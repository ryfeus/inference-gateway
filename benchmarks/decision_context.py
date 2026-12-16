"""Deterministic Phase 8.5 context policies over visible trace fields."""

import re

POLICIES = ("full", "recent", "retrieved", "structured", "summary", "immutable")


def build(case, policy, tokenizer, config):
    header = f"Work item: {case['subject']}\nGoal: {case['goal']}\nRule: {case['constraint']}"
    history = case["history"]
    observations = case["observations"]
    events = history + observations
    question = case["question"]
    selected = events

    def render(rows):
        return "\n".join(f"[{ident}] {subject}: {body}" for ident, subject, body in rows)

    def state(rows):
        return "\n".join(filter(None, (header, render(rows))))

    if policy == "full":
        text = state(events)
    elif policy == "immutable":
        text = state(history)
        question = render(observations) + "\n" + question
    elif policy == "recent":
        selected = ()
        if len(tokenizer.encode(header, add_special_tokens=False).ids) > config["recent_tokens"]:
            raise ValueError("Stable header exceeds recent history budget")
        for row in reversed(events):
            proposed = (row, *selected)
            if (
                len(tokenizer.encode(state(proposed), add_special_tokens=False).ids)
                > config["recent_tokens"]
            ):
                break
            selected = proposed
        text = state(selected)
    elif policy == "retrieved":

        def terms(s):
            return set(re.findall(r"[a-z0-9]+", s.lower()))

        query = terms(case["goal"] + " " + question)
        ranked = sorted(
            range(len(events)),
            key=lambda i: (len(query & terms(" ".join(events[i][1:]))), i),
            reverse=True,
        )
        selected = tuple(events[i] for i in sorted(ranked[: config["retrieval_events"]]))
        text = state(selected)
    elif policy in ("structured", "summary"):
        selected = tuple(row for row in events if row[1] == case["subject"])
        if policy == "summary":
            selected = selected[-1:]
        text = state(selected)
    else:
        raise ValueError(f"Unknown context policy {policy}")
    return dict(
        state=text,
        questions={"action": dict(type="choice", instructions=question, criteria=case["criteria"])},
    ), [row[0] for row in selected]
