"""The README and the architecture doc hold each section once. A merge that keeps a section's old copy beside its new
one leaves two headings of one name, the old text says what the code no longer does, and a link to that name lands
on only one of them."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FENCE = re.compile(r"^```.*?^```", re.M | re.S)  # a # line in a code block is not a heading


def anchor(heading: str) -> str:
    """The anchor GitHub gives a heading: lowercased, punctuation dropped, each space a hyphen."""
    return re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")


@pytest.mark.parametrize("doc", ["README.md", "docs/ARCHITECTURE.md"])
def test_no_two_headings_of_a_doc_share_an_anchor(doc: str) -> None:
    text = FENCE.sub("", (ROOT / doc).read_text())
    anchors = [anchor(h) for h in re.findall(r"^#+ (.*?)\s*$", text, re.M)]
    assert sorted({a for a in anchors if anchors.count(a) > 1}) == []
