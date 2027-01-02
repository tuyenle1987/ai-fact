"""The advisor's API, against the fake claude and a fake curl: whether Claude Code is there and signed in, its
official installer, its sign-in, and the setup chat in a Claude Code session of its own, and clearing it."""

import contextlib
import json
import os
import sqlite3
import subprocess
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ai_fact import claude, memory, paths
from ai_fact.services import advisor, chats
from tests.conftest import Sandbox, script
from tests.integration.api_client import page_client
from tests.unit.test_claude import KNOWN_FROM

INSTALLER = ["bash", "-o", "pipefail", "-c", "curl -fsSL https://claude.ai/install.sh | bash"]
MARKER = "ACCOUNT-EMAIL-MARKER"  # stands for the account's email, org and plan in `claude auth status --json`
LINK = "FAKE-SIGN-IN-LINK"  # in the one-time link the fake's sign-in prints
SIGNED_OUT = '{"loggedIn": false}'
GUIDE_Q = "Guide me through setting up ai-fact, one step at a time."


@pytest.fixture
def api() -> Iterator[TestClient]:
    with page_client() as client:
        yield client


@pytest.fixture(autouse=True)
def nothing_left_running(sandbox: Sandbox) -> Iterator[None]:
    """Stops a sign-in a test left waiting for its browser, so the next test may start one."""
    yield
    pid = sandbox.data / ".fake-claude" / "login.pid"

    def wrote() -> bool:
        return pid.exists() and pid.read_text().strip().isdigit()

    until(lambda: not advisor.SIGNING_IN.locked() or wrote(), "a sign-in that started wrote its pid")
    if advisor.SIGNING_IN.locked() and wrote():  # only one still running: a finished one's pid may be reused
        with contextlib.suppress(ProcessLookupError):
            os.kill(int(pid.read_text()), 9)
    until(lambda: not advisor.SIGNING_IN.locked(), "the sign-in's watcher let go")


@pytest.fixture
def installable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(advisor, "can_install", lambda: True)


def until(ok: Callable[[], Any], what: str, limit: float = 10) -> Any:
    end = time.monotonic() + limit
    while time.monotonic() < end:
        got = ok()
        if got:
            return got
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting until {what}")


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def files_holding(root: Path, text: str) -> list[Path]:
    return [p for p in root.rglob("*") if p.is_file() and text.encode() in p.read_bytes()]


def started(sandbox: Sandbox, *argv: str) -> list[dict[str, Any]]:
    """How each process whose argv ends with these arguments was started."""
    return [s for s in sandbox.started if s["argv"][-len(argv) :] == list(argv)]


# ---------- the status ----------


def test_with_claude_code_installed_and_signed_in_the_status_says_so(api: TestClient, installable: None) -> None:
    assert api.get("/api/advisor").json() == {
        "canInstall": True,
        "installed": True,
        "version": "2.1.0",  # the fake prints "2.1.0 (Claude Code)"
        "loggedIn": True,
        "installing": False,
        "signingIn": False,
        "history": [],
        "asking": None,
        "failed": None,
    }


@pytest.mark.parametrize(("system", "can"), [("Darwin", True), ("Linux", True), ("Windows", False), ("FreeBSD", False)])
def test_macos_and_linux_are_the_systems_the_installer_runs_on(
    api: TestClient, monkeypatch: pytest.MonkeyPatch, system: str, can: bool
) -> None:
    monkeypatch.setattr(advisor.platform, "system", lambda: system)
    assert api.get("/api/advisor").json()["canInstall"] is can


def test_of_the_auth_status_only_logged_in_is_read_and_the_rest_goes_nowhere(
    api: TestClient, sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    account = {"loggedIn": True, "email": MARKER, "orgName": f"{MARKER} org", "subscriptionType": "max"}
    monkeypatch.setenv("FAKE_CLAUDE_AUTH", json.dumps(account))
    status = api.get("/api/advisor")
    chat = api.post("/api/advisor/chat", json={"q": "what is my account?"})
    again = api.get("/api/advisor")
    assert status.json()["loggedIn"] is True
    assert "answer" in chat.json()
    assert MARKER not in status.text + chat.text + again.text
    assert any("auth" in c["argv"] for c in sandbox.claude_calls()), "the status was read"
    assert files_holding(sandbox.home.parent, MARKER) == []  # not in the chat's log, its session or any prompt
    out, err = capfd.readouterr()
    assert MARKER not in out + err


@pytest.mark.parametrize(
    ("printed", "code"),
    [
        (SIGNED_OUT, "1"),  # what a signed-out claude prints
        ('{"loggedIn": true}', "1"),
        ("not json {", "0"),
        ('{"loggedIn": "true"}', "0"),
        ("[true]", "0"),
        ("", "0"),
    ],
    ids=["signed-out", "failed-call", "garbled", "not-a-boolean", "not-an-object", "empty"],
)
def test_anything_but_logged_in_true_on_exit_0_is_signed_out(
    api: TestClient, monkeypatch: pytest.MonkeyPatch, printed: str, code: str
) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_AUTH", printed)
    monkeypatch.setenv("FAKE_CLAUDE_AUTH_EXIT", code)
    assert api.get("/api/advisor").json()["loggedIn"] is False


def test_a_status_that_takes_too_long_is_signed_out(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(advisor, "AUTH_TIMEOUT", 0.3)
    monkeypatch.setenv("FAKE_CLAUDE_AUTH_SLEEP", "5")
    t = time.monotonic()
    assert api.get("/api/advisor").json()["loggedIn"] is False
    assert time.monotonic() - t < 4


@pytest.mark.parametrize("how", ["missing", "fails", "prints-nothing"])
def test_a_claude_that_is_missing_or_does_not_run_is_not_installed(
    api: TestClient, sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    if how == "missing":
        monkeypatch.setenv("AI_FACT_CLAUDE", str(sandbox.home / ".local" / "bin" / "claude"))
    elif how == "fails":
        monkeypatch.setenv("FAKE_CLAUDE_MODE", "fail")
    else:
        monkeypatch.setenv("FAKE_CLAUDE_VERSION", "")
    s = api.get("/api/advisor").json()
    assert (s["installed"], s["version"], s["loggedIn"]) == (False, None, False)
    assert not [c for c in sandbox.claude_calls() if "auth" in c["argv"]], "no sign-in status without a claude"


# ---------- installing Claude Code ----------


@dataclass
class Installer:
    """A fake curl that hands out an installer, which links the fake claude where Claude Code's installer puts it.
    While `hold` exists the installer waits, so a test can look at an install that is running."""

    target: Path
    runs: Path  # one line per run of the installer: its pid
    hold: Path


@pytest.fixture
def installer(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, installable: None) -> Installer:
    box = Installer(
        sandbox.home / ".local" / "bin" / "claude", sandbox.home.parent / "runs.log", sandbox.home.parent / "hold"
    )
    monkeypatch.setenv("AI_FACT_CLAUDE", str(box.target))
    body = f"""echo "$@" >> "{sandbox.curl_log}"
cat <<'EOF'
echo "$$" >> "{box.runs}"
while [ -e "{box.hold}" ]; do sleep 0.05; done
printf 'Setting up Claude Code...\\n\\033[1;32m10%%\\r\\033[1;32m100%%\\033[0m\\n'
mkdir -p "{box.target.parent}" && ln -s "{sandbox.claude}" "{box.target}"
echo "Claude Code successfully installed!"
EOF"""
    script(sandbox.bin / "curl", body)
    return box


def test_install_runs_claude_codes_official_installer_once_and_answers_with_the_new_status(
    api: TestClient, sandbox: Sandbox, installer: Installer
) -> None:
    r = api.post("/api/advisor/install", json={})
    assert r.status_code == 200
    body = r.json()
    assert (body["ok"], body["log"]) == (True, "Setting up Claude Code...\n100%\nClaude Code successfully installed!")
    assert body["status"] | {"history": []} == {
        "canInstall": True,
        "installed": True,
        "version": "2.1.0",
        "loggedIn": True,
        "installing": False,
        "signingIn": False,
        "history": [],
        "asking": None,
        "failed": None,
    }
    assert sandbox.curl_log.read_text() == "-fsSL https://claude.ai/install.sh\n"
    assert len(installer.runs.read_text().split()) == 1
    [run] = started(sandbox, *INSTALLER)
    assert run["argv"] == INSTALLER, "the one command, with nothing the page sent in it"
    assert (run["stdin"], run["start_new_session"]) == (subprocess.DEVNULL, True)
    assert Path(run["cwd"]).resolve() == sandbox.data.resolve()


def test_install_off_macos_and_linux_is_a_400_and_runs_nothing(
    api: TestClient, sandbox: Sandbox, installer: Installer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(advisor, "can_install", lambda: False)
    r = api.post("/api/advisor/install", json={})
    assert r.status_code == 400
    assert r.json()["error"].startswith("The advisor installs Claude Code on macOS and Linux only.")
    assert not sandbox.curl_log.exists()
    assert started(sandbox, *INSTALLER) == []


def test_install_with_claude_code_there_runs_nothing(api: TestClient, sandbox: Sandbox, installable: None) -> None:
    body = api.post("/api/advisor/install", json={}).json()
    assert (body["ok"], body["log"], body["status"]["installed"]) == (True, "Claude Code is already installed.", True)
    assert not sandbox.curl_log.exists()
    assert started(sandbox, *INSTALLER) == []


def test_while_an_install_runs_the_status_says_so_and_a_second_one_is_a_409(
    api: TestClient, sandbox: Sandbox, installer: Installer
) -> None:
    installer.hold.touch()
    first: list[Any] = []
    t = threading.Thread(target=lambda: first.append(api.post("/api/advisor/install", json={})))
    t.start()
    try:
        until(lambda: installer.runs.exists(), "the installer runs")
        s = api.get("/api/advisor").json()
        assert (s["canInstall"], s["installing"], s["signingIn"], s["installed"]) == (True, True, False, False)
        second = api.post("/api/advisor/install", json={})
        assert (second.status_code, second.json()) == (
            409,
            {"error": "Claude Code is already being installed: wait for it to finish"},
        )
    finally:
        installer.hold.unlink()
        t.join(timeout=10)
    assert first[0].json()["ok"] is True
    assert api.get("/api/advisor").json()["installing"] is False
    assert len(installer.runs.read_text().split()) == 1, "the 409 ran nothing"


def test_an_install_over_the_time_limit_is_stopped_with_everything_it_started(
    api: TestClient, sandbox: Sandbox, installer: Installer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(advisor, "INSTALL_TIMEOUT", 0.5)
    installer.hold.touch()
    body = api.post("/api/advisor/install", json={}).json()
    assert (body["ok"], body["log"]) == (False, "(stopped: the installer ran over 0.5 seconds)")
    assert body["status"]["installing"] is False
    [pid] = installer.runs.read_text().split()
    until(lambda: not alive(int(pid)), "the installer's shell is gone")
    installer.hold.unlink()
    assert api.post("/api/advisor/install", json={}).json()["ok"] is True, "the next install may run"


def test_a_failing_installer_is_not_ok_and_its_output_comes_back(
    api: TestClient, sandbox: Sandbox, installer: Installer
) -> None:
    lines = "".join(f'echo "line {i}"\n' for i in range(30))
    script(sandbox.bin / "curl", f"cat <<'EOF'\n{lines}echo 'curl: (6) Could not resolve host' >&2\nexit 3\nEOF")
    body = api.post("/api/advisor/install", json={}).json()
    assert body["ok"] is False
    assert body["log"].split("\n") == [f"line {i}" for i in range(11, 30)] + ["curl: (6) Could not resolve host"]
    assert body["status"]["installed"] is False


def test_an_installer_that_exits_0_without_installing_is_not_ok(
    api: TestClient, sandbox: Sandbox, installer: Installer
) -> None:
    script(sandbox.bin / "curl", "echo 'echo done'")
    body = api.post("/api/advisor/install", json={}).json()
    assert (body["ok"], body["log"], body["status"]["installed"]) == (False, "done", False)


# ---------- signing in ----------


@pytest.fixture
def signed_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_AUTH", SIGNED_OUT)
    monkeypatch.setenv("FAKE_CLAUDE_AUTH_EXIT", "1")


def login_pid(sandbox: Sandbox) -> int:
    f = until(lambda: (sandbox.data / ".fake-claude" / "login.pid").exists(), "the sign-in starts") and (
        sandbox.data / ".fake-claude" / "login.pid"
    )
    return int(until(lambda: f.read_text(), "the sign-in wrote its pid"))


def test_login_starts_claude_auth_login_once_with_nothing_on_its_input_and_answers_at_once(
    api: TestClient, sandbox: Sandbox, signed_out: None
) -> None:
    t = time.monotonic()
    r = api.post("/api/advisor/login", json={})
    assert time.monotonic() - t < 3, "it does not wait for the sign-in, which waits 30 seconds here"
    assert (r.status_code, r.json()) == (200, {"started": True})
    [run] = started(sandbox, "auth", "login")
    assert run["argv"] == [str(sandbox.claude), "auth", "login"]
    assert (run["stdin"], run["stdout"], run["stderr"]) == (subprocess.DEVNULL,) * 3
    assert not run["start_new_session"], "in the server's process group: Ctrl+C in its terminal stops it too"
    assert Path(run["cwd"]).resolve() == sandbox.data.resolve()
    assert run["env"]["PATH"].split(os.pathsep)[0] == str(paths.bin_dir()), "claude.env(), as every claude call"
    assert alive(login_pid(sandbox))
    s = api.get("/api/advisor").json()
    assert (s["signingIn"], s["loggedIn"], s["installing"]) == (True, False, False)
    assert len([c for c in sandbox.claude_calls() if c["argv"] == ["auth", "login"]]) == 1


def test_a_second_login_while_one_runs_is_a_409(api: TestClient, sandbox: Sandbox, signed_out: None) -> None:
    assert api.post("/api/advisor/login", json={}).json() == {"started": True}
    r = api.post("/api/advisor/login", json={})
    assert (r.status_code, r.json()) == (
        409,
        {"error": "a sign-in is already running: finish it in the browser page it opened"},
    )
    assert len(started(sandbox, "auth", "login")) == 1


def test_login_when_signed_in_runs_nothing(api: TestClient, sandbox: Sandbox) -> None:
    assert api.post("/api/advisor/login", json={}).json() == {"started": False}
    assert started(sandbox, "auth", "login") == []
    assert advisor.SIGNING_IN.locked() is False, "the next one may start"


def test_login_with_no_claude_code_is_a_400(api: TestClient, sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_FACT_CLAUDE", str(sandbox.home / ".local" / "bin" / "claude"))
    r = api.post("/api/advisor/login", json={})
    assert (r.status_code, r.json()) == (400, {"error": advisor.NOT_INSTALLED})
    assert started(sandbox, "auth", "login") == []


def test_a_sign_in_that_outlasts_the_limit_is_stopped(
    api: TestClient, sandbox: Sandbox, signed_out: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(advisor, "LOGIN_TIMEOUT", 0.5)
    assert api.post("/api/advisor/login", json={}).json() == {"started": True}
    pid = login_pid(sandbox)
    until(lambda: not api.get("/api/advisor").json()["signingIn"], "the sign-in is stopped")
    assert not alive(pid)
    assert api.get("/api/advisor").json()["loggedIn"] is False
    assert api.post("/api/advisor/login", json={}).json() == {"started": True}, "a new one may start"


def test_a_sign_in_that_finishes_shows_signed_in(
    api: TestClient, sandbox: Sandbox, signed_out: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_LOGIN", "0.5")
    assert api.post("/api/advisor/login", json={}).json() == {"started": True}
    until(lambda: api.get("/api/advisor").json()["loggedIn"], "the sign-in is done")
    until(lambda: not api.get("/api/advisor").json()["signingIn"], "the sign-in's watcher let go")
    assert api.post("/api/advisor/login", json={}).json() == {"started": False}, "signed in: nothing runs"


def test_a_sign_in_that_fails_ends_signed_out(
    api: TestClient, sandbox: Sandbox, signed_out: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_LOGIN", "fail")
    assert api.post("/api/advisor/login", json={}).json() == {"started": True}
    until(lambda: not api.get("/api/advisor").json()["signingIn"], "the sign-in ends")
    assert api.get("/api/advisor").json()["loggedIn"] is False


def test_nothing_the_sign_in_prints_reaches_a_response_a_file_or_the_terminal(
    api: TestClient,
    sandbox: Sandbox,
    signed_out: None,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_LOGIN", "0.2")
    replies = [api.post("/api/advisor/login", json={}).text]
    login_pid(sandbox)
    until(lambda: replies.append(r := api.get("/api/advisor").text) or '"loggedIn":true' in r, "the sign-in is done")
    assert not [r for r in replies if LINK in r]
    assert files_holding(sandbox.home.parent, LINK) == []
    out, err = capfd.readouterr()
    assert LINK not in out + err


# ---------- the chat ----------


def chat_calls(sandbox: Sandbox) -> list[list[str]]:
    return [c["argv"] for c in sandbox.claude_calls() if "--append-system-prompt-file" in c["argv"]]


def claude_code(monkeypatch: pytest.MonkeyPatch, version: str) -> None:
    """The fake claude reports this version and, as Claude Code does, refuses an option newer than it."""
    monkeypatch.setenv("FAKE_CLAUDE_VERSION", f"{version} (Claude Code)")
    monkeypatch.setenv("FAKE_CLAUDE_OPTIONS", json.dumps(KNOWN_FROM))


def test_the_first_turn_makes_the_advisors_session_and_the_next_resumes_it(
    api: TestClient, sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    claude_code(monkeypatch, "2.1.358")
    first = api.post("/api/advisor/chat", json={"q": GUIDE_Q}).json()
    second = api.post("/api/advisor/chat", json={"q": "done, what next?"}).json()
    one, two = chat_calls(sandbox)
    sid = json.loads(paths.advisor_session_file().read_text())["id"]
    context = ["--append-system-prompt-file", str(paths.advisor_context()), "--system-prompt-snapshot", "off"]
    assert one[:-3] == ["-p", "--restricted", "--strict-mcp-config", "--tools", "", *context]
    assert one[-3:-1] == ["--session-id", sid]
    assert two[-3:-1] == ["--resume", sid]
    assert two[:-3] == one[:-3], "the same flags and context file on every turn"
    assert "--model" not in one + two, "the account's default model answers"
    assert one[-1].startswith("Current setup, read by ai-fact just now:\n")
    assert one[-1].endswith(f"\n\nThe person says:\n{GUIDE_Q}")
    assert two[-1].endswith("\n\nThe person says:\ndone, what next?")
    assert first["answer"].startswith(f"fake reply (session {sid}) to: Current setup")
    assert second["answer"].startswith(f"fake reply (session {sid}) to:")
    history = api.get("/api/advisor").json()["history"]
    assert [(m["who"], m["text"]) for m in history] == [
        ("you", GUIDE_Q),
        ("advisor", first["answer"]),
        ("you", "done, what next?"),
        ("advisor", second["answer"]),
    ]
    assert all(m["at"] for m in history)


def test_the_advisors_session_is_its_own_file_and_an_agent_named_advisor_keeps_its_own(
    api: TestClient, sandbox: Sandbox
) -> None:
    agents = {"advisor": str(uuid.uuid4())}
    paths.sessions_file().parent.mkdir(parents=True)
    paths.sessions_file().write_text(json.dumps(agents))
    assert "answer" in api.post("/api/advisor/chat", json={"q": "hi"}).json()
    [argv] = chat_calls(sandbox)
    mine = json.loads(paths.advisor_session_file().read_text())["id"]
    assert argv[-3:-1] == ["--session-id", mine]
    assert mine != agents["advisor"]
    assert json.loads(paths.sessions_file().read_text()) == agents
    assert paths.advisor_session_file() != paths.sessions_file()


def test_a_failed_turn_saves_no_session_and_no_message(
    api: TestClient, sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "fail")
    assert api.post("/api/advisor/chat", json={"q": "hi"}).json() == {
        "error": "the advisor could not answer: error: session gone"
    }
    assert not paths.advisor_session_file().exists()
    assert not paths.advisor_log().exists()


def test_a_turn_that_answers_nothing_is_an_error(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(advisor.claude, "advisor_turn", lambda **kw: (0, "  "))
    assert api.post("/api/advisor/chat", json={"q": "hi"}).json() == {"error": "the advisor could not answer"}
    assert not paths.advisor_session_file().exists()


@pytest.mark.parametrize("saved", ["not json", '{"id": "not-a-uuid"}', "[]", '{"other": 1}', '"x"'])
def test_a_broken_session_file_starts_a_new_session(api: TestClient, sandbox: Sandbox, saved: str) -> None:
    f = paths.advisor_session_file()
    f.parent.mkdir(parents=True)
    f.write_text(saved)
    assert "answer" in api.post("/api/advisor/chat", json={"q": "hi"}).json()
    [argv] = chat_calls(sandbox)
    assert argv[-3:-1] == ["--session-id", json.loads(f.read_text())["id"]]


def test_a_session_that_will_not_resume_is_replaced_by_a_new_one(
    api: TestClient, sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = str(uuid.uuid4())
    paths.advisor_session_file().parent.mkdir(parents=True)
    paths.advisor_session_file().write_text(json.dumps({"id": old}))
    real = claude.advisor_turn

    def turn(**kw: Any) -> tuple[int, str]:
        return (1, "No conversation found") if not kw["create"] else real(**kw)

    monkeypatch.setattr(advisor.claude, "advisor_turn", turn)
    assert "answer" in api.post("/api/advisor/chat", json={"q": "hi"}).json()
    new = json.loads(paths.advisor_session_file().read_text())["id"]
    assert new != old
    assert [a[-3:-1] for a in chat_calls(sandbox)] == [["--session-id", new]]


@pytest.mark.parametrize(("version", "off"), [("2.1.266", False), ("2.1.267", True)])
def test_the_snapshot_goes_off_only_on_a_claude_code_that_has_the_flag(
    api: TestClient, sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, version: str, off: bool
) -> None:
    claude_code(monkeypatch, version)  # 2.1.267 added --system-prompt-snapshot
    r = api.post("/api/advisor/chat", json={"q": "hi"})
    assert "answer" in r.json(), r.text
    [argv] = chat_calls(sandbox)
    context = ["--append-system-prompt-file", str(paths.advisor_context())]
    snapshot = ["--system-prompt-snapshot", "off"] if off else []
    assert argv[:-3] == ["-p", "--restricted", "--strict-mcp-config", "--tools", "", *context, *snapshot]


@pytest.mark.parametrize("resumed", [False, True], ids=["first-turn", "resumed-turn"])
def test_a_claude_code_too_old_for_the_advisor_is_told_to_update_and_nothing_is_saved(
    api: TestClient, sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, resumed: bool
) -> None:
    f, old = paths.advisor_session_file(), {"id": str(uuid.uuid4())}
    if resumed:
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps(old))
    claude_code(monkeypatch, "2.1.247")  # before --restricted, which the advisor always passes
    r = api.post("/api/advisor/chat", json={"q": "hi"})
    said = "Claude Code 2.1.247 is too old for the advisor: update it with claude update, then ask again"
    assert (r.status_code, r.json()) == (200, {"error": said})
    assert len(chat_calls(sandbox)) == 1, "not asked again in a new session"
    assert (json.loads(f.read_text()) if f.exists() else None) == (old if resumed else None), "no session saved"
    assert not paths.advisor_log().exists()


def test_a_claude_code_too_old_whose_version_cannot_be_read_is_told_to_update_too(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    claude_code(monkeypatch, "2.1.247")
    monkeypatch.setattr(advisor, "_version", lambda: None)
    said = "Claude Code is too old for the advisor: update it with claude update, then ask again"
    assert api.post("/api/advisor/chat", json={"q": "hi"}).json() == {"error": said}


@pytest.mark.parametrize(
    "body",
    [{"q": ""}, {"q": "  \n "}, {}, {"q": 5}, {"q": "x" * 4001}, {"q": " " + "x" * 4001 + " "}, "not an object"],
    ids=["empty", "blank", "no-q", "not-text", "too-long", "too-long-trimmed", "not-an-object"],
)
def test_a_blank_or_too_long_question_is_a_400_that_writes_nothing(
    api: TestClient, sandbox: Sandbox, body: Any
) -> None:
    r = api.post("/api/advisor/chat", content=json.dumps(body))
    too_long = isinstance(body, dict) and isinstance(body.get("q"), str) and len(body["q"].strip()) > 4000
    want = "a question is at most 4000 characters" if too_long else "type a question first"
    assert (r.status_code, r.json()) == (400, {"error": want})
    assert sandbox.claude_calls() == []
    assert not paths.advisor_log().exists()
    assert not paths.advisor_session_file().exists()


def test_a_question_of_4000_characters_is_asked(api: TestClient, sandbox: Sandbox) -> None:
    assert "answer" in api.post("/api/advisor/chat", json={"q": " " + "x" * 4000 + "\n"}).json()
    [argv] = chat_calls(sandbox)
    assert argv[-1].endswith("\nThe person says:\n" + "x" * 4000)


def test_a_second_turn_while_one_runs_is_a_409_that_writes_nothing(
    api: TestClient, sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_SLEEP", "2")
    first: list[Any] = []
    t = threading.Thread(target=lambda: first.append(api.post("/api/advisor/chat", json={"q": "one"}).json()))
    t.start()
    try:
        until(lambda: chat_calls(sandbox), "the first turn runs")
        r = api.post("/api/advisor/chat", json={"q": "two"})
        assert (r.status_code, r.json()) == (409, {"error": "the advisor is still answering the last question"})
    finally:
        t.join(timeout=20)
    assert "answer" in first[0]
    assert len(chat_calls(sandbox)) == 1
    assert advisor.history()[0]["text"] == "one"


@contextlib.contextmanager
def turning(api: TestClient, monkeypatch: pytest.MonkeyPatch, q: str) -> Iterator[list[Any]]:
    """Asks q and holds the turn in claude.advisor_turn until the block ends; the list yielded gets the response then."""
    held, go = threading.Event(), threading.Event()
    real = claude.advisor_turn

    def hold(**kw: Any) -> tuple[int, str]:
        held.set()
        go.wait(10)
        return real(**kw)

    monkeypatch.setattr(advisor.claude, "advisor_turn", hold)
    done: list[Any] = []
    t = threading.Thread(target=lambda: done.append(api.post("/api/advisor/chat", json={"q": q})))
    t.start()
    try:
        assert held.wait(10), "the turn runs"
        yield done
    finally:
        go.set()
        t.join(timeout=20)


def test_while_a_turn_runs_the_chat_names_its_question_and_then_holds_it_with_the_answer(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    with turning(api, monkeypatch, " what next? ") as done:
        r = api.get("/api/advisor/chat")
        assert (r.status_code, r.json()) == (200, {"history": [], "asking": "what next?", "failed": None})
        assert api.get("/api/advisor").json()["asking"] == "what next?", "the status says so too"
    answer = done[0].json()["answer"]
    for r in (api.get("/api/advisor/chat").json(), api.get("/api/advisor").json()):
        assert r["asking"] is None
        assert [(m["who"], m["text"]) for m in r["history"]] == [("you", "what next?"), ("advisor", answer)]


def test_a_turn_goes_into_the_chat_under_the_lock_a_read_of_the_chat_waits_for(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    held: list[bool] = []
    real = chats.append

    def append(f: Any, messages: Any) -> None:
        held.append(advisor.GUARD.locked())
        real(f, messages)

    monkeypatch.setattr(chats, "append", append)
    assert "answer" in api.post("/api/advisor/chat", json={"q": "hi"}).json()
    assert held == [True], "the pair went in with the lock held, as asking ended"
    got: list[Any] = []
    with advisor.GUARD:
        t = threading.Thread(target=lambda: got.append(api.get("/api/advisor/chat")))
        t.start()
        t.join(0.3)
        assert t.is_alive(), "the read waits for the lock"
    t.join(10)
    assert [m["who"] for m in got[0].json()["history"]] == ["you", "advisor"]


def test_clearing_the_chat_deletes_it_and_its_session_so_the_next_turn_begins_a_new_one(
    api: TestClient, sandbox: Sandbox
) -> None:
    assert "answer" in api.post("/api/advisor/chat", json={"q": "one"}).json()
    first = json.loads(paths.advisor_session_file().read_text())["id"]
    r = api.delete("/api/advisor/chat")
    assert (r.status_code, r.json()) == (200, {"ok": True})
    assert (paths.advisor_log().exists(), paths.advisor_session_file().exists()) == (False, False)
    assert api.get("/api/advisor/chat").json() == {"history": [], "asking": None, "failed": None}
    assert "answer" in api.post("/api/advisor/chat", json={"q": "two"}).json()
    argv = chat_calls(sandbox)[-1]
    new = json.loads(paths.advisor_session_file().read_text())["id"]
    assert (argv[-3:-1], "--resume" in argv) == (["--session-id", new], False)
    assert new != first
    history = advisor.history()
    assert (len(history), history[0]["text"]) == (2, "two"), "only the new turn"
    assert api.delete("/api/advisor/chat").json() == {"ok": True}
    assert api.delete("/api/advisor/chat").json() == {"ok": True}, "a chat already empty clears too"


def test_clearing_the_chat_while_a_turn_runs_is_a_409_that_deletes_nothing(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "answer" in api.post("/api/advisor/chat", json={"q": "one"}).json()
    sid = paths.advisor_session_file().read_text()
    with turning(api, monkeypatch, "two") as done:
        r = api.delete("/api/advisor/chat")
        assert (r.status_code, r.json()) == (409, {"error": "the advisor is still answering the last question"})
    assert "answer" in done[0].json()
    assert [m["text"] for m in advisor.history()][::2] == ["one", "two"]
    assert paths.advisor_session_file().read_text() == sid, "the same session"


def test_a_chat_with_no_claude_code_says_so(api: TestClient, sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_FACT_CLAUDE", str(sandbox.home / "nope"))
    assert api.post("/api/advisor/chat", json={"q": "hi"}).json() == {"error": advisor.NOT_INSTALLED}
    assert not paths.advisor_log().exists()


@pytest.mark.parametrize(
    ("error", "said"),
    [
        (FileNotFoundError(), advisor.NOT_INSTALLED),  # claude went away after the check
        (subprocess.TimeoutExpired("claude", 180), "the advisor took too long to answer: ask again"),
    ],
)
def test_a_turn_that_cannot_run_or_takes_too_long_says_so(
    api: TestClient, monkeypatch: pytest.MonkeyPatch, error: Exception, said: str
) -> None:
    def turn(**kw: Any) -> tuple[int, str]:
        raise error

    monkeypatch.setattr(advisor.claude, "advisor_turn", turn)
    assert api.post("/api/advisor/chat", json={"q": "hi"}).json() == {"error": said}
    assert not paths.advisor_session_file().exists()


def test_the_chat_log_recovers_from_a_torn_line_and_history_is_the_last_50_cleaned(api: TestClient) -> None:
    f = paths.advisor_log()
    f.parent.mkdir(parents=True)
    rows = [{"who": "you", "text": f"q{i}\u0000", "at": "2026-12-31T10:00:00+00:00"} for i in range(60)]
    odd = ["not json", json.dumps([1]), json.dumps({"who": "you"}), json.dumps({"who": 1, "text": "x"})]
    f.write_text("".join(json.dumps(r) + "\n" for r in rows) + "\n".join(odd) + "\n" + '{"who": "you", "te')
    assert "answer" in api.post("/api/advisor/chat", json={"q": "hi"}).json()
    lines = f.read_text().split("\n")
    assert lines[-4] == '{"who": "you", "te', "the torn line ends with a newline, so it swallows nothing"
    history = api.get("/api/advisor").json()["history"]
    assert len(history) == 50
    assert [m["text"] for m in history[:3]] == ["q12\ufffd", "q13\ufffd", "q14\ufffd"], "a NUL shows as U+FFFD"
    assert (history[-2]["who"], history[-2]["text"]) == ("you", "hi")


# ---------- what the advisor remembers ----------

MEMORY = "This is your memory of earlier conversations with this person:\n"  # what starts its memory in a prompt


def remembered() -> list[tuple[str, str]]:
    """The advisor's rows in the memory table, newest first, as (kind, text)."""
    return [(r["kind"], r["text"]) for r in memory.recall("__advisor__", "", k=50)["results"]]


def record_turns(monkeypatch: pytest.MonkeyPatch, resume_fails: bool = False) -> list[dict[str, Any]]:
    """What each claude.advisor_turn call gets from now on. The fake claude answers it, but with resume_fails a
    resume fails, as a lost session's does."""
    seen: list[dict[str, Any]] = []
    real = claude.advisor_turn

    def turn(**kw: Any) -> tuple[int, str]:
        seen.append(kw)
        return (1, "No conversation found") if resume_fails and not kw["create"] else real(**kw)

    monkeypatch.setattr(advisor.claude, "advisor_turn", turn)
    return seen


def test_an_answered_turn_is_remembered_with_the_first_300_characters_of_its_answer(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    answer = "x" * 300 + "y" * 100
    monkeypatch.setattr(advisor.claude, "advisor_turn", lambda **kw: (0, answer))
    assert api.post("/api/advisor/chat", json={"q": "how do I add Slack?"}).json() == {"answer": answer}
    assert remembered() == [("qa", f"Q: how do I add Slack? — A: {'x' * 300}")]
    assert advisor.history()[-1]["text"] == answer, "the chat keeps the whole answer"


@pytest.mark.parametrize(
    ("lost", "creates"),
    [(None, [False]), ("file-gone", [True]), ("will-not-resume", [False, True])],
    ids=["resumed", "its-file-is-gone", "it-will-not-resume"],
)
def test_the_next_turn_carries_the_advisors_memory_in_its_session_or_a_new_one(
    api: TestClient, monkeypatch: pytest.MonkeyPatch, lost: str | None, creates: list[bool]
) -> None:
    first = api.post("/api/advisor/chat", json={"q": "how do I add the Slack connector?"}).json()["answer"]
    [row] = memory.recall("__advisor__", "", k=50)["results"]
    if lost == "file-gone":
        paths.advisor_session_file().unlink()
    seen = record_turns(monkeypatch, resume_fails=lost == "will-not-resume")
    assert "answer" in api.post("/api/advisor/chat", json={"q": "and its Slack target?"}).json()
    line = f"- [{row['at']}] Q: how do I add the Slack connector? — A: {first}"
    want = f"{advisor.snapshot(advisor._version())}\n\n{MEMORY}{line}\n\nThe person says:\nand its Slack target?"
    assert [(kw["create"], kw["prompt"]) for kw in seen] == [(create, want) for create in creates]


@pytest.mark.parametrize("reply", [(1, "error: overloaded"), (0, "  ")], ids=["exit-1", "empty-answer"])
def test_a_turn_that_did_not_answer_adds_nothing_to_the_advisors_memory(
    api: TestClient, monkeypatch: pytest.MonkeyPatch, reply: tuple[int, str]
) -> None:
    first = api.post("/api/advisor/chat", json={"q": "how do I add Slack?"}).json()["answer"]
    kept = [("qa", f"Q: how do I add Slack? — A: {first}")]
    assert remembered() == kept
    monkeypatch.setattr(advisor.claude, "advisor_turn", lambda **kw: reply)
    assert "error" in api.post("/api/advisor/chat", json={"q": "and the Slack channel?"}).json()
    assert remembered() == kept


@pytest.mark.parametrize("broken", ["recall", "remember", "index.db"])
def test_a_memory_that_fails_never_stops_the_advisor_answering(
    api: TestClient, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    """recall or remember raising, or both, as sqlite makes them when index.db is not a database."""
    raised: list[str] = []

    def spy(name: str) -> Callable[..., Any]:
        real = getattr(memory, name)

        def call(*args: Any, **kw: Any) -> Any:
            try:
                if name == broken:
                    raise sqlite3.DatabaseError("database disk image is malformed")
                return real(*args, **kw)
            except Exception:
                raised.append(name)
                raise

        return call

    for name in ("recall", "remember"):
        monkeypatch.setattr(memory, name, spy(name))
    if broken == "index.db":
        paths.db_file().parent.mkdir(parents=True, exist_ok=True)
        paths.db_file().write_bytes(b"not a database\n" * 100)
    r = api.post("/api/advisor/chat", json={"q": "how do I add Slack?"}).json()
    assert raised == (["recall", "remember"] if broken == "index.db" else [broken]), "it asked its memory"
    assert "answer" in r
    assert [(m["who"], m["text"]) for m in advisor.history()] == [
        ("you", "how do I add Slack?"),
        ("advisor", r["answer"]),
    ]


def test_clear_deletes_the_advisors_memory_too_so_what_was_cleared_never_comes_back_in_a_prompt(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    memory.remember("dev", "Q: how do I add Slack? — A: dev says ask the admin", {}, kind="qa")  # an agent's own
    memory.remember("__advisor__", "a note of the advisor's", {}, kind="note")  # every kind of its row goes
    first = api.post("/api/advisor/chat", json={"q": "how do I add Slack?"}).json()["answer"]
    assert remembered() == [("qa", f"Q: how do I add Slack? — A: {first}"), ("note", "a note of the advisor's")]
    assert api.delete("/api/advisor/chat").json() == {"ok": True}
    assert remembered() == []
    assert [r["text"] for r in memory.recall("dev", "", k=50)["results"]] == [
        "Q: how do I add Slack? — A: dev says ask the admin"
    ], "an agent's memory stays"
    seen = record_turns(monkeypatch)
    assert "answer" in api.post("/api/advisor/chat", json={"q": "and the Slack channel?"}).json()
    assert [MEMORY in kw["prompt"] for kw in seen] == [False], "the next prompt carries nothing from before the Clear"


def test_a_clear_whose_memory_cannot_be_deleted_deletes_nothing_and_says_why(api: TestClient) -> None:
    """index.db broken: recall fails on it too, so the advisor still answers, but a Clear cannot say the memory went."""
    assert "answer" in api.post("/api/advisor/chat", json={"q": "one"}).json()
    paths.db_file().write_bytes(b"not a database\n" * 100)
    r = api.delete("/api/advisor/chat")
    assert (r.status_code, r.json()) == (500, {"error": "file is not a database"})
    assert [m["text"] for m in advisor.history()][:1] == ["one"], "the chat stays"
    assert paths.advisor_session_file().exists(), "and its session"


def test_a_turn_is_remembered_in_the_hold_that_shows_its_answer_while_its_question_is_still_asked(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    at_save: list[tuple[bool, str | None, bool]] = []
    real = memory.remember

    def remember(*args: Any, **kw: Any) -> Any:
        at_save.append((advisor.GUARD.locked(), advisor.ASKING.get("q"), paths.advisor_log().exists()))
        return real(*args, **kw)

    monkeypatch.setattr(memory, "remember", remember)
    assert "answer" in api.post("/api/advisor/chat", json={"q": "hi"}).json()
    assert at_save == [(True, "hi", False)], "under the lock, still asking, and the answer not yet in the chat"


def test_a_clear_as_soon_as_the_answer_shows_finds_the_turn_remembered_and_deletes_that_too(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page's Clear comes on once a poll shows the answer: the save must be done by then, or it lands after."""
    saving, go = threading.Event(), threading.Event()
    real = memory.remember

    def slow(*args: Any, **kw: Any) -> Any:  # as an embedder loading, or index.db busy with another writer
        saving.set()
        go.wait(10)
        return real(*args, **kw)

    monkeypatch.setattr(memory, "remember", slow)
    cleared: list[Any] = []

    def page() -> None:  # polls as a box opened again mid-turn does, then clicks Clear
        until(lambda: api.get("/api/advisor/chat").json()["history"], "the answer shows")
        cleared.append(api.delete("/api/advisor/chat").json())

    t = threading.Thread(target=lambda: api.post("/api/advisor/chat", json={"q": "how do I add Slack?"}))
    t.start()
    try:
        assert saving.wait(10), "the turn answered and is saving it"
        p = threading.Thread(target=page)
        p.start()
        p.join(0.5)
        go.set()
        p.join(20)
    finally:
        go.set()
        t.join(20)
    assert cleared == [{"ok": True}]
    assert remembered() == [], "what was cleared never comes back in a prompt"


def test_a_box_opened_again_while_a_turn_fails_reads_the_error_its_request_got(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    claude_code(monkeypatch, "2.1.247")  # too old: before --restricted, which the advisor always passes
    with turning(api, monkeypatch, "hi") as done:
        assert api.get("/api/advisor/chat").json() == {"history": [], "asking": "hi", "failed": None}
    said = "Claude Code 2.1.247 is too old for the advisor: update it with claude update, then ask again"
    assert done[0].json() == {"error": said}
    kept = {"history": [], "asking": None, "failed": {"q": "hi", "error": said}}
    assert api.get("/api/advisor/chat").json() == kept
    assert {k: api.get("/api/advisor").json()[k] for k in kept} == kept, "the status says so too"
    assert api.delete("/api/advisor/chat").json() == {"ok": True}
    assert api.get("/api/advisor/chat").json()["failed"] is None, "a Clear ends it"


def test_a_turn_that_raises_leaves_its_error_for_a_box_opened_again(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(text: str) -> dict[str, Any]:
        raise RuntimeError("the session file could not be read")

    monkeypatch.setattr(advisor, "_turn", broken)
    with contextlib.suppress(RuntimeError):  # the request answers 500 with it
        api.post("/api/advisor/chat", json={"q": "hi"})
    failed = {"q": "hi", "error": "the session file could not be read"}
    assert api.get("/api/advisor/chat").json() == {"history": [], "asking": None, "failed": failed}


def test_the_failure_a_poll_reads_goes_when_the_next_turn_starts(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    real, said = claude.advisor_turn, "the advisor could not answer: error: overloaded"
    monkeypatch.setattr(advisor.claude, "advisor_turn", lambda **kw: (1, "error: overloaded"))
    assert api.post("/api/advisor/chat", json={"q": "one"}).json() == {"error": said}
    assert api.get("/api/advisor/chat").json()["failed"] == {"q": "one", "error": said}
    monkeypatch.setattr(advisor.claude, "advisor_turn", real)
    with turning(api, monkeypatch, "two"):
        assert api.get("/api/advisor/chat").json() == {"history": [], "asking": "two", "failed": None}
    assert api.get("/api/advisor/chat").json()["failed"] is None


def test_the_advisor_recalls_its_own_memory_and_never_an_agents(api: TestClient, sandbox: Sandbox) -> None:
    for agent in ("dev", "advisor"):  # an agent may be named advisor: its memory is still its own
        memory.remember(agent, f"Q: how do I add Slack? — A: {agent} says ask the admin", {}, kind="qa")
    first = api.post("/api/advisor/chat", json={"q": "how do I add Slack?"}).json()["answer"]
    [own] = memory.recall("__advisor__", "", k=50)["results"]
    assert "answer" in api.post("/api/advisor/chat", json={"q": "and the Slack channel?"}).json()
    one, two = (argv[-1] for argv in chat_calls(sandbox))
    snap = advisor.snapshot(advisor._version())
    assert one == f"{snap}\n\nThe person says:\nhow do I add Slack?", "no memory of its own yet, and none of theirs"
    line = f"- [{own['at']}] Q: how do I add Slack? — A: {first}"
    assert two == f"{snap}\n\n{MEMORY}{line}\n\nThe person says:\nand the Slack channel?"


# ---------- what the advisor is told ----------


def save_config(doc: dict[str, Any]) -> None:
    paths.config_file().parent.mkdir(parents=True, exist_ok=True)
    paths.config_file().write_text(json.dumps(doc))


def asked(api: TestClient, sandbox: Sandbox) -> str:
    """The setup snapshot the advisor was sent with a question."""
    assert "answer" in api.post("/api/advisor/chat", json={"q": "hi"}).json()
    return chat_calls(sandbox)[-1][-1].split("\n\nThe person says:\n")[0]


def test_the_snapshot_names_connectors_and_never_their_targets_notes_or_settings(
    api: TestClient, sandbox: Sandbox
) -> None:
    secrets = ["db.internal.example", "hunter2", "tracker.internal.example", "Zone/Secret"]
    save_config(
        {
            "playbooks": [],
            "connectors": [
                {"type": "mysql", "name": "Prod DB", "target": "db.internal.example:3306", "note": "pw hunter2"},
                {"type": "slack", "name": "Slack", "target": "", "note": ""},
            ],
            "trackerBase": "https://tracker.internal.example/browse/",
            "timeZone": "Zone/Secret",
        }
    )
    snap = asked(api, sandbox)
    assert "- Connectors set up (a target filled in): Prod DB (1 not)" in snap
    assert "- Ticket link base: set\n- Time zone: set" in snap
    assert not [s for s in secrets if s in snap]
    assert "- Claude Code: 2.1.0, signed in" in snap


def test_the_snapshot_counts_what_is_saved_and_installed_in_under_1500_characters(
    api: TestClient, sandbox: Sandbox
) -> None:
    long = "N" * 80
    save_config(
        {
            "playbooks": [{"name": f"{long} watcher {i}"} for i in range(10)] + [{"name": "Live one"}, "odd"],
            "skills": [{"name": "Hand made"}, {"name": "Not installed"}],
            "agents": [{"name": "dev"}, 3],
            "workflows": [{"name": "Fix"}],
            "tasks": [{"status": "done"}, {"status": "done"}, {"status": "queued"}, {}],
            "connectors": [{"type": "github", "name": f"{long} {i}", "target": "x"} for i in range(9)],
        }
    )
    sandbox.spec("live-one", {"kind": "playbook"})
    (sandbox.home / ".claude" / "skills" / "hand-made").mkdir(parents=True)
    (sandbox.home / ".claude" / "skills" / "hand-made" / "SKILL.md").write_text("x")
    (sandbox.data / "playbooks").mkdir()
    drafts = {"use-airflow": {"status": "installed"}, "a-draft": {"status": "draft"}, "odd": 1}
    (sandbox.data / "playbooks" / "drafts.json").write_text(json.dumps(drafts))
    snap = asked(api, sandbox)
    assert len(snap) < 1500
    assert "- Saved config: 11 watchers, 2 playbooks written by hand, 1 agents, 1 workflows, 4 tasks (2 done, " in snap
    assert "1 no status, 1 queued)" in snap
    assert "- Watchers installed: Live one (10 not)" in snap
    assert "- Playbooks installed: use-airflow, Hand made\n" in snap
    assert f"- Connectors set up (a target filled in): {'N' * 30}, " in snap
    assert " and 3 more (0 not)" in snap
    assert "- Ticket link base: not set\n- Time zone: not set" in snap


def test_with_nothing_saved_the_snapshot_says_it_shows_the_starter_examples(api: TestClient, sandbox: Sandbox) -> None:
    snap = asked(api, sandbox)
    assert "- Saved config (nothing saved yet: the starter examples): 6 watchers," in snap
    assert "- Watchers installed: none (6 not)" in snap


def test_a_saved_config_that_is_not_an_object_counts_as_empty(api: TestClient, sandbox: Sandbox) -> None:
    paths.config_file().parent.mkdir(parents=True)
    paths.config_file().write_text("[1, 2]")
    assert "- Saved config: 0 watchers, 0 playbooks written by hand, 0 agents, 0 workflows, 0 tasks\n" in asked(
        api, sandbox
    )


@pytest.mark.parametrize(
    ("saved", "line"),
    [
        ({"playbooks": [{"name": "Watch " + "the queue " * 30}]}, "- Watchers installed: none (1 not)\n"),
        ({"skills": [{"name": "y" * 300}]}, "- Playbooks installed: none\n"),
    ],
    ids=["watcher", "hand-made-playbook"],
)
def test_a_name_too_long_for_a_file_name_is_not_installed_and_the_chat_still_answers(
    api: TestClient, sandbox: Sandbox, saved: dict[str, Any], line: str
) -> None:
    for d in (paths.runs_dir(), paths.logs_dir(), paths.skills_dir()):  # as `ai-fact setup` makes them
        d.mkdir(parents=True, exist_ok=True)
    save_config(saved)
    assert line in asked(api, sandbox)
    assert line in asked(api, sandbox), "and on every turn after"


# ---------- what the advisor knows about ai-fact ----------

ROOT = Path(__file__).resolve().parents[2]
HEADINGS = [
    "# Your guide (advisor.md)",
    "# ai-fact's README (README.md)",
    "# ai-fact's architecture notes (docs/ARCHITECTURE.md)",
]


@pytest.fixture
def docs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Copies of the guide, the README and the architecture notes, read by the advisor instead: a test may change or
    delete one."""
    copies = [tmp_path / "docs" / name for name in ("advisor.md", "README.md", "ARCHITECTURE.md")]
    copies[0].parent.mkdir()
    for copy, doc in zip(copies, [paths.advisor_guide(), *paths.own_docs()], strict=True):
        copy.write_text(doc.read_text())
    monkeypatch.setattr(paths, "advisor_guide", lambda: copies[0])
    monkeypatch.setattr(paths, "own_docs", lambda: copies[1:])
    return copies


def read_at_launch(sandbox: Sandbox) -> list[str | None]:
    """The context file's text as each chat call's claude read it when it started: the fake reads it then."""
    return [c["appended"] for c in sandbox.claude_calls() if "--append-system-prompt-file" in c["argv"]]


def test_the_advisor_reads_its_guide_then_the_readme_then_the_architecture_notes(
    api: TestClient, sandbox: Sandbox
) -> None:
    assert "answer" in api.post("/api/advisor/chat", json={"q": "how does a task run?"}).json()
    [argv] = chat_calls(sandbox)
    [text] = read_at_launch(sandbox)
    guide, readme, notes = (ROOT / d for d in ("src/ai_fact/advisor.md", "README.md", "docs/ARCHITECTURE.md"))
    assert (argv[argv.index("--append-system-prompt-file") + 1], text) == (
        str(paths.advisor_context()),
        f"{HEADINGS[0]}\n\n{guide.read_text().strip()}\n\n"
        f"{HEADINGS[1]}\n\n{readme.read_text().strip()}\n\n"
        f"{HEADINGS[2]}\n\n{notes.read_text().strip()}\n",
    )


def test_the_context_file_is_rewritten_only_when_its_text_changed(
    api: TestClient, sandbox: Sandbox, docs: list[Path]
) -> None:
    def ask() -> tuple[int, int]:
        assert "answer" in api.post("/api/advisor/chat", json={"q": "hi"}).json()
        st = paths.advisor_context().stat()
        return st.st_ino, st.st_mtime_ns

    first = ask()
    assert ask() == first, "nothing changed: the file was left as it was"
    docs[2].write_text("# Architecture\n\nA part added since.\n")
    assert ask() != first
    one, two, three = read_at_launch(sandbox)
    assert one == two != three
    assert three.endswith(f"{HEADINGS[2]}\n\n# Architecture\n\nA part added since.\n"), "the next turn read the change"
    assert [p.name for p in paths.runs_dir().iterdir() if p.name.startswith(".")] == [], "no temporary file is left"


@pytest.mark.parametrize("gone", [0, 1, 2], ids=["guide", "readme", "architecture"])
def test_a_doc_this_install_lacks_is_left_out_and_the_advisor_still_answers(
    api: TestClient, sandbox: Sandbox, docs: list[Path], gone: int
) -> None:
    texts = [d.read_text().strip() for d in docs]
    docs[gone].unlink()
    assert "answer" in api.post("/api/advisor/chat", json={"q": "hi"}).json()
    kept = [f"{h}\n\n{t}\n" for i, (h, t) in enumerate(zip(HEADINGS, texts, strict=True)) if i != gone]
    assert read_at_launch(sandbox) == ["\n".join(kept)]


# ---------- the sandbox ----------


@pytest.mark.parametrize("how", ["by-path", "on-path", "through-a-link-in-the-test-folder"])
def test_a_claude_outside_the_tests_folder_fails_the_test_and_never_runs(
    sandbox: Sandbox, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    ran = elsewhere / "ran"
    real = script(elsewhere / "claude", f'touch "{ran}"')
    argv = [str(real)]
    if how == "on-path":
        monkeypatch.setenv("PATH", f"{elsewhere}{os.pathsep}{os.environ['PATH']}")
        (sandbox.bin / "claude").unlink()
        argv = ["claude"]
    elif how == "through-a-link-in-the-test-folder":
        (sandbox.bin / "claude").unlink()
        (sandbox.bin / "claude").symlink_to(real)
        argv = [str(sandbox.bin / "claude")]
    with pytest.raises(pytest.fail.Exception, match="would run a claude outside its folder"):
        subprocess.run([*argv, "--version"], check=False)
    assert not ran.exists()
    assert sandbox.refused == [argv[0] if how != "on-path" else str(real)]
    sandbox.refused.clear()  # refused as it should be: not a failure of this test


@pytest.mark.parametrize("name", ["claude", "curl"])
def test_a_shell_that_misses_the_fake_stops_at_the_refusing_one_not_the_real_one(sandbox: Sandbox, name: str) -> None:
    (sandbox.bin / name).unlink()
    refuser = str(sandbox.bin.parent / "refuse" / name)
    r = subprocess.run(
        ["bash", "-c", f"command -v {name}; {name} --version"], capture_output=True, text=True, check=False
    )
    assert r.stdout.splitlines() == [refuser]
    assert r.returncode == 127
    assert sandbox.refused_log.read_text().split() == [refuser]
    sandbox.refused_log.unlink()  # refused as it should be: not a failure of this test
