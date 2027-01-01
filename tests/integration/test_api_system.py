"""GET /api/ping, /api/limits (how many agents fit on this machine) and /api/usage (Claude Code's usage meters)."""

import json
import types
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from ai_fact import paths
from ai_fact.services import system
from tests.conftest import Sandbox, script
from tests.integration.api_client import page_client

GB = 1024**3
METERS = [  # what tests/fakes/fake_claude.py prints for /usage
    {"label": "Current session", "used": 17, "resets": "resets Dec 31 at 4:30am"},
    {"label": "Current week (all models)", "used": 22, "resets": "resets Jan 4, 2027 at 10pm"},
]


@pytest.fixture
def api() -> Iterator[TestClient]:
    with page_client() as client:
        yield client


def no_sysconf(name: str) -> int:
    raise ValueError(f"unrecognized configuration name {name}")


def test_ping(api: TestClient) -> None:
    assert api.get("/api/ping").json() == {"ok": True}


@pytest.mark.parametrize(
    ("cores", "memory", "limits"),
    [
        (8, 16 * GB, {"cores": 8, "memGB": 16, "maxAgents": 16}),  # two per core
        (8, 6 * GB, {"cores": 8, "memGB": 6, "maxAgents": 6}),  # one per GB
        (1, 1 * GB, {"cores": 1, "memGB": 1, "maxAgents": 2}),  # never fewer than two
        (None, 64 * GB, {"cores": 2, "memGB": 64, "maxAgents": 4}),  # cores unknown: two
    ],
)
def test_how_many_agents_fit_on_this_machine(
    api: TestClient, monkeypatch: pytest.MonkeyPatch, cores: int | None, memory: int, limits: dict[str, int]
) -> None:
    pages = {"SC_PHYS_PAGES": memory // 4096, "SC_PAGE_SIZE": 4096}
    monkeypatch.setattr(system, "os", types.SimpleNamespace(cpu_count=lambda: cores, sysconf=pages.__getitem__))
    assert api.get("/api/limits").json() == limits


def test_without_sysconf_memory_comes_from_sysctl_or_is_unknown(
    api: TestClient, sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(system, "os", types.SimpleNamespace(cpu_count=lambda: 8, sysconf=no_sysconf))
    script(sandbox.bin / "sysctl", f'[ "$*" = "-n hw.memsize" ] && echo {16 * GB}')
    assert api.get("/api/limits").json() == {"cores": 8, "memGB": 16, "maxAgents": 16}
    script(sandbox.bin / "sysctl", "exit 1")
    assert api.get("/api/limits").json() == {"cores": 8, "memGB": None, "maxAgents": 4}


def test_the_meters_come_from_claude_codes_own_usage_command(api: TestClient, sandbox: Sandbox) -> None:
    usage = api.get("/api/usage").json()
    assert usage == {"meters": METERS, "checked": usage["tried"], "tried": usage["tried"]}
    [call] = sandbox.claude_calls()
    assert call["stdin"] == "/usage"
    assert json.loads((paths.playbooks_dir() / "usage.json").read_text()) == usage  # the last reading is kept


def test_usage_is_read_at_most_once_a_minute(api: TestClient, sandbox: Sandbox) -> None:
    first = api.get("/api/usage").json()
    assert api.get("/api/usage").json() == first
    assert len(sandbox.claude_calls()) == 1
    (paths.playbooks_dir() / "usage.json").write_text(json.dumps({**first, "tried": first["tried"] - 56}))
    api.get("/api/usage")
    assert len(sandbox.claude_calls()) == 2


def test_a_failed_read_keeps_the_last_reading_and_its_time(
    api: TestClient, sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = api.get("/api/usage").json()
    (paths.playbooks_dir() / "usage.json").write_text(json.dumps({**first, "tried": first["tried"] - 56}))
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "fail")  # logged out, offline
    after = api.get("/api/usage").json()
    assert (after["meters"], after["checked"]) == (first["meters"], first["checked"])
    assert after["tried"] >= first["tried"]


def test_with_no_claude_there_are_no_meters(api: TestClient, sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_FACT_CLAUDE", str(sandbox.bin / "not-installed"))
    assert list(api.get("/api/usage").json()) == ["tried"]


def test_while_a_read_is_going_another_page_gets_the_last_reading(api: TestClient, sandbox: Sandbox) -> None:
    with system.USAGE:  # a read in progress
        assert api.get("/api/usage").json() == {}
    assert sandbox.claude_calls() == []


def test_the_meters_are_read_as_claude_code_prints_them() -> None:
    # the old server check, on the real /usage output it was written from
    text = (
        "You are currently using your subscription to power your Claude Code usage\n\n"
        "Current session: 17% used · 2h 7m of 5h · resets Dec 31 at 4:30am (UTC)\n"
        "Current week (all models): 22% used · day 3 of 7 · resets Jan 4, 2027 at 10pm (UTC)\n"
        "Current week (Fable): 0% used · resets Jan 4, 2027 at 10pm (UTC)\n\n"
        "Last 24h · 2561 requests · 17 sessions\n  99%  Save max effort for hard tasks\n"
    )
    assert system.parse_usage(text) == [
        *METERS,
        {"label": "Current week (Fable)", "used": 0, "resets": "resets Jan 4, 2027 at 10pm"},
    ]
