"""Bar application: loads glue, runs it off the GUI thread, feeds QML."""

from __future__ import annotations

import sys
import traceback
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import TypedDict, cast

from PySide6.QtCore import (
    Property,
    QFileSystemWatcher,
    QObject,
    QRectF,
    QRunnable,
    QSize,
    QThreadPool,
    QTimer,
    QUrl,
    Signal,
    Slot,
)
from PySide6.QtGui import QFont, QGuiApplication, QIcon, QPixmap, QRegion, QWindow
from PySide6.QtQml import QQmlApplicationEngine, QQmlError, QQmlImageProviderBase
from PySide6.QtQuick import QQuickImageProvider

from talos_bar import _env, glue, platform, search
from talos_bar.bar_layout import BarLayout

QML_DIR = Path(__file__).parent / "qml"


class _JobKind(Enum):
    """Kind of background job result posted back to the GUI thread."""

    ITEM = "item"
    ACTION = "action"
    POPUP = "popup"


@dataclass(frozen=True, slots=True)
class _QueuedAction:
    """One serialized QML action waiting to run on the thread pool."""

    item: glue.Item
    name: str
    payload: str
    saved_text: str
    revision: int


class ItemContent(TypedDict):
    """QML delegate view model for a single bar item."""

    id: str
    text: str
    subtext: str
    icon: str
    dot: str
    badge: str
    badgeColor: str
    alert: str
    tooltip: str
    hidden: bool
    error: bool
    plain: bool
    expandable: bool
    hover: bool


def _wire_job_kind(kind: _JobKind | str) -> str:  # pyrighter: edge
    return kind.value if isinstance(kind, _JobKind) else kind


class _Job(QRunnable):
    """Runs one glue call on the pool and posts its result back as `kind`."""

    def __init__(
        self, bar: Bar, item_id: str, kind: _JobKind | str, fn: Callable[[glue.Context], object]
    ) -> None:
        super().__init__()
        self.bar, self.item_id, self.kind, self.fn = bar, item_id, _wire_job_kind(kind), fn

    def run(self) -> None:
        try:
            out = self.fn(self.bar.ctx)
            self.bar.result.emit(self.item_id, self.kind, out if out is not None else "", False)
        except Exception as exc:
            traceback.print_exc()
            self.bar.result.emit(self.item_id, self.kind, str(exc), True)


def _blank_view(it: glue.Item) -> ItemContent:
    return {
        "id": it.id,
        "text": it.label,
        "subtext": "",
        "icon": "",
        "dot": "",
        "badge": "",
        "badgeColor": "",
        "alert": "",
        "tooltip": "",
        "hidden": False,
        "error": False,
        "plain": it.plain,
        "expandable": it.popup is not None,
        "hover": it.hover,
    }


class ItemView(QObject):
    """Keep each QML delegate alive while its displayed data refreshes."""

    changed = Signal()

    def __init__(self, value: ItemContent, parent: QObject) -> None:
        super().__init__(parent)
        self.value = value

    @Property("QVariantMap", notify=changed)  # pyright: ignore[reportArgumentType]
    def content(self) -> ItemContent:
        return self.value


# Breeze names the glue uses, mapped to icons Adwaita and other non-KDE
# themes also have, for desktops without Breeze installed.
ICON_FALLBACKS = {
    "view-calendar-agenda": "x-office-calendar",
    "view-calendar-day": "x-office-calendar",
    "view-task": "emblem-default",
    "system-users": "avatar-default",
    "internet-services": "applications-internet",
}


class IconProvider(QQuickImageProvider):
    """``image://icon/<name>``: freedesktop theme icons for QML."""

    def __init__(self) -> None:
        super().__init__(QQmlImageProviderBase.ImageType.Pixmap)

    def requestPixmap(self, id: str, size: QSize, requestedSize: QSize) -> QPixmap:
        side = max(requestedSize.width(), requestedSize.height(), 16)
        icon = QIcon.fromTheme(id)
        if icon.isNull() and id in ICON_FALLBACKS:
            icon = QIcon.fromTheme(ICON_FALLBACKS[id])
        pix = icon.pixmap(side, side)
        size.setWidth(pix.width())
        size.setHeight(pix.height())
        return pix


def _kde_font() -> QFont | None:
    """The Plasma UI font from kdeglobals (``font=Family,10,...``), if set."""
    path = Path.home() / ".config" / "kdeglobals"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        if line.startswith("font="):
            family, _, rest = line[5:].partition(",")
            size = rest.split(",", 1)[0]
            return QFont(family, int(size) if size.isdigit() else 10)
    return None


def _use_desktop_theme(app: QGuiApplication) -> None:
    # A bare Qt app on Plasma gets neither the UI font nor the icon theme;
    # take the same ones the panel uses, falling back quietly elsewhere.
    font = _kde_font()
    if font is not None:
        app.setFont(font)
    if not QIcon.themeName() or QIcon.themeName() == "hicolor":
        QIcon.setThemeName("breeze-dark")
    # Without Breeze (GNOME, most other desktops) look in Adwaita next.
    if not QIcon.fallbackThemeName() or QIcon.fallbackThemeName() == "hicolor":
        QIcon.setFallbackThemeName("Adwaita")


class Bar(QObject):
    itemsChanged = Signal()
    popupChanged = Signal()
    # popupFocus has its own signal: pinning a hover-opened popup must not make
    # QML re-read (and rebuild) the popup's content (talos-bar#56).
    focusChanged = Signal()
    result = Signal(str, str, object, bool)
    actionFinished = Signal(str, str, str, bool, str)
    # glue.poke(id) from any thread; queued onto the GUI thread.
    poked = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.ctx = glue.Context()
        self._items: dict[str, glue.Item] = {}
        self._view: dict[str, ItemContent] = {}
        self._item_views: dict[str, ItemView] = {}
        self._timers: dict[str, QTimer] = {}
        self._pool = QThreadPool.globalInstance()
        self._actions: dict[str, list[_QueuedAction]] = {}
        self._popup_versions: dict[str, int] = {}
        # Last `open_popup` token per item; see glue.Rich.
        self._popup_tokens: dict[str, str] = {}
        self._drafts: dict[str, str] = {}
        self._draft_bases: dict[str, str] = {}
        self._draft_errors: dict[str, str] = {}
        self._draft_revisions: dict[str, int] = {}
        self._open = ""  # id of the item whose popup is showing
        # Only a popup the user clicked open may take the keyboard, as in
        # Plasma; one opened by hover (or by code) must never steal focus.
        self._focus = False
        self._popup: dict[str, object] = {}
        self.result.connect(self._on_result)
        self.poked.connect(self._poke)
        glue.set_poke(self.poked.emit)
        self._watch = QFileSystemWatcher(self)
        self._watch.directoryChanged.connect(self._changed)
        self._watch.fileChanged.connect(self._changed)
        # Set by main(); reload() trims QML components nothing uses any more.
        self.engine: QQmlApplicationEngine | None = None
        # Bumped per reload: the engine caches components by URL, so a new
        # query string makes an edited popup's QML load fresh.
        self._generation = 0
        self.reload()

    @Property(list, notify=itemsChanged)  # pyright: ignore[reportArgumentType]
    def items(self) -> list[ItemView]:
        ordered = sorted(self._items.values(), key=lambda i: (i.order, i.id))
        return [self._item_views[i.id] for i in ordered]

    @Property(str, notify=popupChanged)  # pyright: ignore[reportArgumentType]
    def openId(self) -> str:
        return self._open

    @Property(bool, notify=focusChanged)  # pyright: ignore[reportArgumentType]
    def popupFocus(self) -> bool:
        return self._focus

    @Property("QVariantMap", notify=popupChanged)  # pyright: ignore[reportArgumentType]
    def popup(self) -> dict[str, object]:
        return self._popup

    @Slot(str)
    def _changed(self, _path: str) -> None:
        self.reload()

    @Slot()
    def reload(self) -> None:
        for t in self._timers.values():
            t.stop()
        self._timers.clear()
        self._items.clear()
        # Scripts are imported once and cached; popup QML is cached by URL.
        # Without dropping both, a reload keeps running the old code.
        glue.forget_scripts()
        self._generation += 1
        if self.engine is not None:
            self.engine.trimComponentCache()
        files: list[Path] = []
        for d in glue.glue_dirs():
            if d.is_dir():
                files += sorted(p for p in d.glob("*.py") if not p.name.startswith("_"))
                self._watch.addPath(str(d))
                for qml in d.glob("*.qml"):
                    self._watch.addPath(str(qml))
        if glue.SCRIPTS.is_dir():
            for script in glue.SCRIPTS.glob("*.py"):
                self._watch.addPath(str(script))
        for f in files:
            self._watch.addPath(str(f))
            for it in glue.load_file(f):
                self._items[it.id] = it
                v = self._view.setdefault(it.id, _blank_view(it))
                v["plain"] = it.plain
                v["expandable"] = it.popup is not None
                v["hover"] = it.hover
                if it.id not in self._item_views:
                    self._item_views[it.id] = ItemView(v, self)
                self._item_views[it.id].changed.emit()
                self._schedule(it)
        if self._open not in self._items:
            self.close()
        self.itemsChanged.emit()

    def _schedule(self, it: glue.Item) -> None:
        if not it.refresh:
            return
        t = QTimer(self)
        t.setInterval(int(it.interval * 1000))
        t.timeout.connect(lambda: self._tick(it))
        t.start()
        self._timers[it.id] = t
        self._tick(it)

    @Slot(str)
    def _poke(self, item_id: str) -> None:
        it = self._items.get(item_id)
        if it is not None:
            self._tick(it)

    def _tick(self, it: glue.Item) -> None:
        if it.refresh:
            self._pool.start(_Job(self, it.id, "item", it.refresh))
        # An open popup follows its item's refresh interval.
        if it.popup and self._open == it.id:
            self._request_popup(it)

    @Slot(str, str, object, bool)
    def _on_result(self, item_id: str, kind: str, out: object, error: bool) -> None:
        if item_id not in self._view:
            return
        if kind.startswith("popup:"):
            if kind != f"popup:{self._popup_versions.get(item_id, 0)}":
                return
            resolved_kind = _JobKind.POPUP
        else:
            try:
                resolved_kind = _JobKind(kind)
            except ValueError:
                resolved_kind = _JobKind.ITEM
        if resolved_kind is _JobKind.ACTION:
            self._finish_action(item_id, error, str(out) if error else "")
        if resolved_kind is _JobKind.POPUP:
            if item_id == self._open:
                content = cast("Mapping[str, object]", out) if isinstance(out, dict) else None
                self._set_popup(item_id, content or {}, error)
            return
        v = self._view[item_id]
        v["error"] = error
        if error:
            v["hidden"] = False
        if isinstance(out, dict):
            rich = cast("glue.Rich", out)
            v["text"] = rich.get("text", v["text"])
            v["subtext"] = rich.get("subtext", "")
            v["icon"] = rich.get("icon", "")
            v["dot"] = rich.get("dot", "")
            v["badge"] = rich.get("badge", "")
            v["badgeColor"] = rich.get("badge_color", "")
            v["alert"] = rich.get("alert", "")
            v["tooltip"] = rich.get("tooltip", "")
            v["hidden"] = rich.get("hidden", False)
            token = rich.get("open_popup", "")
            previous = self._popup_tokens.get(item_id, "")
            self._popup_tokens[item_id] = token
            if token and token != previous:
                self.open(item_id)
        elif not error:
            v["text"] = str(out)
        self._item_views[item_id].changed.emit()

    def _set_popup(self, item_id: str, content: Mapping[str, object], error: bool) -> None:
        it = self._items[item_id]
        component = str(content.get("component", "ListPopup.qml"))
        here = it.source.parent / component if it.source else None
        path = here if here and here.is_file() else QML_DIR / component
        url = QUrl.fromLocalFile(str(path))
        url.setQuery(f"v={self._generation}")
        previous = self._popup
        self._popup = {**content, "component": url.toString(), "error": error}
        if item_id in self._drafts:
            self._popup.update(
                text=self._drafts[item_id],
                baseText=self._draft_bases[item_id],
                editorDirty=True,
                editorRevision=self._draft_revisions[item_id],
                saving=bool(self._actions.get(item_id)),
                saveError=item_id in self._draft_errors,
                saveErrorMessage=self._draft_errors.get(item_id, ""),
            )
        if self._popup == previous:
            return  # an unchanged refresh must not make QML rebuild the popup
        self.popupChanged.emit()

    @Slot(str)
    def click(self, item_id: str) -> None:
        it = self._items.get(item_id)
        if it is None:
            return
        if it.popup is not None:
            if self._open == item_id and not self._focus:
                # Clicking a hover-opened tab pins it and hands it the keyboard.
                self._focus = True
                self.focusChanged.emit()
            else:
                self.toggle(item_id, focus=True)
            return
        if it.click is None:
            return
        on_click, refresh = it.click, it.refresh

        def clicked(ctx: glue.Context) -> glue.Output:
            on_click(ctx)
            return refresh(ctx) if refresh else None

        self._pool.start(_Job(self, item_id, "item", clicked))

    def toggle(self, item_id: str, focus: bool = False) -> None:
        if self._open == item_id:
            self.close()
        else:
            self.open(item_id, focus)

    @Slot(str)
    def hoverOpen(self, item_id: str) -> None:
        self.open(item_id)

    def open(self, item_id: str, focus: bool = False) -> None:
        it = self._items.get(item_id)
        if it is None or it.popup is None or self._open == item_id:
            return
        self._open = item_id
        self._focus = focus
        self._popup = {}
        self.popupChanged.emit()
        self.focusChanged.emit()
        self._request_popup(it)

    @Slot()
    def focusPopup(self) -> None:
        """Pin the open popup and hand it the keyboard, as a click on its tab does.

        A popup that glue opened by itself (`open_popup`) does not take the
        keyboard; its QML calls this when the user starts typing in it.
        """
        if self._open and not self._focus:
            self._focus = True
            self.focusChanged.emit()

    @Slot()
    def close(self) -> None:
        if self._open:
            self._open = ""
            self._focus = False
            self.popupChanged.emit()
            self.focusChanged.emit()

    @Slot(QWindow, list)
    def setInputRects(self, window: QWindow, rects: list[QRectF]) -> None:
        """Limit pointer input to the drawn popup parts on a screen-wide surface."""
        region = QRegion()
        for r in rects:
            region = region.united(r.toAlignedRect())
        # An empty QWindow mask means "reset to the whole window". While a
        # dropdown is fully clipped, an off-surface pixel keeps input empty.
        if region.isEmpty():
            region = QRegion(-1, -1, 1, 1)
        window.setMask(region)

    @Slot(str, str, str)
    def action(self, item_id: str, name: str, payload: str) -> None:
        """A popup's QML asks its glue to do something (save, join, ...)."""
        it = self._items.get(item_id)
        handler = it.actions.get(name) if it else None
        if it is None or handler is None:
            print(f"talos-bar: no action {name!r} on {item_id!r}", file=sys.stderr)
            return

        self._popup_versions[item_id] = self._popup_versions.get(item_id, 0) + 1
        queue = self._actions.setdefault(item_id, [])
        saved_text, revision = payload, -1
        if name == "save" and item_id in self._drafts:
            saved_text, revision = self._drafts[item_id], self._draft_revisions[item_id]
        queue.append(
            _QueuedAction(
                item=it,
                name=name,
                payload=payload,
                saved_text=saved_text,
                revision=revision,
            )
        )
        if len(queue) == 1:
            self._start_action(item_id)

    @Slot(str, str, str, result=int)
    def setDraft(self, item_id: str, text: str, base: str) -> int:
        """Keep unsaved editor text alive when its popup is destroyed."""
        self._drafts[item_id] = text
        self._draft_bases[item_id] = base
        revision = self._draft_revisions.get(item_id, 0) + 1
        self._draft_revisions[item_id] = revision
        return revision

    @Slot(str, result=bool)
    def hasPendingActions(self, item_id: str) -> bool:
        return bool(self._actions.get(item_id))

    @Slot(str)
    def discardDraft(self, item_id: str) -> None:
        """Explicitly discard a failed draft and reload the saved file."""
        if self._actions.get(item_id):
            return
        self._drafts.pop(item_id, None)
        self._draft_bases.pop(item_id, None)
        self._draft_errors.pop(item_id, None)
        it = self._items.get(item_id)
        if it is not None and self._open == item_id:
            self._request_popup(it)

    def _request_popup(self, it: glue.Item) -> None:
        if it.popup is None:
            return
        version = self._popup_versions.get(it.id, 0) + 1
        self._popup_versions[it.id] = version
        self._pool.start(_Job(self, it.id, f"popup:{version}", it.popup))

    def _start_action(self, item_id: str) -> None:
        queued = self._actions[item_id][0]
        it, name, payload = queued.item, queued.name, queued.payload
        handler = it.actions[name]

        def run(ctx: glue.Context) -> glue.Output:
            handler(ctx, payload)
            return it.refresh(ctx) if it.refresh else None

        self._pool.start(_Job(self, item_id, _JobKind.ACTION, run))

    def _finish_action(self, item_id: str, error: bool, message: str) -> None:
        queue = self._actions[item_id]
        queued = queue.pop(0)
        it, name, payload, saved_text, revision = (
            queued.item,
            queued.name,
            queued.payload,
            queued.saved_text,
            queued.revision,
        )
        if name == "save":
            if error:
                self._draft_errors[item_id] = message
            else:
                self._draft_errors.pop(item_id, None)
                if (
                    self._draft_revisions.get(item_id) == revision
                    and self._drafts.get(item_id) == saved_text
                    and not queue
                ):
                    del self._drafts[item_id]
                    self._draft_bases.pop(item_id, None)
                elif item_id in self._drafts:
                    self._draft_bases[item_id] = saved_text
        self.actionFinished.emit(item_id, name, payload, not error, message)
        if queue:
            self._start_action(item_id)
        else:
            del self._actions[item_id]
            if self._open == item_id:
                self._request_popup(it)


def _print_warnings(warnings: list[QQmlError]) -> None:
    for w in warnings:
        print(f"qml: {w.toString()}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    qml = QML_DIR / platform.prepare()
    app = QGuiApplication(argv or sys.argv)
    app.setApplicationName("talos-bar")
    # Monitors sleeping take the bar's output, and with it every window;
    # stay up so Placement can put the bar back when they wake.
    app.setQuitOnLastWindowClosed(False)
    _use_desktop_theme(app)
    bar = Bar()
    layer_shell = qml.name == "WaylandBar.qml"
    # The floating fallback has always been centred; only layer-shell has an alignment.
    layout = BarLayout(_env.get(_env.EnvKey.TALOS_BAR_ALIGN, "right") if layer_shell else "center")
    engine = QQmlApplicationEngine()
    bar.engine = engine
    engine.addImageProvider("icon", IconProvider())
    engine.rootContext().setContextProperty("bar", bar)
    # Created before the QML loads so its menu can bind to it at once.
    engine.rootContext().setContextProperty("barLayout", layout)
    docks = platform.watch_docks()
    placement = platform.Placement(layout, docks)
    engine.rootContext().setContextProperty("placement", placement)
    engine.rootContext().setContextProperty("layerShell", layer_shell)
    engine.warnings.connect(_print_warnings)
    engine.load(QUrl.fromLocalFile(str(qml)))
    if not engine.rootObjects():
        print(f"talos-bar: failed to load {qml}", file=sys.stderr)
        return 1
    root = engine.rootObjects()[0]
    assert isinstance(root, QWindow)
    platform.dock(root, placement)
    if docks is not None:
        docks.start()
        app.aboutToQuit.connect(docks.stop)
    # The Super+Space popup: its own window, driven by talos-searchd.
    engine.rootContext().setContextProperty("search", search.Search(app))
    popup = "WaylandSearchPopup.qml" if layer_shell else "SearchPopup.qml"
    engine.load(QUrl.fromLocalFile(str(QML_DIR / popup)))
    return app.exec()
