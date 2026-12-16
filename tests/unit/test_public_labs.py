"""Exercise the examples exactly as printed and check the opt-in worker boundary."""

import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

LESSONS = sorted(Path("labs").glob("[0-9][0-9]-*.md"))


def test_course():
    assert [p.name[:2] for p in LESSONS] == [f"{i:02}" for i in range(1, 11)]
    course = "\n".join(p.read_text() for p in LESSONS)
    assert all(f"({p})" in Path("README.md").read_text() for p in LESSONS)
    reports = set(Path("results").glob("*/report.md"))
    assert len(reports) == 39
    assert all(f"(../{p})" in course for p in reports)


@pytest.mark.parametrize("lesson", LESSONS, ids=lambda p: p.stem)
def test_offline_exercise(lesson):
    code, expected = re.findall(
        r"```bash\npython3 - <<'PY'\n(.*?)\nPY\n```\n\n### Expected output\n\n```text\n(.*?)\n```",
        lesson.read_text(),
        re.DOTALL,
    )[0]
    result = subprocess.run(
        [sys.executable, "-I", "-"], input=code, capture_output=True, text=True, check=True
    )
    assert result.stdout == expected + "\n"


def test_live_requires_explicit_state(tmp_path):
    wrapper = Path("scripts/lab")
    subprocess.run(["bash", "-n", wrapper], check=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AWS_", "LAB_"))}
    env["PATH"] = str(tmp_path) + ":/usr/bin:/bin"
    for executable in ("aws", "terraform"):
        stub = tmp_path / executable
        stub.write_text(f"#!/bin/sh\ntouch {tmp_path}/called\nexit 1\n")
        stub.chmod(0o755)
    run = subprocess.run([wrapper, "plan"], env=env, text=True, capture_output=True)
    assert run.returncode and "LAB_STATE_BUCKET" in run.stderr
    assert not (tmp_path / "called").exists()
    assert (
        "inference-gateway-oss/lab/terraform.tfstate" in Path("infra/app/versions.tf").read_text()
    )
    assert "InvokeModel" not in Path("infra/app/main.tf").read_text()


def test_default_source_excludes_unlisted_files(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path("scripts").resolve()))
    import run_live

    archive = tmp_path / "trial.tar.gz"
    run_live.archive_sources(archive)
    allowed = {r.split("  ", 1)[1] for r in Path("PUBLIC.sha256").read_text().splitlines()}
    with tarfile.open(archive) as tf:
        members = set(tf.getnames())
        assert {"scripts/trial.sh", "serving/models.env", "benchmarks/trial.py"} <= members
        assert members <= allowed
        assert all(m.isfile() for m in tf.getmembers())


def test_state_backend_and_account_guard(tmp_path):
    # Put fake CLIs first and run a copy of the wrapper in a disposable root.
    wrapper = tmp_path / "scripts/lab"
    wrapper.parent.mkdir()
    wrapper.write_bytes(Path("scripts/lab").read_bytes())
    wrapper.chmod(0o755)
    env = dict(
        PATH=f"{tmp_path}:/usr/bin:/bin",
        LAB_STATE_BUCKET="fixture-state",
        AWS_PROFILE="reader",
        LAB_ACCOUNT_ID="different",
    )
    aws = tmp_path / "aws"
    aws.write_text("""#!/bin/sh
case "$1 $2" in
  "sts get-caller-identity") echo fixture ;;
  "configure export-credentials") echo 'export MOCK_AUTH=1' ;;
  *) exit 2 ;;
esac
""")
    tf = tmp_path / "terraform"
    tf.write_text('#!/bin/sh\ntest "$MOCK_AUTH" = 1 || exit 2\necho "$@" >> calls\n')
    for exe in (aws, tf):
        exe.chmod(0o755)
    commands = tmp_path / "calls"
    assert subprocess.run([wrapper, "plan-storage"], env=env).returncode != 0
    assert not commands.exists()
    env["LAB_ACCOUNT_ID"] = "fixture"
    subprocess.run([wrapper, "plan-storage"], env=env, check=True)
    init, plan = commands.read_text().splitlines()
    assert "-backend-config=bucket=fixture-state" in init
    assert "plan -var=create_host=false" in plan
