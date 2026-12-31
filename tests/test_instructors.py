"""The other instructors' chip and drop-down (sections.instructors, schema 1.1)."""

from __future__ import annotations

import json
import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import cast

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QSG_RHI_BACKEND", "software")

import pytest
from PySide6.QtCore import QObject, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem, QQuickWindow
from PySide6.QtTest import QTest

from talos_bar import glue, instructor_lanes, remote_state
from talos_bar.app import QML_DIR
from talos_bar.protocol import RemoteState, parse_state_json
from talos_bar.protocol import instructor_lanes as parse_lanes

FIXTURES = Path(__file__).resolve().parent.parent / "protocol" / "fixtures"
BUILTIN = Path(glue.__file__).parent / "builtin"
# 9:30 AM Pacific, Wednesday: Aaron is done with 8 AM and next at 11 AM; Bea is next on Saturday.
NOW = datetime(2026, 12, 23, 17, 30, tzinfo=timezone.utc)


def load(name: str = "owner_with_instructors.json") -> RemoteState:
    return parse_state_json((FIXTURES / name).read_text(encoding="utf-8"))


def chip(state: RemoteState, now: datetime) -> str:
    return instructor_lanes.bar_text(instructor_lanes.views(state, now), now)


def test_chip_leads_with_who_is_on_a_call_then_who_is_next() -> None:
    state = load()
    assert chip(state, NOW) == "Aaron: 11:00 AM"
    assert chip(state, NOW + timedelta(hours=2)) == "Aaron: on call"
    assert chip(state, NOW + timedelta(hours=4)) == "Aaron: Tomorrow 11:00 AM"
    # Christmas Day: Aaron is done, Bea is next.
    assert chip(state, NOW + timedelta(days=2)) == "Bea: Tomorrow 10:00 AM"
    assert chip(state, NOW + timedelta(days=5)) == "Instructors: free"


def test_groups_put_sessions_under_their_instructor_in_the_owners_zone() -> None:
    aaron, bea = instructor_lanes.groups(instructor_lanes.views(load(), NOW), NOW)
    assert (aaron["name"], bea["name"]) == ("Aaron Armstrong", "Bea Lopez")
    assert aaron["headline"] == "Next at 11:00 AM · in 1h 30m"
    assert bea["headline"] == "Free today · next Sat 10:00 AM"
    # Ahead first, the finished session last.
    assert [row["time"] for row in aaron["rows"]] == [
        "11:00 AM - 12:00 PM",
        "Tomorrow · 11:00 AM - 12:00 PM",
        "8:00 AM - 9:00 AM",
    ]
    assert [row["tomorrow"] for row in aaron["rows"]] == [False, True, False]
    assert bea["rows"][0]["time"] == "Sat, Dec 26 · 10:00 AM - 11:00 AM"
    assert bea["rows"][0]["payment_label"] == "unpaid"

    evening = NOW + timedelta(hours=4)
    aaron = instructor_lanes.groups(instructor_lanes.views(load(), evening), evening)[0]
    assert aaron["headline"] == "Done for today · next Tomorrow 11:00 AM"

    during = NOW + timedelta(hours=2)
    live = instructor_lanes.groups(instructor_lanes.views(load(), during), during)[0]
    assert live["live"]
    assert live["headline"] == "On call until 12:00 PM"


def test_the_owners_own_agenda_is_unchanged() -> None:
    with_lanes = remote_state.project_agenda(load(), NOW)
    without = remote_state.project_agenda(load("owner_full.json"), NOW)
    assert with_lanes == without


def test_an_instructor_or_an_older_server_gets_no_chip() -> None:
    assert chip(load("owner_full.json"), NOW) == ""
    state = load()
    # Even if a server sent the section to an instructor by mistake.
    instructor = replace(state, actor=replace(state.actor, role="instructor"))
    assert parse_lanes(instructor) == ()
    assert chip(instructor, NOW) == ""


def test_a_malformed_lane_or_session_is_skipped() -> None:
    good = cast("list[object]", load().sections["instructors"])
    sections = {
        "instructors": ["x", {"display_name": " "}, {"display_name": "Cy", "events": [{"id": 1}]}, *good]
    }
    lanes = parse_lanes(replace(load(), sections=sections))
    assert [lane.display_name for lane in lanes] == ["Cy", "Bea Lopez", "Aaron Armstrong"]
    assert lanes[0].events == ()


def _no_client(_name: str, _listener: object) -> None:
    """Stands in for the network client."""


def test_glue_item_is_right_of_everything(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TALOS_BAR_REMOTE_KEY", "k" * 40)
    monkeypatch.setattr(remote_state, "ensure_started", _no_client)
    monkeypatch.setattr(remote_state, "current_state", load)
    orders = {i.id: i.order for path in BUILTIN.glob("*.py") for i in glue.load_file(path)}
    assert orders.pop("instructors") > max(orders.values())

    (found,) = glue.load_file(BUILTIN / "instructors.py")
    assert found.hover and found.popup is not None and found.refresh is not None
    out = found.refresh(glue.Context())
    assert isinstance(out, dict)
    assert out.get("icon") == "system-users"
    monkeypatch.setattr(remote_state, "current_state", lambda: load("owner_full.json"))
    assert found.refresh(glue.Context()) == {"text": "", "hidden": True}
    content = found.popup(glue.Context())
    assert content["component"] == "Agenda.qml"
    assert content["item_id"] == "instructors"


_app: list[QGuiApplication] = []  # Qt needs the application kept alive


def labels(item: QQuickItem) -> list[str]:
    if not item.isVisible():
        return []
    label = cast("object", item.property("text"))
    own = [label] if isinstance(label, str) else []
    return own + [value for child in item.childItems() for value in labels(child)]


def show(qml: bytes, name: str) -> tuple[QQmlApplicationEngine, QQuickWindow]:
    if QGuiApplication.instance() is None:
        _app.append(QGuiApplication([]))
    engine = QQmlApplicationEngine()
    engine.loadData(qml, QUrl.fromLocalFile(str(QML_DIR / name)))
    assert engine.rootObjects()
    window = cast("QQuickWindow", engine.rootObjects()[0])
    assert QTest.qWaitForWindowExposed(window)
    return engine, window


def test_dropdown_lists_each_instructor_with_their_sessions() -> None:
    now = NOW + timedelta(hours=2)
    groups = instructor_lanes.groups(instructor_lanes.views(load(), now), now)
    content = {
        "item_id": "instructors",
        "heading": "Other instructors",
        "date": "Sessions through the next 2 weeks",
        "groups": groups,
    }
    engine, window = show(
        b"""import QtQuick
import "../glue/builtin"
Window {
    width: 1000; height: 700; visible: true
    QtObject {
        id: bar
        property string openId: "instructors"
        property bool popupFocus: false
        function click(id) {}
        function close() {}
        function action(a, b, c) {}
    }
    Item {
        width: 440; height: 600
        property real roomRight: 550
        property real roomLeft: 0
        property var content: (CONTENT)
        Agenda { objectName: "agenda"; width: 440; height: 600 }
    }
}""".replace(b"CONTENT", json.dumps(content).encode()),
        "InstructorsTest.qml",
    )
    visible = labels(window.contentItem())
    assert "Other instructors" in visible
    assert visible.index("Aaron Armstrong") < visible.index("Bea Lopez")
    assert "On call until 12:00 PM" in visible
    assert "NOW · 11:00 AM - 12:00 PM" in visible
    assert "AI Bootcamp with Bea — Gus Hall" in visible
    assert "unpaid" in visible and "$Paid" in visible
    # These belong to the owner's own popup.
    assert "New Zoom Meeting" not in visible
    assert "No meetings today" not in visible
    # Hovering or clicking a session shows its details, as in the agenda.
    agenda = window.findChild(QObject, "agenda")
    details = window.findChild(QObject, "agendaDetails")
    assert agenda is not None and details is not None
    agenda.setProperty("pinnedRow", groups[1]["rows"][0])
    QTest.qWait(300)
    assert "gus@example.com" in cast("str", details.property("text"))
    window.close()
    del engine


def test_a_hidden_item_takes_no_room_on_the_bar() -> None:
    engine, window = show(
        b"""import QtQuick
Window {
    width: 400; height: 50; visible: true
    function model(text) {
        return {id: "x", text, hidden: text === "", subtext: "", icon: "", dot: "", badge: "", badgeColor: "",
                alert: "", tooltip: "", error: false, plain: false, expandable: true, hover: true};
    }
    Row {
        Tab { objectName: "blankText"; model: blankModel }
        Tab { objectName: "shown"; model: shownModel }
    }
    property var blankModel: model("")
    property var shownModel: model("Aaron: on call")
}""",
        "TabBlankTest.qml",
    )
    blank = window.findChild(QQuickItem, "blankText")
    shown = window.findChild(QQuickItem, "shown")
    assert blank is not None and shown is not None
    assert not blank.isVisible()
    assert shown.isVisible()
    assert shown.x() == 0
    window.close()
    del engine
