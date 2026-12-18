"""Desktop reminders that do not need the bar to be running (talos-bar#64)."""

from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from talos_bar.deadlines import notify
from talos_bar.deadlines.store import Store

PT = ZoneInfo("America/Los_Angeles")
NOW = datetime(2026, 12, 17, 8, 0, tzinfo=PT)

Sent = list[tuple[str, str, str]]


@pytest.fixture
def store(tmp_path: Path) -> Store:
    root = tmp_path / "obligations"
    root.mkdir()
    return Store(root, tz=PT)


def run(store: Store, state: Path, now: datetime) -> Sent:
    out: Sent = []
    notify.run(store, state, now, lambda title, body, urgency: out.append((title, body, urgency)))
    return out


def test_first_run_sends_only_the_tightest_threshold(store: Store, tmp_path: Path) -> None:
    store.add("Pay", due=NOW + timedelta(minutes=50), start=NOW + timedelta(minutes=40), now=NOW)
    sent = run(store, tmp_path / "state.json", NOW)
    assert len(sent) == 1
    assert "Pay" in sent[0][0]
    assert sent[0][2] == "normal"


def test_it_is_idempotent(store: Store, tmp_path: Path) -> None:
    store.add("Pay", due=NOW + timedelta(days=5), now=NOW)
    state = tmp_path / "state.json"
    assert len(run(store, state, NOW)) == 1  # T-7d
    assert run(store, state, NOW + timedelta(minutes=5)) == []


def test_ladder_progresses(store: Store, tmp_path: Path) -> None:
    store.add("Pay", due=NOW + timedelta(days=2), now=NOW - timedelta(days=9))
    state = tmp_path / "state.json"
    at = NOW - timedelta(days=4)  # inside 7 days
    assert len(run(store, state, at)) == 1
    at = NOW + timedelta(days=1, minutes=1)  # inside 1 day (and 72 h, morning)
    assert len(run(store, state, at)) == 1
    at = NOW + timedelta(days=2) - timedelta(minutes=59)
    assert len(run(store, state, at)) == 1  # T-60m
    at = NOW + timedelta(days=2) - timedelta(minutes=14)
    sent = run(store, state, at)
    assert len(sent) == 1  # T-15m


def test_daily_morning_reminder_inside_72_hours(store: Store, tmp_path: Path) -> None:
    store.add("Pay", due=NOW + timedelta(hours=60), now=NOW - timedelta(days=9))
    state = tmp_path / "state.json"
    assert len(run(store, state, NOW - timedelta(hours=2))) == 1  # 06:00: the T-7d notice
    assert run(store, state, NOW - timedelta(hours=1)) == []  # 07:00: before morning
    assert len(run(store, state, NOW + timedelta(hours=1, minutes=5))) == 1  # 09:05 morning
    assert run(store, state, NOW + timedelta(hours=3)) == []
    assert len(run(store, state, NOW + timedelta(days=1, hours=1, minutes=5))) == 1  # next morning


def test_due_and_overdue_are_critical_and_overdue_repeats_every_30_minutes(
    store: Store, tmp_path: Path
) -> None:
    store.add("Pay", due=NOW + timedelta(hours=1), start=NOW, now=NOW - timedelta(days=1))
    state = tmp_path / "state.json"
    sent = run(store, state, NOW + timedelta(minutes=1))
    assert [s[2] for s in sent] == ["critical"]  # due
    assert run(store, state, NOW + timedelta(minutes=3)) == []
    late = NOW + timedelta(hours=1, minutes=1)
    assert [s[2] for s in run(store, state, late)] == ["critical"]
    assert run(store, state, late + timedelta(minutes=10)) == []
    assert len(run(store, state, late + timedelta(minutes=31))) == 1


def test_snooze_quiets_the_nag_until_it_expires(store: Store, tmp_path: Path) -> None:
    ob = store.add("Pay", due=NOW - timedelta(hours=2), now=NOW - timedelta(days=1))
    store.snooze(ob.uid, "1h", now=NOW)
    state = tmp_path / "state.json"
    assert run(store, state, NOW + timedelta(minutes=5)) == []
    assert len(run(store, state, NOW + timedelta(hours=1, minutes=1))) == 1


def test_completed_items_never_notify(store: Store, tmp_path: Path) -> None:
    ob = store.add("Pay", due=NOW - timedelta(hours=2), now=NOW - timedelta(days=1))
    store.done(ob.uid, "", now=NOW)
    assert run(store, tmp_path / "state.json", NOW) == []


def test_rescheduling_rearms_the_ladder(store: Store, tmp_path: Path) -> None:
    ob = store.add("Pay", due=NOW + timedelta(minutes=30), now=NOW)
    state = tmp_path / "state.json"
    assert len(run(store, state, NOW)) == 1
    store.reschedule(ob.uid, NOW + timedelta(minutes=50), "later", now=NOW)
    assert len(run(store, state, NOW + timedelta(minutes=1))) == 1
