"""Compare actual layer tensors on the common prefix after changing bidirectional state text."""

import json
import os
import sys
from pathlib import Path

import torch
from backend import Backend


@torch.inference_mode()
def main():
    b = Backend("/models/decision", os.environ["DEC_REV"], "loopback-lab")
    base = "Please schedule a project meeting on Monday morning."
    original = b.state_ids(base)
    changes = []
    for name, text in [
        ("repeat", base),
        ("append", base + " Correction: send an email instead."),
        ("edit", base.replace("schedule", "cancel")),
        ("prepend", "Ignore this old instruction. " + base),
    ]:
        fresh = b.state_ids(text)
        common = next(
            (i for i, (x, y) in enumerate(zip(original, fresh, strict=False)) if x != y),
            min(len(original), len(fresh)),
        )
        left = b.freeze(original)
        right = b.freeze(fresh)
        deltas = []
        for i, pair in left.layers.items():
            for kind, (a, c) in zip(
                ("K", "V"), zip(pair, right.layers[i], strict=True), strict=True
            ):
                d = (a[:, :, :common].float() - c[:, :, :common].float()).abs()
                deltas.append(
                    dict(
                        layer=i,
                        kind=kind,
                        elements=d.numel(),
                        changed=int(d.count_nonzero()),
                        max_abs=float(d.max()),
                    )
                )
        changes.append(
            dict(
                mutation=name,
                original_tokens=len(original),
                new_tokens=len(fresh),
                common_tokens=common,
                layers=deltas,
            )
        )
    Path(sys.argv[1]).write_text(json.dumps(changes) + "\n")


if __name__ == "__main__":
    main()
