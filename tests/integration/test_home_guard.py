"""conftest.py's guards fail a test that changes the real HOME. Here a pytest run of its own, with HOME at a scratch
folder, holds one test that writes into that folder, as a slipped test would into the real HOME."""

import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import Sandbox

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("path", "seen"),
    [(".claude/CLAUDE.md", ".claude/CLAUDE.md"), (".claude/skills/slipped/SKILL.md", ".claude/skills")],
    ids=["CLAUDE.md", "a skill"],
)
def test_a_test_that_writes_a_file_claude_code_reads_in_the_real_home_fails(
    tmp_path: Path, sandbox: Sandbox, path: str, seen: str
) -> None:
    real = tmp_path / "real-home"
    real.mkdir()
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    (tmp_path / "conftest.py").write_text("from tests.conftest import *  # noqa: F403\n")
    (tmp_path / "test_slip.py").write_text(
        "from tests.conftest import REAL_HOME\n\n\ndef test_slip() -> None:\n"
        f"    f = REAL_HOME / {path!r}\n    f.parent.mkdir(parents=True, exist_ok=True)\n    f.write_text('x')\n"
    )
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_slip.py"],
        cwd=tmp_path,
        env=sandbox.env(HOME=str(real), PYTHONPATH=str(ROOT)),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert run.returncode == 1, run.stdout + run.stderr
    assert f"this test changed the real HOME: ['{real / seen}'" in run.stdout
