"""services/names.py: page_slug gives each name in tests/slug_cases.json the slug listed there, as the page's slug()
does: web/test/helpers.test.ts checks that one against the same file."""

import json
from pathlib import Path

from ai_fact.services.names import page_slug

CASES = Path(__file__).resolve().parents[1] / "slug_cases.json"  # name -> its slug


def test_page_slug_gives_each_name_the_slug_the_page_gives_it() -> None:
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    assert {name: page_slug(name) for name in cases} == cases
