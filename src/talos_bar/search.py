"""Search popup client: talks to talos-searchd over its local socket.

The daemon owns every OS touchpoint (hotkey, app catalog, launch) through kernal-api; this side
only draws. QLocalSocket speaks the same transport kernal-api's IPC binds: a Unix socket here,
a named pipe on Windows.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import cast

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot
from PySide6.QtNetwork import QLocalSocket

from talos_bar import _env


def endpoint() -> str:
    """Where talos-searchd listens by default (its `--print-endpoint`)."""
    if override := _env.get(_env.EnvKey.TALOS_SEARCHD_ENDPOINT):
        return override
    if sys.platform == "win32":
        return "talos-searchd"
    runtime = _env.get_non_empty(_env.EnvKey.XDG_RUNTIME_DIR, tempfile.gettempdir())
    return str(Path(runtime) / "talos-searchd.sock")


def completion(hits: list[dict[str, object]], index: int, text: str) -> str:
    """What Tab puts in the query box: the selected hit's `complete` text (a go/ link name), else
    the first hit that has one; "" when there is nothing new to complete to."""
    selected = [hits[index]] if 0 <= index < len(hits) else []
    for hit in selected + hits:
        complete = hit.get("complete")
        if isinstance(complete, str) and complete and complete != text.strip():
            return complete
    return ""


class _Line(QObject):
    """One socket carrying newline-delimited JSON, reconnecting when the daemon restarts."""

    message = Signal(dict)
    connected = Signal()

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self.sock = QLocalSocket(self)
        self.buf = b""
        self.sock.readyRead.connect(self._read)
        self.sock.connected.connect(self.connected)
        self.sock.disconnected.connect(self._retry)
        self.sock.errorOccurred.connect(self._retry)
        self.retry = QTimer(self, singleShot=True, interval=2000)
        self.retry.timeout.connect(self.open)

    def open(self) -> None:
        if self.sock.state() == QLocalSocket.LocalSocketState.UnconnectedState:
            self.sock.connectToServer(endpoint())

    def _retry(self, *_: object) -> None:
        if not self.retry.isActive():
            self.retry.start()

    def send(self, request: dict[str, object]) -> bool:
        if self.sock.state() != QLocalSocket.LocalSocketState.ConnectedState:
            self.open()
            return False
        self.sock.write(json.dumps(request).encode() + b"\n")
        return True

    def _read(self) -> None:
        self.buf += bytes(self.sock.readAll().data())
        *lines, self.buf = self.buf.split(b"\n")
        for line in lines:
            try:
                self.message.emit(cast("dict[str, object]", json.loads(line)))
            except ValueError:
                continue


class Search(QObject):
    """Exposed to QML as `search`: query text in, hits out, `show` when the hotkey fires.

    Dictation is push-to-talk: `dictate(True)` starts talos-vox recording, `dictate(False)` stops
    it and `dictated` later carries the transcript.
    """

    hitsChanged = Signal()
    show = Signal()
    onlineChanged = Signal()
    listeningChanged = Signal()
    dictated = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._hits: list[dict[str, object]] = []
        self._online = False
        self._listening = False
        self.requests = _Line(self)
        self.requests.message.connect(self._reply)
        self.requests.connected.connect(lambda: self._set_online(True))
        self.events = _Line(self)
        self.events.connected.connect(lambda: self.events.send({"op": "subscribe"}))
        self.events.message.connect(self._event)
        self.requests.open()
        self.events.open()

    def _set_online(self, online: bool) -> None:
        if online != self._online:
            self._online = online
            self.onlineChanged.emit()

    @Property(bool, notify=onlineChanged)  # pyright: ignore[reportArgumentType]
    def online(self) -> bool:
        return self._online

    @Property(bool, notify=listeningChanged)  # pyright: ignore[reportArgumentType]
    def listening(self) -> bool:
        return self._listening

    @Slot(bool)
    def dictate(self, on: bool) -> None:
        if on == self._listening:
            return
        if self.requests.send({"op": "dictate", "action": "start" if on else "stop"}):
            self._listening = on
            self.listeningChanged.emit()

    @Property("QVariantList", notify=hitsChanged)  # pyright: ignore[reportArgumentType]
    def hits(self) -> list[dict[str, object]]:
        return self._hits

    @Slot(str)
    def query(self, text: str) -> None:
        if not text.strip():
            self._hits = []
            self.hitsChanged.emit()
            return
        self.requests.send({"op": "query", "q": text})

    @Slot(int, str, result=str)
    def completion(self, index: int, text: str) -> str:
        return completion(self._hits, index, text)

    @Slot(str)
    def activate(self, hit_id: str) -> None:
        self.requests.send({"op": "activate", "id": hit_id})

    def _reply(self, msg: dict[str, object]) -> None:
        if "hits" in msg:
            self._hits = cast("list[dict[str, object]]", msg["hits"])
            self.hitsChanged.emit()

    def _event(self, msg: dict[str, object]) -> None:
        if msg.get("event") == "show":
            self.show.emit()
        elif msg.get("event") == "dictation":
            self.dictated.emit(cast("str", msg.get("text", "")))
