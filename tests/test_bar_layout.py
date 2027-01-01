"""The real bar QML collapsing, warning and reporting its input area (talos-bar#93)."""

import json
import os
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import cast

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QSG_RHI_BACKEND", "software")

import pytest
from PySide6.QtCore import QPoint, QRect, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QJSValue, QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem, QQuickWindow
from PySide6.QtTest import QTest

from talos_bar import glue, platform
from talos_bar.app import QML_DIR, Bar, IconProvider
from talos_bar.bar_layout import BarLayout
from talos_bar.placement import Span
from talos_bar.platform.docks import Dock, parse_docks, spans

UI = tuple[Bar, BarLayout, QQuickWindow]
CHIPS = ("agenda", "tasks", "notes", "settings")


@pytest.fixture(params=[False, True], ids=["window", "layer"])
def ui(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[UI]:
    app = cast("QGuiApplication", QGuiApplication.instance() or QGuiApplication([]))
    source = "from talos_bar.glue import item, popup\n"
    source += '@item("clock", label="12:34 PM", order=0, plain=True)\ndef clock(ctx): return "12:34 PM"\n'
    for n, name in enumerate(CHIPS):
        source += f"""
@item("{name}", label="{name.title()} with a rather long label", order={n + 1})
def {name}(ctx): return "{name.title()} with a rather long label"
@popup("{name}")
def {name}_popup(ctx): return {{"title": "{name}", "rows": []}}
"""
    (tmp_path / "demo.py").write_text(source)
    monkeypatch.setattr(glue, "glue_dirs", lambda: [tmp_path])
    bar, layout = Bar(), BarLayout()
    bar._pool.waitForDone()  # pyright: ignore[reportPrivateUsage]
    app.processEvents()
    layout.set_row(4000, [])
    engine = QQmlApplicationEngine()
    engine.addImageProvider("icon", IconProvider())
    context = engine.rootContext()
    context.setContextProperty("bar", bar)
    context.setContextProperty("barLayout", layout)
    context.setContextProperty("layerShell", cast("bool", request.param))
    # The layer-shell geometry on any OS: the popups stay plain windows.
    qml = tmp_path / "qml"
    shutil.copytree(QML_DIR, qml)
    (qml / "WaylandPopup.qml").write_text("Popup {}\n")
    engine.load(QUrl.fromLocalFile(str(qml / "Bar.qml")))
    window = cast("QQuickWindow", engine.rootObjects()[0])
    window.show()
    QTest.qWait(100)
    yield bar, layout, window
    for timer in bar._timers.values():  # pyright: ignore[reportPrivateUsage]
        timer.stop()
    window.close()
    import shiboken6

    shiboken6.delete(engine)
    shiboken6.delete(bar)
    app.processEvents()


def walk(item: QQuickItem) -> Iterator[QQuickItem]:
    yield item
    for child in item.childItems():
        yield from walk(child)


def tabs(window: QQuickWindow) -> dict[str, QQuickItem]:
    """The chips on the bar, by id, hidden ones included."""
    found: dict[str, QQuickItem] = {}
    for t in walk(window.contentItem()):
        if t.property("widths") is None:
            continue
        model = cast("object", t.property("model"))
        if isinstance(model, QJSValue):
            model = cast("object", model.toVariant())
        if isinstance(model, dict):
            found[str(cast("dict[str, object]", model)["id"])] = t
    return found


def strip_width(window: QQuickWindow) -> float:
    return tabs(window)["clock"].parentItem().width() + 16


def settled(layout: BarLayout, window: QQuickWindow) -> bool:
    result = layout._result  # pyright: ignore[reportPrivateUsage]
    return result is not None and abs(strip_width(window) - result.fitted.width) < 0.01


def wait_until(ready: Callable[[], bool], timeout_ms: int = 5000) -> None:
    """Wait on the condition, not a fixed time: frames arrive late on a loaded machine."""
    waited = 0
    while not ready() and waited < timeout_ms:
        QTest.qWait(20)
        waited += 20


def centre(item: QQuickItem) -> QPoint:
    return item.mapToScene(item.boundingRect().center()).toPoint()


def test_chips_collapse_to_every_width_and_come_back(ui: UI) -> None:
    _, layout, window = ui
    full = strip_width(window)
    layout.set_row(full - 20, [])
    QTest.qWait(50)
    assert set(cast("dict[str, int]", layout.levels).values()) == {0, 1}
    last = full
    for room in range(int(full), 200, -40):
        layout.set_row(room, [])
        # What QML draws is what the arithmetic decided on, once it has caught up.
        wait_until(lambda: settled(layout, window))
        width = strip_width(window)
        assert settled(layout, window), (room, width)
        assert layout.warning == ""
        assert width <= room
        assert width <= last + 1
        last = width
        assert tabs(window)["clock"].isVisible()
    layout.set_row(4000, [])
    wait_until(lambda: abs(strip_width(window) - full) < 0.01)
    assert strip_width(window) == pytest.approx(full)


def test_collapsed_chips_open_from_the_more_menu(ui: UI) -> None:
    bar, layout, window = ui
    layout.set_row(210, [])
    QTest.qWait(50)
    hidden = [name for name in CHIPS if not tabs(window)[name].isVisible()]
    assert hidden
    more = tabs(window)["more"]
    assert more.isVisible()
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=centre(more))
    QTest.qWait(300)
    menu = window.findChild(QQuickWindow, "moreMenu")
    assert menu is not None
    assert menu.isVisible()
    entries = [i for i in walk(menu.contentItem()) if i.property("modelData") is not None]
    assert len(entries) == len(hidden)
    QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=centre(entries[0]))
    QTest.qWait(50)
    assert bar.openId == hidden[0]
    assert not window.property("moreShown")
    # Its popup hangs from the "more" chip, as its own place on the bar is gone.
    popup = window.findChild(QQuickWindow, "itemPopup")
    assert popup is not None
    expected = more.mapToScene(more.boundingRect().center()).x()
    if window.width() != window.screen().size().width():
        expected += window.x()
    assert cast("float", popup.property("anchorX")) == pytest.approx(expected, abs=1)


def test_an_alert_comes_back_to_the_bar_and_stays_readable(ui: UI) -> None:
    bar, layout, window = ui
    room = strip_width(window)
    while tabs(window)["settings"].isVisible():  # fonts differ per OS: find the width
        room -= 20
        layout.set_row(room, [])
        QTest.qWait(20)
    bar._on_result("settings", "item", {"text": "3 late", "alert": "overdue"}, False)  # pyright: ignore
    QTest.qWait(50)
    settings = tabs(window)["settings"]
    assert settings.isVisible()
    assert settings.property("level") == 0


def test_the_warning_appears_names_the_neighbour_and_goes(ui: UI) -> None:
    _, layout, window = ui
    warning = window.findChild(QQuickItem, "overlapWarning")
    assert warning is not None
    assert not warning.isVisible()
    layout.set_row(1000, [Span(0, 480, "Pager"), Span(520, 1000, "Tray")])
    seen: set[str] = set()
    for _ in range(20):
        QTest.qWait(10)
        seen.add(cast("str", layout.warning))
    assert seen == {"The bar covers: Pager, Tray"}, "the warning's own width must not undo it"
    assert warning.isVisible()
    assert warning.property("text") == "! overlap issues"
    QTest.mouseMove(window, centre(warning))
    QTest.qWait(600)
    assert window.property("tipShown")
    layout.set_row(1000, [Span(0, 100, "Pager")])
    QTest.qWait(50)
    assert layout.warning == ""
    assert not warning.isVisible()


def test_collapsed_chip_shows_its_text_on_hover(ui: UI) -> None:
    _, layout, window = ui
    layout.set_row(strip_width(window) - 20, [])
    QTest.qWait(50)
    settings = tabs(window)["settings"]
    assert settings.property("level") == 1
    assert settings.property("tooltipText") == "Settings with a rather long label"


def test_the_chips_are_drawn_over_the_panel(ui: UI) -> None:
    # Siblings paint in z order, then in declaration order.
    _, _, window = ui
    strip = tabs(window)["clock"].parentItem().parentItem()
    siblings = strip.parentItem().childItems()
    painted = sorted(siblings, key=lambda i: (i.z(), siblings.index(i)))
    panel = window.findChild(QQuickItem, "panel")
    assert panel is not None
    assert painted.index(strip) > painted.index(panel)


def test_only_the_strip_takes_clicks_on_a_layer_surface(ui: UI) -> None:
    _, layout, window = ui
    if window.width() != window.screen().size().width():
        pytest.skip("a plain window is only as large as the strip")
    layout.set_row(4000, [Span(0, 2000, "Pager")])
    QTest.qWait(50)
    mask = window.mask().boundingRect()
    assert mask.x() == int(cast("float", layout.x))
    assert mask.height() == 36
    assert mask.width() == pytest.approx(strip_width(window), abs=2)


def test_docks_on_the_row_only() -> None:
    screen = QRect(1463, 0, 2560, 1440)
    found = (
        Dock(1803, 0, 600, 36, "Pager"),
        Dock(1463, 1396, 2560, 44, "Bottom dock"),
        Dock(0, 0, 1463, 30, "Other screen"),
        Dock(1463, 0, 40, 1440, ""),
        Dock(1900, 36, 100, 30, "Just below"),
        Dock(1900, 0, 100, 0, "Flat"),
    )
    assert spans(found, screen, 36) == [Span(340, 940, "Pager"), Span(0, 40, "another panel")]


@pytest.mark.parametrize(
    "payload",
    [
        "",
        "{}",
        "[1]",
        '[{"x": "0"}]',
        '[{"x":0,"y":0,"width":NaN,"height":1}]',
        '[{"x":true,"y":0,"width":1,"height":1}]',
    ],
)
def test_a_malformed_dock_report_is_refused(payload: str) -> None:
    with pytest.raises(ValueError):
        parse_docks(payload)


def test_dock_report_round_trip() -> None:
    sent = json.dumps([{"x": 1.5, "y": 0, "width": 2, "height": 3, "name": "p" * 200}])
    assert parse_docks(sent) == (Dock(1.5, 0, 2, 3, "p" * 80),)


@pytest.mark.parametrize(
    ("area", "expected"),
    [
        (QRect(0, 38, 1512, 944), QPoint(446, 38)),  # macOS: under the menu bar of a notched screen
        (QRect(1512, 25, 1920, 1055), QPoint(2162, 25)),  # macOS: a second screen to the right
        (QRect(0, 48, 1920, 1032), QPoint(650, 48)),  # Windows: taskbar on top
        (QRect(62, 0, 1858, 1080), QPoint(681, 0)),  # Windows: taskbar on the left
        (QRect(-1280, -200, 1280, 984), QPoint(-950, -200)),  # a screen left of and above the primary
        (QRect(0, 24, 400, 700), QPoint(-10, 24)),  # narrower than the bar: never past the left edge
    ],
)
def test_a_floating_bar_keeps_off_menu_bars_and_taskbars(area: QRect, expected: QPoint) -> None:
    assert platform.floating(area, 620) == expected


@pytest.mark.parametrize(("system", "desktop"), [("darwin", ""), ("win32", ""), ("linux", "GNOME")])
def test_only_kde_is_asked_about_docks(monkeypatch: pytest.MonkeyPatch, system: str, desktop: str) -> None:
    monkeypatch.setattr("sys.platform", system)
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", desktop)
    assert platform.watch_docks() is None


def test_wayland_without_layer_shell_goes_through_xwayland(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.platform", "linux")
    for key in ("QT_QPA_PLATFORM", "QT_FORCE_STDERR_LOGGING"):
        monkeypatch.setenv(key, "")  # so that it is put back afterwards
        monkeypatch.delenv(key)
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "ubuntu:GNOME")
    assert platform.prepare() == "Bar.qml"
    assert os.environ["QT_QPA_PLATFORM"] == "xcb;wayland"
    monkeypatch.setenv("QT_QPA_PLATFORM", "wayland")  # an explicit choice stands
    platform.prepare()
    assert os.environ["QT_QPA_PLATFORM"] == "wayland"


@pytest.mark.parametrize("name", ["Bar.qml", "Popup.qml", "SearchPopup.qml"])
def test_floating_windows_stay_when_another_app_is_in_front_on_macos(name: str) -> None:
    """Qt's Cocoa plugin reads this property; without it macOS hides tool windows."""
    source = (QML_DIR / name).read_text(encoding="utf-8")
    assert "property bool _q_macAlwaysShowToolWindow: true" in source
