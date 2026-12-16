"""Verify the release manifest without Python dependencies, Git or network access."""

import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def check(development=False):
    files = {}
    for entry in (ROOT / "PUBLIC.sha256").read_text().splitlines():
        checksum, name = entry.split("  ", 1)
        path = ROOT / name
        if name in files or path.resolve() != path or not path.is_relative_to(ROOT):
            raise ValueError(f"Unsafe inventory entry: {name}")
        files[name] = checksum
        if development and not name.startswith("results/"):
            continue
        if hashlib.sha256(path.read_bytes()).hexdigest() != checksum:
            raise ValueError(f"Changed published file: {name}")
    edits = json.loads((ROOT / "docs/public-edits.json").read_text())
    for name, pin in edits.items():
        if pin["public"] != files.get(name) or pin["public"] == pin["historical"]:
            raise ValueError(f"Incorrect edit record: {name}")
    reports = [p for p in files if p.startswith("results/") and p.endswith("/report.md")]
    index = (ROOT / "results/README.md").read_text()
    if len(reports) != 39 or any(f"({p[8:]})" not in index for p in reports):
        raise ValueError("Incomplete results index")
    scope = "evidence" if development else f"{len(files)} files"
    print(f"Verified {scope} across {len(reports)} studies.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--development", action="store_true", help="Check published results only")
    check(parser.parse_args().development)
