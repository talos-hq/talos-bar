"""Edge docking.

On Wayland compositors with wlr-layer-shell (KWin, Hyprland, Sway) the bar
uses layer-shell-qt through ``qml/WaylandBar.qml``, which anchors it and
reserves screen space. Everywhere else the spike floats a frameless window at
the top centre of the screen, under any menu bar or panel that reserved that
edge; X11 struts, the Windows AppBar and the macOS NSPanel land per OS as
described in docs/DESIGN.md. ``bar_layout`` decides where on the row it goes.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Property, QLibraryInfo, QObject, QPoint, QRect, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication, QScreen, QWindow

from talos_bar import _env
from talos_bar.bar_layout import BarLayout
from talos_bar.platform import docks

if TYPE_CHECKING:
    from talos_bar.platform.kwin_docks import KWinDocks

# As in qml/Theme.qml.
BAR_HEIGHT = 36
SHADOW_PAD = 10


def _layer_shell_qt_installed() -> bool:
    """Whether layer-shell-qt's Qt plugin is on Qt's plugin path.

    PySide6 from PyPI does not ship it; without it the layer-shell
    integration and the org.kde.layershell QML import both fail to load.
    """
    dirs = [d for d in _env.get(_env.EnvKey.QT_PLUGIN_PATH).split(os.pathsep) if d]
    dirs.append(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath))
    return any(Path(d, "wayland-shell-integration", "liblayer-shell.so").is_file() for d in dirs)


def use_layer_shell() -> bool:
    """Decide before QGuiApplication exists: Qt reads the shell integration at startup."""
    # GNOME's compositor does not implement wlr-layer-shell.
    desktop = _env.get(_env.EnvKey.XDG_CURRENT_DESKTOP).upper().split(":")
    return (
        sys.platform == "linux"
        and bool(_env.get(_env.EnvKey.WAYLAND_DISPLAY))
        and _env.get(_env.EnvKey.QT_QPA_PLATFORM, "wayland").startswith("wayland")
        and _env.flag(_env.EnvKey.TALOS_BAR_LAYER_SHELL, default=True)
        and "GNOME" not in desktop
        and _layer_shell_qt_installed()
    )


def prepare() -> str:
    """Set process-wide Qt options; return the root QML file name to load."""
    # Qt on KDE sends QML console output to the journal; keep it on stderr.
    _env.set_default(_env.EnvKey.QT_FORCE_STDERR_LOGGING, "1")
    if use_layer_shell():
        _env.set_value(_env.EnvKey.QT_WAYLAND_SHELL_INTEGRATION, "layer-shell")
        return "WaylandBar.qml"
    if sys.platform == "linux" and _env.get(_env.EnvKey.WAYLAND_DISPLAY) and _env.get(_env.EnvKey.DISPLAY):
        # A plain Wayland window cannot choose its place: GNOME puts it mid-screen.
        # Through XWayland it can. Wayland stays the fallback if Qt's xcb plugin won't load.
        _env.set_default(_env.EnvKey.QT_QPA_PLATFORM, "xcb;wayland")
    return "Bar.qml"


def watch_docks() -> KWinDocks | None:
    """KWin's view of other panels, on KDE; None where nothing needs dodging."""
    desktop = _env.get(_env.EnvKey.XDG_CURRENT_DESKTOP).upper().split(":")
    if sys.platform != "linux" or "KDE" not in desktop:
        return None
    try:
        from talos_bar.platform.kwin_docks import KWinDocks as Docks
    except ImportError as exc:  # a PySide6 built without QtDBus
        print(f"talos-bar: cannot see other panels: {exc}", file=sys.stderr)
        return None
    return Docks()


def floating(area: QRect, window_width: int) -> QPoint:
    """Top centre of the area menu bars, taskbars and panels leave; the shadow may hang outside."""
    strip = window_width - SHADOW_PAD * 2
    return QPoint(area.x() + max(0, (area.width() - strip) // 2) - SHADOW_PAD, area.y())


def _state_file() -> Path:
    base = _env.get_path(_env.EnvKey.XDG_STATE_HOME, Path.home() / ".local" / "state")
    return base / "talos-bar" / "screen"


class Placement(QObject):
    """Which output the bar lives on: chosen by the user, and kept.

    The choice is an output name (HDMI-A-1) saved under XDG_STATE_HOME;
    TALOS_BAR_SCREEN is only the default until something is chosen. Qt's
    primary screen is a last resort, because on KWin it can name a side
    monitor. While the chosen output is gone (asleep, unplugged) the bar
    waits on another one and goes back as soon as it reappears -- a restart
    during monitor sleep used to strand it on a side monitor for good.
    """

    screensChanged = Signal()

    def __init__(self, layout: BarLayout, kwin: KWinDocks | None = None) -> None:
        super().__init__()
        self._layout = layout
        self._kwin = kwin
        self._window = QWindow()  # replaced by dock() once QML has loaded
        self._watched: QScreen | None = None
        self._shown = False
        try:
            saved = _state_file().read_text().strip()
        except OSError:
            saved = ""
        self._wanted = saved or _env.get(_env.EnvKey.TALOS_BAR_SCREEN)
        app = QGuiApplication.instance()
        assert isinstance(app, QGuiApplication)
        app.screenAdded.connect(self._check)

        # Re-check once Qt has finished re-homing windows off a removed output.
        def screen_removed(screen: QScreen) -> None:
            if screen is self._watched:
                self._watched = None  # Qt deletes it next; nothing to disconnect
            QTimer.singleShot(0, self._check)

        app.screenRemoved.connect(screen_removed)
        app.primaryScreenChanged.connect(self._check)
        self._warned = ""
        layout.changed.connect(self._layout_changed)
        if kwin is not None:
            kwin.changed.connect(self._look_around)

    def target(self) -> QScreen:
        for screen in QGuiApplication.screens():
            if screen.name() == self._wanted:
                return screen
        return QGuiApplication.primaryScreen()

    def _check(self, *_args: object) -> None:
        self.screensChanged.emit()
        if self._shown and self._window.screen() is not self.target():
            self.place()

    def place(self) -> None:
        screen = self.target()
        window = self._window
        if self._shown:
            # A layer surface binds its output when it is mapped; remap to move.
            window.hide()
        self._shown = True
        window.setScreen(screen)
        self._watch(screen)
        if not self._floats:
            # Qt re-derives the output from the window position at show time, and
            # (0, 0) may belong to another monitor; start at the target's origin.
            window.setPosition(screen.geometry().topLeft())
        else:
            self._float()
        window.show()
        self.screensChanged.emit()

    def _layout_changed(self) -> None:
        self._float()
        warning = self._layout.overlap()
        if warning and warning != self._warned and self._shown and not self._floats:
            # Within a layer the last surface mapped is on top, and the panel being
            # overlapped may be newer. Map again, or it hides the warning about it.
            QTimer.singleShot(0, self.place)
        self._warned = warning

    def _watch(self, screen: QScreen) -> None:
        if self._watched is not screen:
            if self._watched is not None:
                self._watched.geometryChanged.disconnect(self._look_around)
                self._watched.availableGeometryChanged.disconnect(self._look_around)
            self._watched = screen
            screen.geometryChanged.connect(self._look_around)
            screen.availableGeometryChanged.connect(self._look_around)
        self._look_around()

    def _look_around(self, *_args: object) -> None:
        """Hand the layout the row the bar is on: its width and what else is docked there."""
        screen = self.target()
        if self._floats:
            # The area left by menu bars, taskbars and panels; nothing else is on that row.
            self._layout.set_row(screen.availableGeometry().width(), [])
            self._float()
            return
        found = self._kwin.docks if self._kwin is not None else ()
        geometry = screen.geometry()
        self._layout.set_row(geometry.width(), docks.spans(found, geometry, BAR_HEIGHT))

    @property
    def _floats(self) -> bool:
        return not (QGuiApplication.platformName() == "wayland" and use_layer_shell())

    def _float(self) -> None:
        """Without layer-shell the window itself goes where the layout says."""
        if not self._floats or not self._shown:
            return
        self._window.setPosition(floating(self._window.screen().availableGeometry(), self._window.width()))

    @Property(list, notify=screensChanged)  # pyright: ignore[reportArgumentType]
    def screens(self) -> list[dict[str, object]]:
        current = self._window.screen()
        return [
            {
                "name": s.name(),
                "label": f"{s.model() or s.name()}  ·  {s.name()}  ·  {s.size().width()}x{s.size().height()}",
                "current": s is current,
            }
            for s in QGuiApplication.screens()
        ]

    @Slot(str)
    def moveTo(self, name: str) -> None:
        self._wanted = name
        try:
            path = _state_file()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name + "\n")
        except OSError as e:
            print(f"talos-bar: cannot save the screen choice: {e}", file=sys.stderr)
        self.place()


def dock(window: QWindow, placement: Placement) -> None:
    placement._window = window  # pyright: ignore[reportPrivateUsage]
    if not (QGuiApplication.platformName() == "wayland" and use_layer_shell()):
        window.setFlags(
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
        )

        def width_changed(_width: int) -> None:
            placement._float()  # pyright: ignore[reportPrivateUsage]

        window.widthChanged.connect(width_changed)
    placement.place()
