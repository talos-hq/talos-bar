"""The Due chip: stage -> alert, and when the popup opens by itself (talos-bar#67)."""

import json
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import cast
from zoneinfo import ZoneInfo

import pytest

from talos_bar import glue
from talos_bar.deadlines import nag
from talos_bar.deadlines.store import Store

PT = ZoneInfo("America/Los_Angeles")
NOW = datetime.now(PT).replace(microsecond=0)
GLUE = Path(glue.__file__).parent / "builtin" / "deadlines.py"


def item(uid: str, stage: str, snoozed_until: float = 0) -> nag.NagItem:
    return {"uid": uid, "stage": stage, "snoozed_until": snoozed_until}


def test_nothing_pressing_opens_nothing() -> None:
    assert nag.open_token([item("a", "soon"), item("b", "urgent")], 1000.0, None, live=False) == ""


def test_due_opens_once_per_item() -> None:
    t1 = nag.open_token([item("a", "due")], 1000.0, None, live=False)
    assert t1
    assert nag.open_token([item("a", "due")], 1030.0, 1000.0, live=False) == t1
    assert nag.open_token([item("a", "due"), item("b", "due")], 1060.0, 1030.0, live=False) != t1


def test_overdue_nags_every_30_minutes() -> None:
    at = 1800.0 * 100
    t1 = nag.open_token([item("a", "overdue")], at + 10, None, live=False)
    assert nag.open_token([item("a", "overdue")], at + 1700, at + 1670, live=False) == t1
    assert nag.open_token([item("a", "overdue")], at + 1810, at + 1780, live=False) != t1


def test_snoozed_items_do_not_nag() -> None:
    assert nag.open_token([item("a", "overdue", snoozed_until=5000.0)], 4000.0, None, live=False) == ""
    assert nag.open_token([item("a", "overdue", snoozed_until=5000.0)], 5001.0, None, live=False) != ""


def test_a_live_meeting_pauses_the_nag() -> None:
    assert nag.open_token([item("a", "overdue")], 4000.0, None, live=True) == ""


def test_resume_after_a_gap_reopens() -> None:
    t1 = nag.open_token([item("a", "overdue")], 100.0, 70.0, live=False)
    t2 = nag.open_token([item("a", "overdue")], 900.0, 100.0, live=False)  # 13 min without a tick
    assert t1 != t2


def init_repo(root: Path) -> None:
    root.mkdir()
    for args in (["init", "-q"], ["config", "user.email", "t@x"], ["config", "user.name", "t"]):
        subprocess.run(["git", "-C", str(root), *args], check=True)


def load(monkeypatch: pytest.MonkeyPatch, root: Path) -> dict[str, glue.Item]:
    monkeypatch.setenv("DEADLINES_REPO", str(root))
    return {i.id: i for i in glue.load_file(GLUE)}


def test_glue_is_off_without_a_store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert load(monkeypatch, tmp_path / "missing") == {}


def test_chip_sits_right_of_tasks_and_goes_red_when_overdue(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = tmp_path / "obligations"
    init_repo(root)
    store = Store(root, tz=PT)
    store.add("Pay CA", due=NOW - timedelta(hours=2), now=NOW - timedelta(days=1))
    items = load(monkeypatch, root)
    due = items["deadlines"]
    assert due.label == "Due"
    assert due.order == 30
    assert due.refresh is not None
    out = cast("glue.Rich", due.refresh(glue.Context()))
    assert out.get("alert") == "overdue"
    assert out.get("open_popup")
    assert "late" in out.get("text", "")
    assert "Pay CA" in out.get("tooltip", "")


def test_popup_and_actions(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    root = tmp_path / "obligations"
    init_repo(root)
    store = Store(root, tz=PT)
    ob = store.add("Pay CA", due=NOW + timedelta(hours=1), now=NOW)
    due = load(monkeypatch, root)["deadlines"]
    ctx = glue.Context()
    assert due.popup is not None
    content = due.popup(ctx)
    assert content["component"] == "Deadlines.qml"
    assert cast("list[dict[str, object]]", content["items"])[0]["uid"] == ob.uid
    with pytest.raises(Exception, match="reason"):
        due.actions["cancel"](ctx, json.dumps({"uid": ob.uid, "reason": ""}))
    due.actions["reschedule"](
        ctx,
        json.dumps(
            {"uid": ob.uid, "to": (NOW + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"), "reason": "x"}
        ),
    )
    assert Store(root, tz=PT).get(ob.uid).reschedules == 1
    due.actions["done"](ctx, json.dumps({"uid": ob.uid, "note": "paid"}))
    assert Store(root, tz=PT).get(ob.uid).status == "COMPLETED"
