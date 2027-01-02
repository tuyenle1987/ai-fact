"""tests/linux/browser.py, the Linux install check's side in Firefox: the page's errors it counts are the ones
tests/linux/page_errors.js records, the one copy web/e2e/page.spec.ts checks in Chrome. It installs that capture at its
first look at the page, in step d, proves there that it records, and installs it again as step f starts."""

import importlib.util
import shutil
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from tests.integration.api_client import page_client

LINUX = Path(__file__).resolve().parents[1] / "linux"


def load(folder: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """folder's browser.py, imported with no check named on its command line: importing it runs none."""
    monkeypatch.setattr(sys, "argv", ["browser.py"])
    spec = importlib.util.spec_from_file_location("browser", folder / "browser.py")
    assert spec
    assert spec.loader
    browser = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(browser)
    return browser


class Firefox:
    """A Marionette session on the page as step d finds it, rendered: it keeps each script it is sent, with its
    arguments, and the page's capture recorded `recorded` of step d's two test entries."""

    def __init__(self, browser: ModuleType, recorded: list[bool]) -> None:
        self.browser, self.recorded = browser, recorded
        self.sent: list[tuple[str, list[Any]]] = []

    def call(self, command: str, params: dict[str, Any] | None = None) -> Any:
        b = self.browser
        if command != "WebDriver:ExecuteScript":
            page = {
                "GetCurrentURL": b.URL + "/",
                "GetTitle": "ai-fact",
                "FindElement": {"e": "1"},
                "GetElementText": b.LINE,
            }
            return page.get(command.removeprefix("WebDriver:"))
        assert params
        self.sent.append((params["script"], params["args"]))
        return {"got": self.recorded, "timed": True} if params["script"] == b.PROBE else {}

    def close(self) -> None:
        pass


def test_step_d_installs_the_capture_from_the_page_errors_js_beside_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    shutil.copy(LINUX / "browser.py", tmp_path)
    (tmp_path / "page_errors.js").write_text("return ['a capture of its own'];")
    browser = load(tmp_path, monkeypatch)
    firefox = Firefox(browser, [True, True])
    browser.capture(firefox)
    assert firefox.sent == [
        ("return ['a capture of its own'];", []),
        (browser.PROBE, [browser.PROBE_PATH, browser.PROBE_MARK]),
    ]
    assert capsys.readouterr().out.startswith("PASS d. the page's errors are caught from here on")
    assert (LINUX / "page_errors.js").read_text() == load(LINUX, monkeypatch).ERRORS


@pytest.mark.parametrize("recorded", [[False, True], [True, False], [False, False]])
def test_step_d_fails_when_the_capture_misses_its_test_request_or_its_console_error(
    recorded: list[bool], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    browser = load(LINUX, monkeypatch)
    browser.capture(Firefox(browser, recorded))
    assert capsys.readouterr().out.startswith("FAIL d. the page's errors are caught from here on")
    assert browser.bad


def test_the_server_answers_step_d_test_request_404(monkeypatch: pytest.MonkeyPatch) -> None:
    browser = load(LINUX, monkeypatch)
    with page_client() as api:
        r = api.get(browser.PROBE_PATH)
    assert (r.status_code, r.json()) == (404, {"error": "not found"})


def test_step_d_installs_it_at_its_first_look_at_the_page(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    browser = load(LINUX, monkeypatch)
    firefox = Firefox(browser, [True, True])
    monkeypatch.setattr(browser, "Marionette", lambda: firefox)
    browser.rendered()
    assert [script for script, _ in firefox.sent][:3] == [browser.ERRORS, browser.PROBE, browser.WEBGL]
    assert "PASS d. the page's errors are caught from here on" in capsys.readouterr().out


class Tab:
    """Step f's tab: the page holds step d's capture, or does not, and its capture holds `errors`."""

    def __init__(self, browser: ModuleType, capturing: bool, errors: list[str]) -> None:
        self.browser, self.capturing, self.errors = browser, capturing, errors
        self.scripts: list[str] = []

    def js(self, script: str, *args: Any) -> Any:
        self.scripts.append(script)
        return self.capturing if script == self.browser.CAPTURING else self.errors

    def lines(self, sel: str) -> list[str]:
        return ["Checking this computer…", self.browser.LINE, "✓ Installed Claude Code 2.1.0"]


@pytest.mark.parametrize(("capturing", "since"), [(True, "step d"), (False, "step f")])
@pytest.mark.parametrize("errors", [[], ["fetch GET /api/runs answered 500"]])
def test_step_f_installs_it_again_and_step_8_fails_on_what_it_holds_since_then(
    capturing: bool, since: str, errors: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    browser = load(LINUX, monkeypatch)
    b = browser
    done = f"=== step 1 [{b.AGENT}] ===\nworkflow {b.SLUG} on {b.KEY}: done\n=== end: done ==="
    answers = {
        f"/api/log?slug={b.SLUG}&key={b.KEY}": {"running": False, "log": done},
        f"/api/board?slug={b.SLUG}&key={b.KEY}": {"posts": [{"kind": "step", "who": b.AGENT, "text": b.REPLY}]},
        "/api/runs": [{"slug": b.SLUG, "key": b.KEY, "status": "done"}],
    }
    monkeypatch.setattr(browser, "api", answers.__getitem__)
    tab = Tab(browser, capturing, errors)
    browser.installed(tab)
    browser.records(tab)
    assert tab.scripts == [browser.CAPTURING, browser.ERRORS, browser.ERRORS]
    last = capsys.readouterr().out.splitlines()[-1]
    assert last == f"{'FAIL' if errors else 'PASS'} f. 8. the page logged no error from {since} on: {errors or 'none'}"
