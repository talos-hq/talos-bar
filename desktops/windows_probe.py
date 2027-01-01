"""Run the real bar on the native window system and report where it landed.

For hosts without a screenshot tool (Wine, a bare Windows or macOS shell):
    python desktops/windows_probe.py
Exits 1 if the bar leaves the work area or is off centre.
"""

from __future__ import annotations

import sys

from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication

from talos_bar import app, platform

failures: list[str] = []


def check() -> None:
    bar = next(w for w in QGuiApplication.topLevelWindows() if w.property("moreShown") is not None)
    frame, area = bar.geometry(), bar.screen().availableGeometry()
    left, right = frame.x() + platform.SHADOW_PAD, frame.x() + frame.width() - platform.SHADOW_PAD
    print(f"{sys.platform}/{QGuiApplication.platformName()}: screen {bar.screen().geometry()}")
    print(f"  work area {area}\n  strip {left}..{right} at y={frame.y()}, visible={bar.isVisible()}")
    if frame.y() != area.y():
        failures.append("not at the top of the work area")
    if left < area.x() or right > area.x() + area.width() + 1:
        failures.append("outside the work area")
    if abs((left + right) / 2 - (area.x() + area.width() / 2)) > 1:
        failures.append("not centred")
    print("  " + ("; ".join(failures) or "ok"))
    QGuiApplication.exit(bool(failures))


original = platform.dock


def dock(*args: object) -> None:
    original(*args)  # pyright: ignore[reportArgumentType]
    QTimer.singleShot(8000, check)


platform.dock = dock  # pyright: ignore[reportAttributeAccessIssue]
sys.exit(app.main([sys.argv[0]]))
