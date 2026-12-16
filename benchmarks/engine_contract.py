"""Phase 16 offline generation boundary. It never submits requests or invokes tools."""

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from prefix_cache import body
from sglang_trial import native

# The experiment supports one frozen model and a single-user, text-only template.
BUILD = json.loads(Path("results/2026-12-12-l4-disaggregation/provenance.json").read_bytes())[
    "build"
]
REVISION = BUILD["GEN_REV"]
TOKENIZER = BUILD["tokenizer_sha256"]
TEMPLATE = "qwen3-instruct-single-user-v1"
VOCAB = 151669
HEADER = "<|im_start|>user\n"
TRAILER = "<|im_end|>\n<|im_start|>assistant\n"


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def valid(ids):
    return bool(ids) and all(type(i) is int and 0 <= i < VOCAB for i in ids)


@dataclass(frozen=True)
class Generate:
    """Narrow v1 profile. The grammar is a finite, prefix-free set of token sequences."""

    prompt: tuple[int, ...]
    max_tokens: int
    temperature: float
    ignore_eos: bool
    grammar: tuple[tuple[int, ...], ...] = ()
    version: int = 1
    revision: str = REVISION
    tokenizer: str = TOKENIZER
    template: str = TEMPLATE

    def __post_init__(self):
        check(
            type(self.version) is int
            and (self.version, self.revision, self.tokenizer, self.template)
            == (1, REVISION, TOKENIZER, TEMPLATE),
            "Incompatible generation profile",
        )
        check(isinstance(self.prompt, tuple) and valid(self.prompt), "Invalid prompt IDs")
        check(
            type(self.max_tokens) is int and 0 < self.max_tokens <= 18432 - len(self.prompt),
            "Invalid output budget",
        )
        check(
            type(self.temperature) in (int, float)
            and self.temperature == 0
            and type(self.ignore_eos) is bool,
            "Only greedy sampling supported",
        )
        check(
            isinstance(self.grammar, tuple) and all(isinstance(p, tuple) for p in self.grammar),
            "Invalid grammar",
        )
        for path in self.grammar:
            check(valid(path) and len(path) <= self.max_tokens, "Invalid grammar path")
            check(not self.ignore_eos or len(path) == self.max_tokens, "Incompatible fixed length")
            check(
                sum(other[: len(path)] == path for other in self.grammar) == 1, "Ambiguous grammar"
            )

    def allowed(self, prefix):
        """None means free generation. An empty set means the only legal action is stop."""
        if not self.grammar:
            return None
        paths = [p for p in self.grammar if p[: len(prefix)] == prefix]
        check(paths, "Illegal output prefix")
        return frozenset(p[len(prefix)] for p in paths if len(p) > len(prefix))


@dataclass(frozen=True)
class Dispatch:
    request: Generate
    tier: str
    budget_ms: int
    scope: str

    def __post_init__(self):
        check(
            self.tier in ("urgent", "regular", "interactive")
            and isinstance(self.scope, str)
            and self.scope
            and type(self.budget_ms) is int
            and self.budget_ms > 0,
            "Invalid dispatch metadata",
        )

    def prefix_key(self, length):
        """Hypothetical routing hint only. Never authorizes a cross-owner KV load."""
        req = self.request
        check(0 < length <= len(req.prompt), "Invalid prefix length")
        return self.scope, req.revision, req.tokenizer, req.template, req.prompt[:length]

    def dump(self):
        return json.dumps(asdict(self), separators=(",", ":"), ensure_ascii=False).encode()

    @classmethod
    def load(cls, raw):
        data = json.loads(raw)
        check(set(data) == set(cls.__dataclass_fields__), "Incomplete dispatch contract")
        req = data.pop("request")
        check(set(req) == set(Generate.__dataclass_fields__), "Incomplete generation contract")
        check(
            isinstance(req["prompt"], list)
            and isinstance(req["grammar"], list)
            and all(isinstance(path, list) for path in req["grammar"]),
            "Expected token arrays",
        )
        req["prompt"] = tuple(req["prompt"])
        req["grammar"] = tuple(tuple(p) for p in req["grammar"])
        return cls(Generate(**req), **data)


def translate(payload, encode):
    """Chat takes plain content. Completions take the already rendered model prompt."""
    keys = {
        "model",
        "temperature",
        "max_tokens",
        "stream",
        "stream_options",
        "ignore_eos",
        "return_token_ids",
    }
    chat = "messages" in payload
    field = "messages" if chat else "prompt"
    check(
        set(payload) <= keys | {field}
        and payload.get("model") == "qwen"
        and payload.get("stream") is True,
        "Unsupported API shape",
    )
    check(
        payload.get("stream_options", {"include_usage": True}) == {"include_usage": True}
        and payload.get("return_token_ids", True) is True,
        "Unsupported stream options",
    )
    if chat:
        messages = payload[field]
        check(
            isinstance(messages, list)
            and len(messages) == 1
            and isinstance(messages[0], dict)
            and set(messages[0]) == {"role", "content"}
            and messages[0]["role"] == "user",
            "Expected one user turn",
        )
        content = messages[0]["content"]
    else:
        prompt = payload.get(field)
        check(
            isinstance(prompt, str) and prompt.startswith(HEADER) and prompt.endswith(TRAILER),
            "Expected a rendered completion prompt",
        )
        content = prompt[len(HEADER) : -len(TRAILER)]
    check(isinstance(content, str) and "<|" not in content, "Unsupported content or embedded role")
    return Generate(
        tuple(encode(HEADER + content + TRAILER)),
        payload.get("max_tokens"),
        payload.get("temperature"),
        payload.get("ignore_eos", False),
    )


def adapter(engine, request):
    """Exercise existing payload builders, limiting support to tested representations."""
    ids = list(request.prompt)
    if engine == "vllm":
        payload = dict(body(ids), max_tokens=request.max_tokens, ignore_eos=request.ignore_eos)
        if request.grammar:
            check(request.max_tokens == 1, "Adapter lacks a multi-step grammar binding")
            payload["allowed_token_ids"] = [p[0] for p in request.grammar]
        return payload
    check(engine == "sglang" and not request.grammar, "Unsupported adapter or grammar binding")
    payload = native(ids, request.max_tokens)
    payload["sampling_params"]["ignore_eos"] = request.ignore_eos
    return payload


class Stream:
    """Check ordered token batches and a single terminal usage record on one response."""

    def __init__(self, request):
        self.request = request
        self.ids = []
        self.done = False

    def append(self, offset, ids):
        check(
            not self.done and type(offset) is int and offset == len(self.ids) and valid(ids),
            "Invalid stream delta",
        )
        check(offset + len(ids) <= self.request.max_tokens, "Exceeded output limit")
        if self.request.grammar:
            prefix = tuple(self.ids)
            for token in ids:
                check(token in self.request.allowed(prefix), "Out-of-grammar token")
                prefix += (token,)
        self.ids.extend(ids)

    def finish(self, prompt, output):
        check(
            not self.done and prompt == len(self.request.prompt) and output == len(self.ids) > 0,
            "Invalid terminal usage",
        )
        check(
            not self.request.ignore_eos or output == self.request.max_tokens,
            "Truncated fixed output",
        )
        check(not self.request.allowed(tuple(self.ids)), "Incomplete grammar")
        self.done = True
        return tuple(self.ids)
