"""How the dock reporter is loaded into KWin."""

from __future__ import annotations

import sys

import pytest

if sys.platform != "linux":
    pytest.skip("KWin runs on Linux", allow_module_level=True)

from PySide6.QtDBus import QDBusMessage

from talos_bar.platform import kwin_docks


def test_the_script_is_started_without_its_number(monkeypatch: pytest.MonkeyPatch) -> None:
    """KWin gives two scripts the same number once an earlier one is gone, and running
    /Scripting/Script<number> then starts the other one: the bar never hears of a panel."""
    calls: list[tuple[str, str]] = []

    class Reply:
        def type(self) -> QDBusMessage.MessageType:
            return QDBusMessage.MessageType.ReplyMessage

        def arguments(self) -> list[object]:
            return [7]

    class Interface:
        def __init__(self, _service: str, path: str, *_rest: object) -> None:
            self.path = path

        def setTimeout(self, _ms: int) -> None: ...

        def call(self, method: str, *_args: object) -> Reply:
            calls.append((self.path, method))
            return Reply()

        def asyncCall(self, method: str) -> None:
            calls.append((self.path, method))

    watcher = kwin_docks.KWinDocks()
    monkeypatch.setattr(kwin_docks, "QDBusInterface", Interface)
    watcher._load()  # pyright: ignore[reportPrivateUsage]
    assert calls == [("/Scripting", method) for method in ("unloadScript", "loadScript", "start")]
