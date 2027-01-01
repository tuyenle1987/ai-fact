"""The page: GET / and /index.html serve the built web/ app, one self-contained file in static/. Nothing else
there is served."""

from pathlib import Path

import pytest

from ai_fact import paths
from tests.integration.api_client import page_client

NOT_FOUND = (404, {"error": "not found"})


@pytest.fixture
def static(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """The package's static/ folder, moved to a tmp dir: not built until a test writes into it."""
    d = tmp_path / "static"
    monkeypatch.setattr(paths, "static_dir", lambda: d)
    return d


def built(static: Path) -> None:
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<!doctype html><html><title>ai-fact</title></html>")
    (static / "assets" / "app.js").write_text("console.log('hi')")


@pytest.mark.usefixtures("static")
def test_before_the_page_is_built_it_says_how_to_build_it() -> None:
    with page_client() as api:
        for path in ("/", "/index.html"):
            r = api.get(path)
            assert (r.status_code, r.headers["content-type"]) == (200, "text/html; charset=utf-8")
            assert "<html" in r.text
            assert "npm run build" in r.text
        r = api.get("/assets/app.js")
        assert (r.status_code, r.json()) == NOT_FOUND


def test_the_built_page_is_served_and_nothing_else_of_the_build(static: Path) -> None:
    built(static)
    with page_client() as api:
        page = api.get("/")
        assert (page.status_code, page.headers["content-type"]) == (200, "text/html; charset=utf-8")
        assert page.text == "<!doctype html><html><title>ai-fact</title></html>"
        assert api.get("/index.html").text == page.text
        for path in ("/assets/app.js", "/static/index.html", "/app.js"):
            r = api.get(path)
            assert (r.status_code, r.json()) == NOT_FOUND, path
        (static / "index.html").write_text("rebuilt")
        assert api.get("/").text == "rebuilt"  # read on every request: a rebuild shows on reload


def test_no_path_leads_out_of_the_built_page(static: Path, tmp_path: Path) -> None:
    built(static)
    (tmp_path / "secret.txt").write_text("private")
    with page_client() as api:
        for path in ("/assets/%2e%2e/%2e%2e/secret.txt", "/%2e%2e/secret.txt", "/assets/..%2f..%2fsecret.txt"):
            r = api.get(path)
            assert (r.status_code, r.json()) == NOT_FOUND, path


def test_a_built_file_cannot_take_an_api_routes_place(static: Path) -> None:
    built(static)
    (static / "api").mkdir()
    (static / "api" / "ping").write_text("not the api")
    with page_client() as api:
        assert api.get("/api/ping").json() == {"ok": True}
