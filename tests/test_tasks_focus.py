"""Explicit editor clicks acquire keyboard focus without hover stealing it."""

import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import cast

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QSG_RHI_BACKEND", "software")

import pytest
from PySide6.QtCore import QPointF, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem, QQuickWindow
from PySide6.QtTest import QTest

from talos_bar import glue
from talos_bar.app import QML_DIR, Bar


def wait_until(ready: Callable[[], bool], timeout_ms: int = 5000) -> None:
    """Wait on the condition, not a fixed time: frames arrive late on a loaded machine."""
    waited = 0
    while not ready() and waited < timeout_ms:
        QTest.qWait(20)
        waited += 20


@pytest.fixture
def popup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Bar, QQuickWindow, QQuickItem]]:
    app = cast("QGuiApplication", QGuiApplication.instance() or QGuiApplication([]))
    source = QML_DIR.parent / "glue/builtin/tasks.py"
    (tmp_path / "tasks.py").write_text(
        "from talos_bar.glue import item, popup, action\n"
        '@item("tasks", label="Tasks")\n'
        "def tasks(ctx): pass\n"
        '@popup("tasks")\n'
        f'def editor(ctx): return {{"component": {str(source.parent / "Tasks.qml")!r}, '
        '"text": "original", "synced": True}\n'
        '@action("tasks", "save")\n'
        "def save(ctx, payload): pass\n"
    )
    monkeypatch.setattr(glue, "glue_dirs", lambda: [tmp_path])
    bar = Bar()
    engine = QQmlApplicationEngine()
    layer_shell = QGuiApplication.platformName() == "wayland"
    engine.rootContext().setContextProperty("bar", bar)
    engine.rootContext().setContextProperty("layerShell", layer_shell)
    component = "WaylandPopup" if layer_shell else "Popup"
    engine.loadData(
        f"""import QtQuick
{component} {{
    shown: bar.openId !== ""
    itemId: bar.openId
    content: bar.popup
    focusable: bar.popupFocus
}}
""".encode(),
        QUrl.fromLocalFile(str(QML_DIR / "FocusTest.qml")),
    )
    assert engine.rootObjects()
    window = cast("QQuickWindow", engine.rootObjects()[0])
    bar.hoverOpen("tasks")
    assert bar._pool.waitForDone(1000)  # pyright: ignore[reportPrivateUsage]
    QTest.qWait(300)
    text = window.findChild(QQuickItem, "tasksEditor")
    assert text is not None
    # A click lands where the editor is now, so the drop has to have finished.
    frame = next(i for i in window.findChildren(QQuickItem) if i.property("animating") is not None)
    wait_until(lambda: not frame.property("animating"))
    yield bar, window, text
    bar.close()
    assert bar._pool.waitForDone(1000)  # pyright: ignore[reportPrivateUsage]
    import shiboken6

    shiboken6.delete(engine)
    shiboken6.delete(bar)
    app.processEvents()


def test_clicking_hover_open_editor_pins_and_accepts_typing(
    popup: tuple[Bar, QQuickWindow, QQuickItem],
) -> None:
    bar, window, text = popup
    assert window.isVisible()
    assert not bar.popupFocus, "Hover alone must not acquire keyboard focus"
    if QGuiApplication.platformName() != "wayland":
        assert window.flags() & Qt.WindowType.WindowDoesNotAcceptFocus
    # The text area can exceed the viewport: click near its visible top left.
    position = text.mapToScene(QPointF(24, 24)).toPoint()
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=position)
    wait_until(lambda: bool(bar.popupFocus))
    assert bar.popupFocus, "An explicit editor click must pin a hover-opened Tasks popup"
    assert bar.openId == "tasks"
    if QGuiApplication.platformName() != "wayland":
        assert not window.flags() & Qt.WindowType.WindowDoesNotAcceptFocus
    text = window.findChild(QQuickItem, "tasksEditor")
    assert text is not None
    before = cast("str", text.property("text"))
    QTest.keyClick(window, Qt.Key.Key_End)
    for key in " edited":
        QTest.keyClick(window, Qt.Key(ord(key.upper())))
    assert text.property("text") == before + " edited"
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=position)
    QTest.keyClick(window, Qt.Key.Key_End)
    for key in " again":
        QTest.keyClick(window, Qt.Key(ord(key.upper())))
    assert bar.openId == "tasks", "Repeated editor clicks must not toggle the popup closed"
    assert text.property("text") == before + " edited again"


def test_clicking_tall_markdown_editor_never_scrolls_to_bottom(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: clicking a hover-opened multi-page TASKS.md must stay at the top."""
    app = cast("QGuiApplication", QGuiApplication.instance() or QGuiApplication([]))
    tall_doc = "# Top Items\n\n" + "\n".join(f"- [ ] task line number {i:03d}" for i in range(1, 140)) + "\n"
    source = QML_DIR.parent / "glue/builtin/tasks.py"
    (tmp_path / "tasks.py").write_text(
        "from talos_bar.glue import item, popup, action\n"
        '@item("tasks", label="Tasks")\n'
        "def tasks(ctx): pass\n"
        '@popup("tasks")\n'
        f'def editor(ctx): return {{"component": {str(source.parent / "Tasks.qml")!r}, '
        f'"text": {tall_doc!r}, "synced": True}}\n'
        '@action("tasks", "save")\n'
        "def save(ctx, payload): pass\n"
    )
    monkeypatch.setattr(glue, "glue_dirs", lambda: [tmp_path])
    bar = Bar()
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("bar", bar)
    engine.rootContext().setContextProperty("layerShell", False)
    engine.loadData(
        b"""import QtQuick
Popup {
    shown: bar.openId !== ""
    itemId: bar.openId
    content: bar.popup
    focusable: bar.popupFocus
}
""",
        QUrl.fromLocalFile(str(QML_DIR / "FocusTallTest.qml")),
    )
    assert engine.rootObjects()
    window = cast("QQuickWindow", engine.rootObjects()[0])
    try:
        bar.hoverOpen("tasks")
        assert bar._pool.waitForDone(1000)  # pyright: ignore[reportPrivateUsage]
        QTest.qWait(300)
        frame = next(i for i in window.findChildren(QQuickItem) if i.property("animating") is not None)
        wait_until(lambda: not frame.property("animating"))

        editor = window.findChild(QQuickItem, "tasksEditor")
        scroll = window.findChild(QQuickItem, "tasksEditorScroll")
        assert editor is not None and scroll is not None
        flick = cast("QQuickItem", scroll.property("contentItem"))
        assert flick is not None
        assert cast("float", flick.property("contentHeight")) > cast("float", flick.property("height"))
        assert cast("float", flick.property("contentY")) == 0.0
        assert cast("int", editor.property("cursorPosition")) == 0

        # Click near the top-left of the visible viewport to pin focus.
        pos = scroll.mapToScene(QPointF(30, 24)).toPoint()
        QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=pos)
        wait_until(lambda: bool(bar.popupFocus))
        QTest.qWait(150)
        # Re-query in case Python's __pycache__ write triggered a QFileSystemWatcher reload.
        editor = window.findChild(QQuickItem, "tasksEditor")
        scroll = window.findChild(QQuickItem, "tasksEditorScroll")
        assert editor is not None and scroll is not None
        flick = cast("QQuickItem", scroll.property("contentItem"))
        assert flick is not None
        assert cast("float", flick.property("contentY")) == 0.0, "Clicking near top must not scroll to bottom"
        assert cast("int", editor.property("cursorPosition")) < 120, (
            "Cursor must stay near the clicked top line"
        )
    finally:
        bar.close()
        assert bar._pool.waitForDone(1000)  # pyright: ignore[reportPrivateUsage]
        import shiboken6

        shiboken6.delete(engine)
        shiboken6.delete(bar)
        app.processEvents()


def test_board_mode_pins_focus_without_scrolling_and_toggles_markdown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Interactive Board mode opens at top, pins cleanly on click, and commits Markdown via board_op."""
    import json
    import subprocess

    app = cast("QGuiApplication", QGuiApplication.instance() or QGuiApplication([]))
    repo = tmp_path / "tasks"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
    md = "# Top Items\n\n" + "\n".join(f"  - [ ] item {i}" for i in range(1, 35)) + "\n"
    (repo / "TASKS.md").write_text(md)
    subprocess.run(["git", "-C", str(repo), "add", "TASKS.md"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "init"], check=True)

    monkeypatch.setenv("TASKS_REPO", str(repo))
    monkeypatch.delenv("TALOS_BAR_TASKS_CMD", raising=False)
    glue.forget_scripts()
    qml_path = str(QML_DIR.parent / "glue/builtin/Tasks.qml")
    builtin_tasks = str(QML_DIR.parent / "glue/builtin/tasks.py")
    glue_dir = tmp_path / "glue"
    glue_dir.mkdir()
    (glue_dir / "tasks_proxy.py").write_text(
        "import importlib.util\n"
        f"spec = importlib.util.spec_from_file_location('_builtin_tasks', {builtin_tasks!r})\n"
        "assert spec and spec.loader\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(mod)\n"
        "from talos_bar.glue import item, popup, action\n"
        '@item("tasks", label="Tasks")\n'
        "def refresh(ctx): return mod.refresh(ctx)\n"
        '@popup("tasks")\n'
        f'def editor(ctx): return {{**mod.editor(ctx), "component": {qml_path!r}}}\n'
        '@action("tasks", "save")\n'
        "def save(ctx, payload): return mod.save(ctx, payload)\n"
        '@action("tasks", "board_op")\n'
        "def board_op(ctx, payload): return mod.board_op(ctx, payload)\n"
    )
    monkeypatch.setattr(glue, "glue_dirs", lambda: [glue_dir])
    bar = Bar()
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("bar", bar)
    engine.rootContext().setContextProperty("layerShell", False)
    engine.loadData(
        b"""import QtQuick
Popup {
    shown: bar.openId !== ""
    itemId: bar.openId
    content: bar.popup
    focusable: bar.popupFocus
}
""",
        QUrl.fromLocalFile(str(QML_DIR / "BoardFocusTest.qml")),
    )
    assert engine.rootObjects()
    window = cast("QQuickWindow", engine.rootObjects()[0])
    try:
        bar.hoverOpen("tasks")
        assert bar._pool.waitForDone(3000)  # pyright: ignore[reportPrivateUsage]
        QTest.qWait(300)
        frame = next(i for i in window.findChildren(QQuickItem) if i.property("animating") is not None)
        wait_until(lambda: not frame.property("animating"))

        board_scroll = window.findChild(QQuickItem, "tasksBoardScroll")
        quick_input = window.findChild(QQuickItem, "quickAddInput")
        assert board_scroll is not None and quick_input is not None
        assert cast("float", board_scroll.property("contentY")) == 0.0

        # Click quick-add input on hover-opened board: pins focus without scrolling.
        pos = quick_input.mapToScene(QPointF(24, 10)).toPoint()
        QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=pos)
        wait_until(lambda: bool(bar.popupFocus))
        QTest.qWait(150)
        board_scroll = window.findChild(QQuickItem, "tasksBoardScroll")
        assert board_scroll is not None
        assert cast("float", board_scroll.property("contentY")) == 0.0

        # Toggle line 2 ("  - [ ] item 1") via board_op and verify pure Markdown + XP update.
        bar.action("tasks", "board_op", json.dumps({"op": "toggle", "line": 2, "text": md, "base": md}))
        assert bar._pool.waitForDone(3000)  # pyright: ignore[reportPrivateUsage]

        def _done_count() -> int:
            popup_map = cast("dict[str, object]", bar.property("popup"))
            board_map = cast("dict[str, object]", popup_map.get("board", {}))
            stats_map = cast("dict[str, object]", board_map.get("stats", {}))
            return cast("int", stats_map.get("doneCount", 0))

        wait_until(lambda: _done_count() == 1)
        assert "  - [x] item 1\n" in (repo / "TASKS.md").read_text()
        popup_data = cast("dict[str, object]", bar.property("popup"))
        board = cast("dict[str, object]", popup_data["board"])
        stats = cast("dict[str, object]", board["stats"])
        assert cast("int", stats["doneCount"]) == 1
        assert cast("int", stats["doneToday"]) >= 1
    finally:
        bar.close()
        assert bar._pool.waitForDone(3000)  # pyright: ignore[reportPrivateUsage]
        import shiboken6

        shiboken6.delete(engine)
        shiboken6.delete(bar)
        app.processEvents()
