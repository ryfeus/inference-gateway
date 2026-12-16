"""Fixed field guide, labeled QA, and compatible, scoped document selection."""

import hashlib
import json
import math
import re
from collections import Counter
from pathlib import Path

CFG = json.loads(Path("experiments/knowledge.json").read_text())
FIELDS = ("signal color", "courier emblem", "substrate", "inspection day")
ACCESS = {"field-crew": frozenset(CFG["domains"]), "wetland-crew": {"wetland"}}
INSTRUCTION = (
    "Answer from the supplied field guide. Return only the requested word or words, "
    "in the order asked, separated by a space. If the guide does not give the answer, "
    "return UNKNOWN."
)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def corpus():
    docs = {}
    for domain, records in CFG["domains"].items():
        for name, *values in records:
            facts = dict(zip(FIELDS, values, strict=True))
            sections = [
                f"{name} station, {domain} district. Field guide entry for {name}.",
                f"Signals. The registered signal color for {name} is {facts['signal color']}. "
                "The color belongs to the station board. Painted equipment awaiting repair "
                "can carry an older marking and should be checked against the register.",
                f"Dispatch. The courier emblem for {name} is {facts['courier emblem']}. "
                "The emblem identifies the station on hand-carried forms. Delivery times and "
                "staff assignments are kept in a separate log.",
                f"Survey. The recorded substrate is {facts['substrate']}. Samples come from "
                "the marked plot above the intake. A changed water level requires a new "
                "measurement before the substrate classification may be amended.",
                f"Inspection. The scheduled inspection day is {facts['inspection day']}. "
                "The district office keeps the signed inspection sheet. A missed inspection "
                "is rescheduled by the office and does not change the standing weekly entry.",
            ]
            sections.append("Archived gauge readings in centimeters, in survey order:")
            for week in range(1, 33):
                readings = [12 + int(digest([name, week, k])[:4], 16) % 87 for k in range(4)]
                sections.append(
                    f"Week {week}, four gauge readings: " + ", ".join(map(str, readings))
                )
            docs[name] = {"domain": domain, "text": "\n".join(sections)}
    return docs


DOCS = corpus()
CORPUS_DIGEST = digest(DOCS)


def namespace(revision, tokenizer, adapter, scope, version=CORPUS_DIGEST):
    if scope not in ACCESS:
        raise ValueError("Unknown authorization scope")
    return digest(
        [revision, tokenizer, adapter, CFG["version"], version, scope, CFG["prompt_version"]]
    )


def questions():
    items = []
    for domain, records in CFG["domains"].items():
        for i, (name, *values) in enumerate(records):
            neighbor = records[(i + 1) % len(records)][0]
            field = FIELDS[i]
            items.append((domain, f"What is the {field} for {name}?", values[i], [name]))
            items.append(
                (
                    domain,
                    f"Give the signal colors for {name} and {neighbor}, in that order.",
                    f"{values[0]} {records[(i + 1) % len(records)][1]}",
                    [name, neighbor],
                )
            )
        items.append(
            (domain, f"What is the annual staffing budget for {records[0][0]}?", "UNKNOWN", [])
        )
    return [
        dict(id=i, domain=d, text=t, answer=a, evidence=e) for i, (d, t, a, e) in enumerate(items)
    ]


def words(text):
    return re.findall(r"[a-z0-9]+", text.lower())


INDEX = {name: Counter(words(doc["text"])) for name, doc in DOCS.items()}


def select(query, mode, scope):
    domain = query["domain"]
    if domain not in ACCESS[scope]:
        raise PermissionError(domain)
    # The routed district is request metadata shared by both methods.
    candidates = sorted(name for name, doc in DOCS.items() if doc["domain"] == domain)
    if mode == "pack":
        return candidates
    if mode != "rag":
        raise ValueError(mode)
    document_words = {name: INDEX[name] for name in candidates}
    terms = set(words(query["text"]))
    n = len(candidates)
    average = sum(c.total() for c in document_words.values()) / n
    scores = dict.fromkeys(candidates, 0.0)
    for term in sorted(terms):
        df = sum(term in c for c in document_words.values())
        weight = math.log1p((n - df + 0.5) / (df + 0.5))
        for name, counts in document_words.items():
            tf = counts[term]
            scores[name] += (
                weight * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * counts.total() / average))
            )
    return sorted(candidates, key=lambda name: (-scores[name], name))[: CFG["retrieval_k"]]


def segments(tokenizer, names, question):
    # Split at explicit newlines to give both runtimes identical document token boundaries.
    preamble = "<|im_start|>system\n" + INSTRUCTION + "<|im_end|>\n<|im_start|>user\n"
    suffix = f"Question: {question}<|im_end|>\n<|im_start|>assistant\n"
    if "Qwen3.5" in tokenizer.name_or_path or "hybrid" in tokenizer.name_or_path:
        suffix += "<think>\n\n</think>\n\n"
    return [
        tokenizer.encode(x, add_special_tokens=False)
        for x in [preamble, *(DOCS[name]["text"] + "\n\n" for name in names), suffix]
    ]


def score(query, names, answer):
    gold, predicted = words(query["answer"]), words(answer)
    overlap = sum((Counter(gold) & Counter(predicted)).values())
    relevant = set(query["evidence"])
    found = relevant.intersection(names)
    return dict(
        exact=gold == predicted,
        f1=2 * overlap / (len(gold) + len(predicted)),
        recall=len(found) / len(relevant) if relevant else None,
        precision=len(found) / len(names) if relevant and names else None,
    )
