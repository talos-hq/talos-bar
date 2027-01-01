"""Plasma's panels, as KWin sees them: loads kwin_docks.js and receives its reports.

Imported only on KDE, because not every platform's PySide6 ships QtDBus.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import cast

from PySide6.QtCore import ClassInfo, QObject, Signal, Slot
from PySide6.QtDBus import QDBusConnection, QDBusInterface, QDBusMessage, QDBusServiceWatcher

from talos_bar.platform.docks import Dock, parse_docks

SERVICE = "com.taloshq.TalosBar"
PLUGIN = "talos-bar-docks"
SCRIPT = Path(__file__).parent / "kwin_docks.js"
TIMEOUT_MS = 2000  # a hung KWin must not hold up the bar


@ClassInfo({"D-Bus Interface": "com.taloshq.TalosBar.Docks"})  # pyright: ignore[reportCallIssue, reportUntypedClassDecorator]
class KWinDocks(QObject):
    """Keeps ``docks`` current, across KWin restarts too (the last ones stand meanwhile)."""

    changed = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.docks: tuple[Dock, ...] = ()
        self._complained = False
        self._bus = QDBusConnection.sessionBus()
        self._watcher = QDBusServiceWatcher(
            "org.kde.KWin", self._bus, QDBusServiceWatcher.WatchModeFlag.WatchForOwnerChange, self
        )

    def start(self) -> None:
        if not self._bus.isConnected():
            self._complain("no session bus")
            return
        options = QDBusConnection.RegisterOption.ExportAllSlots
        if not self._bus.registerService(SERVICE) or not self._bus.registerObject("/Docks", self, options):
            self._complain("another talos-bar owns the D-Bus name")
            return
        self._watcher.serviceRegistered.connect(self._load)
        interface = self._bus.interface()
        if interface.isServiceRegistered("org.kde.KWin").value():
            self._load()

    def _scripting(self) -> QDBusInterface:
        scripting = QDBusInterface("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", self._bus)
        scripting.setTimeout(TIMEOUT_MS)
        return scripting

    def stop(self) -> None:
        """Unload the script on a clean exit. A killed bar leaves it; the next start replaces it."""
        scripting = self._scripting()
        scripting.call("unloadScript", PLUGIN)

    @Slot(str)
    def _load(self, _service: str = "") -> None:
        scripting = self._scripting()
        # A bar that was killed leaves its script loaded, and KWin refuses a second copy.
        scripting.call("unloadScript", PLUGIN)
        reply = scripting.call("loadScript", str(SCRIPT), PLUGIN)
        arguments = cast("list[object]", reply.arguments())
        number = arguments[0] if arguments else -1
        if reply.type() == QDBusMessage.MessageType.ErrorMessage or not isinstance(number, int) or number < 0:
            self._complain(f"KWin did not load the script: {reply.errorMessage() or number}")
            return
        # Not /Scripting/Script<number>.run: KWin numbers a script by how many are loaded, so
        # after an unload two share a number and that runs the other one. This runs every
        # script that is not running yet, as KWin itself does at startup.
        scripting.asyncCall("start")

    @Slot(str)
    def update(self, payload: str) -> None:
        try:
            docks = parse_docks(payload)
        except (ValueError, RecursionError) as exc:
            self._complain(str(exc))
            return
        if docks != self.docks:
            self.docks = docks
            self.changed.emit()

    def _complain(self, why: str) -> None:
        if not self._complained:
            self._complained = True
            print(f"talos-bar: cannot see other panels, staying put: {why}", file=sys.stderr)
