"""Every fixed time a test writes is UTC (Z, +00:00 or datetime.UTC), so no test's data names a place."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEST_FILES = ("tests/**/*.py", "web/test/**/*.ts", "web/e2e/**/*.ts")
OFFSET = re.compile(r":\d\d[+-](?!00:00)\d\d:\d\d")  # an ISO time's offset other than +00:00
FIXED_ZONE = re.compile(r"timezone\(\s*(?:datetime\.)?timedelta\(")  # a zone built from an offset


def test_every_fixed_time_a_test_writes_is_utc() -> None:
    pinned = [
        f"{f.relative_to(ROOT)}:{n}: {line.strip()}"
        for f in sorted(p for pattern in TEST_FILES for p in ROOT.glob(pattern))
        for n, line in enumerate(f.read_text().splitlines(), 1)
        if OFFSET.search(line) or FIXED_ZONE.search(line)
    ]
    assert pinned == []
