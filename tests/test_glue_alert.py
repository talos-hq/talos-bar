"""Glue may raise its own urgency and open its own popup (talos-bar#65)."""

import os
from collections.abc import Iterator
from pathlib import Path
from typing import cast

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtGui import QGuiApplication

from talos_bar import glue
from talos_bar.app import Bar, ItemContent


@pytest.fixture
def bar(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Bar]:
    _ = cast("QGuiApplication", QGuiApplication.instance() or QGuiApplication([]))
    (tmp_path / "due.py").write_text("""
from talos_bar.glue import item, popup
@item("due", label="Due")
def due(ctx): pass
@popup("due")
def due_popup(ctx): return {"title": "Due", "rows": []}
""")
    monkeypatch.setattr(glue, "glue_dirs", lambda: [tmp_path])
    b = Bar()
    b._pool.waitForDone()  # pyright: ignore[reportPrivateUsage]
    yield b
    b._pool.waitForDone()  # pyright: ignore[reportPrivateUsage]


def view(b: Bar, item_id: str) -> ItemContent:
    return b._view[item_id]  # pyright: ignore[reportPrivateUsage]


def refresh(b: Bar, out: glue.Rich) -> None:
    b._on_result("due", "item", dict(out), False)  # pyright: ignore[reportPrivateUsage]


def test_alert_level_reaches_the_view(bar: Bar) -> None:
    assert view(bar, "due")["alert"] == ""
    refresh(bar, {"text": "1", "alert": "overdue"})
    assert view(bar, "due")["alert"] == "overdue"
    refresh(bar, {"text": "1"})
    assert view(bar, "due")["alert"] == ""


def test_a_new_open_token_opens_the_popup_exactly_once(bar: Bar) -> None:
    refresh(bar, {"text": "1", "open_popup": "due:a"})
    assert bar.openId == "due"
    assert not bar.popupFocus  # never steals the keyboard by itself
    bar.close()
    refresh(bar, {"text": "1", "open_popup": "due:a"})
    assert bar.openId == ""  # same token: the user already saw it
    refresh(bar, {"text": "1", "open_popup": "nag:2"})
    assert bar.openId == "due"


def test_a_token_that_returns_after_a_gap_opens_again(bar: Bar) -> None:
    refresh(bar, {"text": "1", "open_popup": "nag:5"})
    bar.close()
    refresh(bar, {"text": "1", "open_popup": ""})  # e.g. paused for a meeting
    assert bar.openId == ""
    refresh(bar, {"text": "1", "open_popup": "nag:5"})
    assert bar.openId == "due"


def test_focus_popup_pins_an_auto_opened_popup(bar: Bar) -> None:
    refresh(bar, {"text": "1", "open_popup": "due:a"})
    assert not bar.popupFocus
    bar.focusPopup()
    assert bar.popupFocus
    bar.close()
    bar.focusPopup()  # nothing open: no-op
    assert not bar.popupFocus


def test_deadlines_popup_qml_loads_with_content(bar: Bar, tmp_path: Path) -> None:
    from PySide6.QtCore import QUrl
    from PySide6.QtQml import QQmlComponent, QQmlEngine

    qml = Path(glue.__file__).parent / "builtin" / "Deadlines.qml"
    row: dict[str, object] = {
        "uid": "u1", "title": "Pay CA", "criteria": "Phase 0\n\nreceipt", "stage": "overdue",
        "due": 1.0, "start": 1.0, "due_label": "Fri Dec 18, 7:15 PM", "countdown": "late 2h",
        "snoozes": 1, "snooze_cap": 3, "reschedules": 2, "snoozed_until": 0.0,
        "successor": "Ship", "successor_start": 2.0, "log": [],
    }  # fmt: skip
    host = tmp_path / "Host.qml"
    host.write_text(
        "import QtQuick\nItem {\n  property alias loaded: loader.item\n"
        f"  Loader {{ id: loader; source: {QUrl.fromLocalFile(str(qml)).toString()!r};"
        " property var content: ({"
        f"items: [{_js(row)}], counts: {{overdue: 1}}, warnings: ['buffer'], "
        "stats: {streak: 2, score: 23, week_on_time: 2, week_late: 1}}) }\n}\n"
    )
    engine = QQmlEngine()
    engine.rootContext().setContextProperty("bar", bar)
    component = QQmlComponent(engine, QUrl.fromLocalFile(str(host)))
    obj = component.create()
    assert obj is not None, component.errorString()
    loaded = cast("object", obj.property("loaded"))
    assert loaded is not None, component.errorString()


def _js(value: dict[str, object]) -> str:
    import json

    return json.dumps(value)
