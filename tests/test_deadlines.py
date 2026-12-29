"""Sticky obligations: the VTODO store and its rules (talos-bar#66)."""

import json
import subprocess
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import cast
from zoneinfo import ZoneInfo

import pytest
from icalendar import Calendar

from talos_bar.deadlines import cli, ics, model
from talos_bar.deadlines.store import Store

PT = ZoneInfo("America/Los_Angeles")
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=PT)


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    ).stdout


@pytest.fixture
def store(tmp_path: Path) -> Store:
    root = tmp_path / "obligations"
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    git(root, "config", "commit.gpgsign", "false")
    return Store(root, tz=PT)


def commits(s: Store) -> int:
    out = subprocess.run(
        ["git", "-C", str(s.root), "rev-list", "--count", "HEAD"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return int(out.stdout.strip() or 0) if out.returncode == 0 else 0


@pytest.mark.parametrize(
    ("ahead", "expected_stage"),
    [
        (timedelta(days=9), model.Stage.LATER),
        (timedelta(days=6), model.Stage.WEEK),
        (timedelta(hours=71), model.Stage.SOON),
        (timedelta(minutes=110), model.Stage.URGENT),
    ],
)
def test_stage_before_start(store: Store, ahead: timedelta, expected_stage: model.Stage) -> None:
    ob = store.add("File it", due=NOW + ahead, now=NOW)
    assert model.stage(ob, NOW) is expected_stage


def test_stage_inside_window_is_due_and_after_due_is_overdue(store: Store) -> None:
    ob = store.add(
        "Collect attestation", due=NOW + timedelta(hours=1), start=NOW - timedelta(minutes=5), now=NOW
    )
    assert model.stage(ob, NOW) is model.Stage.DUE
    assert model.stage(ob, NOW + timedelta(hours=2)) is model.Stage.OVERDUE


def test_without_a_start_the_last_quarter_hour_is_due(store: Store) -> None:
    ob = store.add("Pay", due=NOW + timedelta(minutes=10), now=NOW)
    assert model.stage(ob, NOW) is model.Stage.DUE


def test_add_writes_a_vtodo_that_icalendar_reads_and_commits_once(store: Store) -> None:
    ob = store.add(
        "Collect § 2777 attestation", due=NOW + timedelta(days=1), criteria="Signed PDF; SHA-256", now=NOW
    )
    path = store.path_of(ob.uid)
    assert path.parent == store.root / "todos"
    # The real icalendar parser, not ours, so other clients can read the store.
    cal = cast("object", Calendar.from_ical(path.read_bytes()))
    walk = cast("Callable[[str], list[Mapping[str, object]]]", getattr(cal, "walk"))  # noqa: B009
    todos = walk("VTODO")
    assert len(todos) == 1
    assert str(todos[0].get("SUMMARY")) == "Collect § 2777 attestation"
    assert str(todos[0].get("STATUS")) == "NEEDS-ACTION"
    assert str(todos[0].get("DESCRIPTION")) == "Signed PDF; SHA-256"
    assert commits(store) == 1


def test_done_completes_and_leaves_the_open_set(store: Store) -> None:
    ob = store.add("A", due=NOW + timedelta(hours=1), now=NOW)
    store.done(ob.uid, "uploaded", now=NOW)
    again = store.get(ob.uid)
    assert again.status == "COMPLETED"
    assert again.completed is not None
    assert [o.uid for o in store.open()] == []
    assert commits(store) == 2


def test_reschedule_needs_a_date_and_a_reason(store: Store) -> None:
    ob = store.add("A", due=NOW + timedelta(hours=1), now=NOW)
    with pytest.raises(model.RuleError):
        store.reschedule(ob.uid, NOW + timedelta(days=1), "  ", now=NOW)
    with pytest.raises(model.RuleError):
        store.reschedule(ob.uid, NOW - timedelta(hours=1), "busy", now=NOW)
    store.reschedule(ob.uid, NOW + timedelta(days=1), "out tonight", now=NOW)
    again = store.get(ob.uid)
    assert again.due == (NOW + timedelta(days=1)).astimezone(timezone.utc)
    assert again.reschedules == 1
    assert any("out tonight" in line for line in again.log)


def test_reschedule_moves_the_window_with_the_due(store: Store) -> None:
    ob = store.add("A", due=NOW + timedelta(hours=2), start=NOW + timedelta(hours=1), now=NOW)
    store.reschedule(ob.uid, NOW + timedelta(days=1, hours=2), "later", now=NOW)
    again = store.get(ob.uid)
    assert again.start == (NOW + timedelta(days=1, hours=1)).astimezone(timezone.utc)


def test_reschedule_warns_when_it_eats_a_successors_buffer(store: Store) -> None:
    first = store.add("A", due=NOW + timedelta(hours=2), now=NOW)
    store.add("B", due=NOW + timedelta(days=3), related_to=first.uid, now=NOW)
    warnings = store.reschedule(first.uid, NOW + timedelta(days=2), "slipped", now=NOW)
    assert warnings and "B" in warnings[0]


def test_cancel_needs_a_reason(store: Store) -> None:
    ob = store.add("A", due=NOW + timedelta(hours=1), now=NOW)
    with pytest.raises(model.RuleError):
        store.cancel(ob.uid, "", now=NOW)
    store.cancel(ob.uid, "no longer required", now=NOW)
    assert store.get(ob.uid).status == "CANCELLED"


def test_snooze_is_capped_at_three(store: Store) -> None:
    ob = store.add("A", due=NOW - timedelta(hours=1), now=NOW)
    for _ in range(3):
        store.snooze(ob.uid, "1h", now=NOW)
    with pytest.raises(model.RuleError, match="reschedule or cancel"):
        store.snooze(ob.uid, "1h", now=NOW)
    again = store.get(ob.uid)
    assert again.snoozes == 3
    assert again.snoozed_until == (NOW + timedelta(hours=1)).astimezone(timezone.utc)
    # A snooze quiets the nag; it does not hide that the item is late.
    assert model.stage(again, NOW) is model.Stage.OVERDUE


def test_snooze_choices(store: Store) -> None:
    ob = store.add("A", due=NOW - timedelta(hours=1), now=NOW)
    store.snooze(ob.uid, "tonight", now=NOW)
    assert store.get(ob.uid).snoozed_until == datetime(2026, 12, 17, 18, 15, tzinfo=PT).astimezone(
        timezone.utc
    )
    store.snooze(ob.uid, "tomorrow", now=NOW)
    assert store.get(ob.uid).snoozed_until == datetime(2026, 12, 18, 18, 15, tzinfo=PT).astimezone(
        timezone.utc
    )
    with pytest.raises(model.RuleError):
        store.snooze(ob.uid, "tonight", now=datetime(2026, 12, 17, 20, 0, tzinfo=PT))


def test_round_trip_keeps_unknown_properties_and_alarms(store: Store) -> None:
    ob = store.add("A", due=NOW + timedelta(days=2), now=NOW)
    path = store.path_of(ob.uid)
    text = path.read_text().replace(
        "END:VTODO", "X-OTHER-APP;FOO=bar:keep me\r\nCATEGORIES:tax,ca\r\nEND:VTODO"
    )
    path.write_text(text)
    store.done(ob.uid, "", now=NOW)
    out = path.read_text()
    assert "X-OTHER-APP;FOO=bar:keep me" in out
    assert "CATEGORIES:tax,ca" in out
    assert out.count("BEGIN:VALARM") >= 1


def test_foreign_due_forms_are_read(tmp_path: Path) -> None:
    todo = ics.parse(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VTODO\r\nUID:x\r\nSUMMARY:Fold\r\n"
        " ed title\r\nDUE;TZID=America/Los_Angeles:20261218T191500\r\nEND:VTODO\r\nEND:VCALENDAR\r\n"
    )
    ob = model.Obligation(todo, tz=PT)
    assert ob.title == "Folded title"
    assert ob.due == datetime(2026, 12, 18, 19, 15, tzinfo=PT).astimezone(timezone.utc)
    date_only = ics.parse("BEGIN:VTODO\r\nUID:y\r\nDUE;VALUE=DATE:20261218\r\nEND:VTODO\r\n")
    assert model.Obligation(date_only, tz=PT).due == datetime(2026, 12, 18, 23, 59, tzinfo=PT).astimezone(
        timezone.utc
    )


def test_text_escaping_round_trips() -> None:
    todo = ics.new_todo("u1")
    todo.set("SUMMARY", "a, b; c\\d\nline two")
    again = ics.parse(ics.dump(todo))
    assert again.get("SUMMARY") == "a, b; c\\d\nline two"


def test_listing_sorts_and_counts(store: Store) -> None:
    store.add("later", due=NOW + timedelta(days=10), now=NOW)
    late = store.add("late", due=NOW - timedelta(hours=3), now=NOW)
    store.add("soon", due=NOW + timedelta(hours=30), now=NOW)
    data = model.listing(store.load(), NOW, tz=PT)
    assert [i["title"] for i in data["items"]] == ["late", "soon", "later"]
    assert data["counts"]["overdue"] == 1
    assert data["items"][0]["uid"] == late.uid
    assert data["worst"] == "overdue"


def test_stats_streak_and_score(store: Store) -> None:
    a = store.add("a", due=NOW + timedelta(hours=1), now=NOW - timedelta(days=2))
    b = store.add("b", due=NOW - timedelta(hours=5), now=NOW - timedelta(days=2))
    c = store.add("c", due=NOW + timedelta(hours=2), now=NOW - timedelta(days=2))
    store.done(b.uid, "", now=NOW - timedelta(hours=1))  # late
    store.done(a.uid, "", now=NOW)  # on time
    store.done(c.uid, "", now=NOW + timedelta(minutes=5))  # on time
    stats = model.stats(store.load(), NOW + timedelta(minutes=10))
    assert stats["streak"] == 2
    assert stats["week_on_time"] == 2
    assert stats["week_late"] == 1
    assert stats["score"] == 2 * 10 + 3


def test_cli_list_add_done(
    store: Store, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEADLINES_REPO", str(store.root))
    assert cli.main(["add", "--title", "Pay CA", "--due", "2026-12-18T19:30", "--criteria", "receipt"]) == 0
    capsys.readouterr()
    assert cli.main(["list"]) == 0
    data = cast("dict[str, list[dict[str, object]]]", json.loads(capsys.readouterr().out))
    uid = str(data["items"][0]["uid"])
    assert data["items"][0]["title"] == "Pay CA"
    assert cli.main(["cancel", uid]) == 2  # no reason: refused
    assert cli.main(["done", uid, "--note", "paid"]) == 0
    capsys.readouterr()
    assert cli.main(["list"]) == 0
    assert json.loads(capsys.readouterr().out)["items"] == []
