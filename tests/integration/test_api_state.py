"""GET and POST /api/state: the page's saved state, read when the page loads and written on every change."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ai_fact import paths
from tests.conftest import Sandbox
from tests.integration.api_client import page_client


@pytest.fixture
def api() -> Iterator[TestClient]:
    with page_client() as client:
        yield client


def test_with_nothing_saved_the_page_gets_the_starter_examples(api: TestClient) -> None:
    assert api.get("/api/state").json() == json.loads(paths.seed_file().read_text())


def test_what_the_page_saves_it_gets_back(api: TestClient) -> None:
    doc = {"playbooks": [{"id": "p1", "name": "Triage ✓", "every": 1.5, "on": False, "owner": None}], "trackerBase": ""}
    assert api.post("/api/state", json=doc).json() == {"ok": True}
    assert paths.config_file().read_text() == json.dumps(doc, indent=2)  # the file the old server wrote
    assert api.get("/api/state").json() == doc


@pytest.mark.parametrize("doc", [[1, "two"], "text", 3, None, {}])
def test_any_json_is_stored_as_sent(api: TestClient, doc: Any) -> None:
    assert api.post("/api/state", content=json.dumps(doc)).json() == {"ok": True}
    assert json.loads(paths.config_file().read_text()) == doc
    assert api.get("/api/state").json() == doc


def test_a_saved_state_that_is_not_json_falls_back_to_the_starter_examples(api: TestClient, sandbox: Sandbox) -> None:
    sandbox.data.mkdir()
    paths.config_file().write_text("{half a file")
    assert api.get("/api/state").json() == json.loads(paths.seed_file().read_text())


def test_with_no_starter_examples_either_the_page_gets_empty_lists(
    api: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(paths, "seed_file", lambda: tmp_path / "missing.json")
    empty = {"playbooks": [], "agents": [], "workflows": [], "tasks": [], "scripts": "ai-fact connector"}
    assert api.get("/api/state").json() == empty
