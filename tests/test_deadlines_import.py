"""Seed obligations from a compliance timeline's Markdown table (talos-bar#68)."""

from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from talos_bar.deadlines import importer
from talos_bar.deadlines.store import Store

PT = ZoneInfo("America/Los_Angeles")
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=PT)

TIMELINE = """# 06 — Timeline

## 1. Master Schedule

| Date (PT) | Time Window (PT) | Lag Buffer | Phase / Track | Talos HQ Milestone & Done Criteria |
| :--- | :--- | :---: | :--- | :--- |
| **Fri Dec 18, 2026** | 7:15 ~ 8:30 PM | Day 0 | Phase 0 · Compliance | Collect Aaron's (`gh:aaron`) signed **11-Prong `CA § 2777` Attestation** (`02_CHECKLIST.md`), verify his PayPal URL; archive SHA-256 PDF. |
| **Sun Dec 20, 2026** | 6:15 ~ 8:00 PM | +3 days | Phase 0 · Engineering (`#465`) | Ship `#465` Phase 0: `instructors` ledger. Verify regression suite GREEN. |
| **Mon Jan 11, 2027** | 11:30 AM ~ 1:00 PM | Post-EIN | Entity / Copy Cutover | Update receipts to the new **Inc.** header. |

## 2. Recurring

| Cadence | Trigger | Owner | Action |
| :--- | :--- | :--- | :--- |
| **Daily** | 6:30 PM PT | worker | Scan things. |
""".replace("~", "\u2013")  # noqa: E501 -- the source's own en dashes and long rows


@pytest.fixture
def store(tmp_path: Path) -> Store:
    root = tmp_path / "obligations"
    root.mkdir()
    return Store(root, tz=PT)


def test_parse_rows() -> None:
    rows = importer.parse(TIMELINE, source="06_TALOS_TAX_TIMELINE.md", tz=PT)
    assert len(rows) == 3
    first = rows[0]
    assert first.start == datetime(2026, 12, 18, 19, 15, tzinfo=PT)
    assert first.due == datetime(2026, 12, 18, 20, 30, tzinfo=PT)
    assert first.title.startswith("Collect Aaron's signed 11-Prong CA § 2777 Attestation")
    assert "`" not in first.title and "**" not in first.title
    assert "archive SHA-256 PDF" in first.criteria
    assert "Phase 0 · Compliance" in first.criteria
    assert rows[2].start == datetime(2027, 1, 11, 11, 30, tzinfo=PT)
    assert rows[2].due == datetime(2027, 1, 11, 13, 0, tzinfo=PT)
    assert len({r.uid for r in rows}) == 3


def test_import_links_rows_and_is_idempotent(store: Store) -> None:
    rows = importer.parse(TIMELINE, source="06.md", tz=PT)
    assert importer.apply(store, rows, now=NOW) == {"added": 3, "updated": 0, "unchanged": 0}
    obs = {o.uid: o for o in store.load()}
    assert obs[rows[1].uid].related_to == rows[0].uid
    assert obs[rows[2].uid].related_to == rows[1].uid
    assert importer.apply(store, rows, now=NOW) == {"added": 0, "updated": 0, "unchanged": 3}


def test_a_moved_row_updates_in_place(store: Store) -> None:
    rows = importer.parse(TIMELINE, source="06.md", tz=PT)
    importer.apply(store, rows, now=NOW)
    moved = importer.parse(
        TIMELINE.replace("**Sun Dec 20, 2026**", "**Mon Dec 21, 2026**"), source="06.md", tz=PT
    )
    assert [r.uid for r in moved] == [r.uid for r in rows]
    assert importer.apply(store, moved, now=NOW) == {"added": 0, "updated": 1, "unchanged": 2}
    assert store.get(rows[1].uid).due == datetime(2026, 12, 21, 20, 0, tzinfo=PT).astimezone(timezone.utc)


def test_a_finished_item_is_never_resurrected(store: Store) -> None:
    rows = importer.parse(TIMELINE, source="06.md", tz=PT)
    importer.apply(store, rows, now=NOW)
    store.done(rows[0].uid, "signed", now=NOW)
    moved = importer.parse(TIMELINE.replace("7:15 \u2013 8:30", "7:45 \u2013 8:30"), source="06.md", tz=PT)
    importer.apply(store, moved, now=NOW)
    assert store.get(rows[0].uid).status == "COMPLETED"
