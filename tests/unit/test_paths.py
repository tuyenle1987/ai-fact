"""paths.py: every location comes from AI_FACT_HOME / HOME when asked, and nothing points into the code folder."""

import sys
import tomllib
from pathlib import Path

import pytest

from ai_fact import paths
from tests.conftest import Sandbox


def test_data_dir_is_ai_fact_home(sandbox: Sandbox) -> None:
    assert paths.data_dir() == sandbox.data


def test_data_dir_defaults_to_dot_ai_fact_in_home(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AI_FACT_HOME")
    assert paths.data_dir() == sandbox.home / ".ai-fact"


def test_relative_ai_fact_home_is_made_absolute(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AI_FACT_HOME", "rel")
    assert paths.data_dir() == tmp_path / "rel"


def test_data_files_live_in_the_data_dir(sandbox: Sandbox) -> None:
    d = sandbox.data
    assert paths.config_file() == d / "config.json"
    assert paths.runs_log() == d / "runs.jsonl"
    assert paths.run_spec("w") == d / "runs" / "w.json"
    assert paths.run_state("w", "PROJ-1") == d / "runs" / "w__PROJ-1.state.json"
    assert paths.run_state("w", "") == d / "runs" / "w__nokey.state.json"
    assert paths.progress_file() == d / "runs" / "progress.jsonl"
    assert paths.sessions_file() == d / "runs" / "agent-sessions.json"
    assert paths.locks_dir() == d / "runs" / "locks"
    assert paths.report_file("w", "20990101T000000") == d / "logs" / "w-20990101T000000.md"
    assert paths.playbooks_dir() == d / "playbooks"
    assert paths.backups_dir() == d / "backups"
    assert paths.db_file() == d / "index.db"


def test_log_file_per_ticket_strips_unsafe_characters(sandbox: Sandbox) -> None:
    assert paths.log_file("w") == sandbox.data / "logs" / "w.log"
    assert paths.log_file("w", "PROJ-1") == sandbox.data / "logs" / "w__PROJ-1.log"
    assert paths.log_file("../w", "PROJ/../1") == sandbox.data / "logs" / "w__PROJ1.log"


def test_a_board_file_is_its_run_logs_name_with_board_jsonl(sandbox: Sandbox) -> None:
    assert paths.board_file("w") == sandbox.data / "logs" / "w.board.jsonl"
    assert paths.board_file("w", "PROJ-1") == sandbox.data / "logs" / "w__PROJ-1.board.jsonl"
    assert paths.board_file("../w", "PROJ/../1") == sandbox.data / "logs" / "w__PROJ1.board.jsonl"
    assert paths.clean_names("../w", "PROJ-1 *) Bash(rm") == ("w", "PROJ-1Bashrm"), "the cleaning both files share"


def test_a_key_with_no_letter_or_digit_is_no_ticket(sandbox: Sandbox) -> None:
    for key in ("-", "--", "***", " "):  # '-' is how the board command and the run log's marker write no ticket
        assert paths.log_file("w", key) == sandbox.data / "logs" / "w.log", key
        assert paths.board_file("w", key) == sandbox.data / "logs" / "w.board.jsonl", key
    assert paths.clean_names("w", "-1") == ("w", "-1")
    assert paths.clean_names("***", "-") == ("item", ""), "a slug that cleans to nothing gets the page's name for one"


def test_db_and_model_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert paths.embed_model() == paths.DEFAULT_MODEL
    monkeypatch.setenv("AI_FACT_DB", str(tmp_path / "other.db"))
    monkeypatch.setenv("AI_FACT_MODEL", "some/model")
    assert paths.db_file() == tmp_path / "other.db"
    assert paths.embed_model() == "some/model"


def test_claude_folders_follow_home_at_call_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    assert paths.skills_dir() == tmp_path / ".claude" / "skills"
    assert paths.claude_md() == tmp_path / ".claude" / "CLAUDE.md"
    assert paths.agents_dir() == tmp_path / ".claude" / "agents"
    assert paths.projects_dir() == tmp_path / ".claude" / "projects"
    assert paths.launch_agents_dir() == tmp_path / "Library" / "LaunchAgents"


def test_claude_bin_prefers_the_env_override(sandbox: Sandbox) -> None:
    assert paths.claude_bin() == str(sandbox.claude)


def test_claude_bin_falls_back_to_path_then_install_locations(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AI_FACT_CLAUDE")
    assert paths.claude_bin() == str(sandbox.claude)  # the sandbox's fake is first on PATH
    monkeypatch.setenv("PATH", str(sandbox.home))
    local = sandbox.home / ".local" / "bin" / "claude"
    local.parent.mkdir(parents=True)
    local.write_text("#!/bin/sh\n")
    assert paths.claude_bin() == str(local)


def test_package_files_are_read_from_the_package() -> None:
    assert paths.seed_file() == paths.PACKAGE / "examples" / "seed.json"
    assert paths.seed_file().exists()
    assert paths.static_dir() == paths.PACKAGE / "static"
    assert paths.index_html().name == "index.html"


def test_own_docs_are_an_installed_copys_first_else_the_source_trees(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = tmp_path / "src" / "ai_fact"
    shipped = [package / "docs" / "README.md", package / "docs" / "ARCHITECTURE.md"]
    tree = [tmp_path / "README.md", tmp_path / "docs" / "ARCHITECTURE.md"]
    for f in shipped + tree:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("")
    monkeypatch.setattr(paths, "PACKAGE", package)
    assert paths.own_docs() == shipped, "the copies an installed wheel has, first"
    shipped[1].unlink()
    assert paths.own_docs() == [shipped[0], tree[1]], "each doc on its own"
    shipped[0].unlink()
    assert paths.own_docs() == tree, "as an editable install has them"


def test_the_wheel_ships_the_docs_where_own_docs_looks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """pyproject.toml's force-include and own_docs name the same files, so neither can move without the other."""
    root = Path(__file__).resolve().parents[2]
    wheel = tomllib.loads((root / "pyproject.toml").read_text())["tool"]["hatch"]["build"]["targets"]["wheel"]
    shipped = wheel["force-include"]
    assert wheel["packages"] == ["src/ai_fact"], "the wheel's ai_fact/ is the source tree's src/ai_fact/"
    found = paths.own_docs()  # this run's own: the source tree's in an editable install, else the wheel's copies
    assert found in ([root / s for s in shipped], [paths.PACKAGE.parent / t for t in shipped.values()])
    assert all(f.exists() for f in found)
    monkeypatch.setattr(paths, "PACKAGE", tmp_path / "src" / "ai_fact")
    assert paths.own_docs() == [tmp_path / s for s in shipped], "a source tree's"
    site = tmp_path / "site-packages"
    for t in shipped.values():
        (site / t).parent.mkdir(parents=True, exist_ok=True)
        (site / t).write_text("")
    monkeypatch.setattr(paths, "PACKAGE", site / "ai_fact")
    assert paths.own_docs() == [site / t for t in shipped.values()], "an installed copy's"


def test_ai_fact_command_is_the_installed_executable() -> None:
    cmd = paths.ai_fact_command()
    assert len(cmd) == 1
    assert Path(cmd[0]).is_absolute()
    assert Path(cmd[0]).name == "ai-fact"


def test_ai_fact_command_falls_back_to_python_dash_m(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(paths.shutil, "which", lambda *a, **k: None)
    assert paths.ai_fact_command() == [sys.executable, "-m", "ai_fact"]


def test_a_tilde_in_an_override_means_home(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_FACT_HOME", "~/data")
    monkeypatch.setenv("AI_FACT_DB", "~/mem.db")
    assert (paths.data_dir(), paths.db_file()) == (sandbox.home / "data", sandbox.home / "mem.db")


def test_an_empty_override_is_no_override(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("AI_FACT_HOME", "AI_FACT_DB", "AI_FACT_MODEL"):
        monkeypatch.setenv(name, "")
    assert paths.data_dir() == sandbox.home / ".ai-fact"
    assert (paths.db_file(), paths.embed_model()) == (sandbox.home / ".ai-fact" / "index.db", paths.DEFAULT_MODEL)


def test_selfcheck_paths_match_the_old_layout() -> None:
    """The old script set these module globals by hand; the package resolves the same files from AI_FACT_HOME and HOME."""
    data, home = paths.data_dir(), Path.home()
    assert (paths.playbooks_dir(), paths.runs_dir(), paths.logs_dir()) == (
        data / "playbooks",
        data / "runs",
        data / "logs",
    )
    assert (paths.skills_dir(), paths.projects_dir()) == (home / ".claude" / "skills", home / ".claude" / "projects")


@pytest.mark.skipif(
    any(Path(p).exists() for p in ("/opt/homebrew/bin/claude", "/usr/local/bin/claude")),
    reason="this machine has claude in an install location",
)
def test_claude_bin_with_no_claude_anywhere_is_the_bare_name(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AI_FACT_CLAUDE")
    monkeypatch.setenv("PATH", str(sandbox.home))
    assert paths.claude_bin() == "claude", "left to the shell, which says what is missing"


def test_the_venvs_ai_fact_wins_over_another_one_on_path(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    other = sandbox.bin / "ai-fact"
    other.write_text("#!/bin/sh\n")
    other.chmod(0o755)
    monkeypatch.setenv("PATH", f"{sandbox.bin}:{sandbox.home}")
    assert paths.ai_fact_command() == [str(Path(sys.executable).parent / "ai-fact")]
