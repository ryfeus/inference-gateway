"""Matched, synthetic decision cases. Seed and logical request determine all input bytes."""

import hashlib
import itertools
import json
import random
from pathlib import Path

CONFIG = json.loads(Path("experiments/decisions.json").read_text())
CODES = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789!?"
DOMAINS = ("calendar", "invoice", "shipment", "booking", "account", "ticket", "document", "order")
OPERATIONS = (
    ("create", "set one up from scratch"),
    ("cancel", "call it off"),
    ("inspect", "look up its current details"),
    ("amend", "change its existing details"),
    ("duplicate", "make a second copy"),
    ("archive", "move it into long-term storage"),
    ("restore", "bring it back from the archive"),
    ("transfer", "hand ownership to someone else"),
)
# Each family has four alternatives and three independently worded examples per class.
FAMILIES = {
    "skill": (
        "Which skill should own the request?",
        {
            "translation": (
                "Change language",
                "Render this note in Swedish.",
                "Our client reads only Italian. Adapt my English letter.",
                "Provide a Japanese version of this paragraph.",
            ),
            "summarization": (
                "Condense content",
                "Give me the gist of these minutes.",
                "Cut this article to its three main points.",
                "I need a one-paragraph brief of this transcript.",
            ),
            "editing": (
                "Improve prose",
                "Fix the grammar in this letter.",
                "Polish the wording while preserving my meaning.",
                "Smooth the awkward transitions in this draft.",
            ),
            "extraction": (
                "Pull out named facts",
                "List every date in the contract.",
                "Collect the email addresses mentioned below.",
                "Which organizations occur by name in the transcript?",
            ),
        },
    ),
    "tool": (
        "Which tool should execute this action?",
        {
            "calendar": (
                "Manage meetings",
                "Reserve Tuesday morning for our weekly sync.",
                "Move my appointment an hour later.",
                "Invite the team to a recurring Monday catch-up.",
            ),
            "mail": (
                "Send correspondence",
                "Forward the quotation to the buyer.",
                "Reply to the sender with my thanks.",
                "Send the client an email confirming delivery.",
            ),
            "ledger": (
                "Post accounting entries",
                "Record the vendor payment in the books.",
                "Book the depreciation charge.",
                "Post the correcting debit and credit.",
            ),
            "tracker": (
                "Manage work tickets",
                "Assign bug 42 to the release engineer.",
                "Open an issue for the broken link.",
                "Move the login defect into the sprint backlog.",
            ),
        },
    ),
    "retrieval": (
        "Which collection should supply the evidence?",
        {
            "hr": (
                "Staff benefits and policies",
                "How many paid days can a new parent take?",
                "Where is the rule on carrying vacation days forward?",
                "Find the enrollment window for employee health benefits.",
            ),
            "runbooks": (
                "Service operations guides",
                "How do we recover the failed replica?",
                "Find the operator steps for rotating service certificates.",
                "Where are the instructions for restoring last night's backup?",
            ),
            "contracts": (
                "Signed commercial agreements",
                "Find the renewal clause we agreed with the supplier.",
                "What notice period did this customer sign?",
                "Locate the executed agreement's liability cap.",
            ),
            "catalog": (
                "Product specifications",
                "Which adapter fits the new device?",
                "Look up the supported voltage for this part number.",
                "Find this model's published dimensions.",
            ),
        },
    ),
    "escalation": (
        "Pick the lowest tier that satisfies policy: routine lookup goes to basic, "
        "multi-source reasoning to advanced, final authorization to a human, missing requirements "
        "to clarification.",
        {
            "basic": (
                "Routine lookup",
                "Fetch one known shipping code from the table.",
                "Read the listed opening hour.",
                "Look up the given parcel number.",
            ),
            "advanced": (
                "Reason across sources",
                "Reconcile the conflicting forecasts across three departments.",
                "Infer the cause from traces and financial records.",
                "Compare three policies and reason through their combined exceptions.",
            ),
            "human": (
                "Final authorization",
                "The board requires a person to sign this release.",
                "Only a supervisor may approve the wire transfer.",
                "Obtain the mandatory human sign-off before publication.",
            ),
            "clarify": (
                "Ask for missing information",
                "There are two clients named Lee and no other identifier.",
                "The destination field is missing and cannot be inferred.",
                "Which of the two orders is intended has not been specified.",
            ),
        },
    ),
    "completion": (
        "What is the task's status given the latest evidence?",
        {
            "done": (
                "Verified success",
                "The requested file is present and its checksum matches.",
                "The customer has received and confirmed the corrected invoice.",
                "The independent acceptance check passed after delivery.",
            ),
            "working": (
                "Execution continues",
                "The export is still running at 60 percent.",
                "The worker is currently copying the final batch.",
                "The job is active and continues to report progress.",
            ),
            "blocked": (
                "Needs outside input",
                "Work cannot proceed until the customer supplies their address.",
                "We are waiting for the owner's required permission.",
                "No run can start until someone provides the missing attachment.",
            ),
            "failed": (
                "Terminal unsuccessful result",
                "The operation exited with a permanent error and exhausted retries.",
                "Delivery was rejected permanently and the job has ended.",
                "All recovery attempts failed and the task stopped.",
            ),
        },
    ),
}


def dimensions():
    return list(
        itertools.product(
            *(CONFIG[k] for k in ("state_tokens", "questions", "candidates", "clients"))
        )
    )


def corpus():
    for family, (instruction, options) in FAMILIES.items():
        for i, (answer, texts) in enumerate(options.items()):
            for j, state in enumerate(texts[1:]):
                keys = list(options)
                random.Random(CONFIG["seed"] + i * 13 + j).shuffle(keys)
                question = dict(
                    type="choice",
                    instructions=instruction,
                    criteria={k: options[k][0] for k in keys},
                )
                yield (
                    f"{family}-{i}-{j}",
                    {"state": state, "questions": {"action": question}},
                    [answer],
                )


def control(count):
    questions = {
        "tool": dict(
            type="choice",
            instructions="Which tool should handle the request?",
            criteria={"calendar": "Appointments and meetings", "mail": "Sending email"},
        ),
        "intent": dict(
            type="choice",
            instructions="What is the requested action?",
            criteria={"create": "Make a new entry", "cancel": "Remove an existing entry"},
        ),
    }
    return {
        "state": "Please schedule a project meeting on Monday morning.",
        "questions": dict(list(questions.items())[:count]),
    }, ["calendar", "create"][:count]


def case(shape, lane, tokenizer):
    size, nq, k, clients = shape
    rng = random.Random(f"{CONFIG['seed']}-{size}-{nq}-{k}-{clients}-{lane}")
    catalog = [f"{a} {d}" for d in DOMAINS for a, _ in OPERATIONS]
    keys = rng.sample(range(len(catalog)), 16)
    cases = []
    for i, key in enumerate(keys):
        domain, op = divmod(key, len(OPERATIONS))
        cases.append(f"Ticket {i + 1}: For the {DOMAINS[domain]}, {OPERATIONS[op][1]}.")
    head = (
        f"Service desk batch {rng.randrange(10**8)}.\n"
        + "\n".join(cases[:8])
        + "\nArchived heartbeat:"
    )
    tail = "\n" + "\n".join(cases[8:])

    # Repeated single-token padding leaves the two halves of the evidence at opposite ends.
    def length(s):
        return len(tokenizer.encode(s, add_special_tokens=False).ids)

    n = size - length(head + tail)
    for _ in range(4):
        state = head + " log" * n + tail
        error = size - length(state)
        if not error:
            break
        n += error
    else:
        raise ValueError(f"Cannot realize {size} tokens")
    questions, gold = {}, []
    for i, key in enumerate(keys[:nq]):
        options = rng.sample([x for x in range(64) if x != key], k - 1) + [key]
        rng.shuffle(options)
        criteria = {f"route{x:02}": catalog[x] for x in options}
        questions[f"ticket{i + 1}"] = dict(
            type="choice", instructions=f"Which action fulfills ticket {i + 1}?", criteria=criteria
        )
        gold.append(f"route{key:02}")
    return {"state": state, "questions": questions}, gold


def fingerprint(payload):
    return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()


def completion_prompt(payload):
    lines = [
        "Read the service state. Answer each question in order. Output exactly one "
        "listed code per question with no spaces or explanation.",
        payload["state"],
    ]
    for i, question in enumerate(payload["questions"].values(), 1):
        lines.append(f"Question {i}. {question['instructions']}")
        for code, (key, meaning) in zip(CODES, question["criteria"].items(), strict=False):
            lines.append(f"{code} = {key}: {meaning}")
    text = "\n".join(lines)
    return f"<|im_start|>user\n{text}<|im_end|>\n<|im_start|>assistant\n"


def agent_cases():
    """Yield labeled snapshots in trace order. No future events enter a snapshot."""
    fixture = json.loads(Path("experiments/agent-decisions-v1.json").read_text())
    for trace in fixture["traces"]:
        family = fixture["families"][trace["family"]]
        subject = trace["subject"]
        history = [
            (
                "archive",
                "system",
                "Previous monitoring samples:" + " idle" * trace["archive_words"],
            ),
            ("other", "inventory", "A warehouse clerk is waiting for a parcel receipt."),
        ]
        observations = []
        for step in trace["versions"]:
            version = step["version"]
            observations.append((f"update-{version}", subject, step["text"]))
            for n in range(trace["background_events"]):
                observations.append(
                    (
                        f"receipt-{version}-{n}",
                        "monitoring",
                        f"Scheduled monitoring cycle {n + 1} finished with the same readings. "
                        "The operator archived the log entry for the unrelated overnight batch.",
                    )
                )
            yield dict(
                schema=fixture["version"],
                id=f"{trace['trace_id']}/v{version}",
                trace=trace["trace_id"],
                version=version,
                predecessor=step["after"],
                arrival="after_predecessor" if version > 1 else "session_start",
                split=trace["split"],
                family=trace["family"],
                subject=subject,
                goal=trace["goal"],
                constraint=trace["constraint"],
                history=tuple(history),
                observations=tuple(observations),
                question=family["question"],
                criteria={k: family["candidates"][k] for k in trace["candidate_order"]},
                gold=step["gold"],
                evidence=tuple(step["evidence"]),
                slo_ms=fixture["slo_ms"][trace["slo_class"]],
            )
