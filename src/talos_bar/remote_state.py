"""Thin schema-driven talos-bar-state/v1 SSE + ETag polling client and agenda projection (#77).

Consumes <remote.url>/stream (SSE `event: state`) and <remote.url>/state (ETag polling),
caches the latest valid state atomically in mode-600 ~/.cache/talos-bar/remote_state.v1.json,
and projects server-normalized items into the bar's Agenda view with local 1s countdown math.
"""

from __future__ import annotations

import contextlib
import http.client
import os
import random
import stat
import tempfile
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TypedDict, cast
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from talos_bar import _env
from talos_bar.protocol import (
    Actor,
    AgendaItem,
    ProtocolError,
    RemoteState,
    parse_state_json,
)
from talos_bar.remote_config import RemoteConfigStatus, read_remote_config

IDLE_TIMEOUT = 60.0
POLL_INTERVAL = 30.0
BACKOFF_BASE = 1.0
BACKOFF_MAX = 60.0
FOLLOWING_WINDOW = timedelta(hours=1)

StateListener = Callable[[RemoteState], None]


class ProjectedRow(TypedDict):
    title: str
    time: str
    start: float
    end: float
    all_day: bool
    status: str
    meeting: bool
    location: str
    url: str
    link_kind: str
    join_url: str
    details: str
    emails: list[str]
    phones: list[str]
    tomorrow: bool
    payment_label: str
    payment_state: str
    visit_status: str


class ProjectedAgenda(TypedDict):
    date: str
    events: list[ProjectedRow]
    done: list[ProjectedRow]
    tomorrow: list[ProjectedRow]
    next: ProjectedRow | None
    live: bool
    following: ProjectedRow | None
    next_label: str
    countdown: str
    next_hour_label: str
    free_label: str
    error: str


def default_cache_path() -> Path:
    base = _env.get_path(_env.EnvKey.XDG_CACHE_HOME, Path.home() / ".cache")
    return base / "talos-bar" / "remote_state.v1.json"


def _write_cache_600(path: Path, raw_json: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".state-", suffix=".tmp", dir=str(path.parent))
    try:
        os.chmod(tmp_name, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(raw_json)
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, path)
        os.chmod(path, 0o600)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def read_cached_state(path: Path | None = None) -> RemoteState | None:
    target = path or default_cache_path()
    try:
        st = target.stat()
    except OSError:
        return None
    if stat.S_IMODE(st.st_mode) & 0o077:
        return None
    try:
        raw = target.read_text(encoding="utf-8")
        return parse_state_json(raw)
    except (OSError, ProtocolError):
        return None


def _parse_iso(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def format_hm(dt: datetime) -> str:
    return f"{dt:%I:%M %p}".lstrip("0")


def format_countdown(seconds: float) -> str:
    mins = max(0, round(seconds / 60.0))
    if mins < 60:
        return f"in {mins} min"
    hours, rem = divmod(mins, 60)
    return f"in {hours}h {rem:02d}m"


def _primary_payment(item: AgendaItem) -> tuple[str, str]:
    if not item.badges:
        return "", ""
    # Combine badge texts cleanly (e.g. "Reservation $Paid · Direct $100 pending")
    pay_badges = [b for b in item.badges if b.text != item.visit_status]
    if not pay_badges:
        return "", ""
    label = " · ".join(b.text for b in pay_badges)
    tones = {b.normalized_tone for b in pay_badges}
    if "unpaid" in tones or "error" in tones:
        return label, "unpaid"
    if "paid" in tones:
        return label, "paid"
    return label, "other"


def project_item(
    item: AgendaItem,
    now_utc: datetime,
    actor_tz: ZoneInfo,
    *,
    is_tomorrow: bool,
) -> ProjectedRow:
    start_dt = _parse_iso(item.start_utc)
    end_dt = _parse_iso(item.end_utc)
    if item.all_day:
        status = "all-day"
        time_str = "All day"
    else:
        if end_dt <= now_utc:
            status = "past"
        elif start_dt <= now_utc < end_dt:
            status = "current"
        else:
            status = "upcoming"
        local_s = start_dt.astimezone(actor_tz)
        local_e = end_dt.astimezone(actor_tz)
        time_str = f"{format_hm(local_s)} - {format_hm(local_e)}"
    pay_label, pay_state = _primary_payment(item)
    return {
        "title": item.title,
        "time": time_str,
        "start": start_dt.timestamp(),
        "end": end_dt.timestamp(),
        "all_day": item.all_day,
        "status": status,
        "meeting": item.meeting,
        "location": item.location,
        "url": item.url or item.web_join_url,
        "link_kind": item.link_kind,
        "join_url": item.join_url,
        "details": item.details,
        "emails": list(item.contacts.emails),
        "phones": list(item.contacts.phones),
        "tomorrow": is_tomorrow,
        "payment_label": pay_label,
        "payment_state": pay_state,
        "visit_status": item.visit_status,
    }


def _belongs_to_actor(item: AgendaItem, actor: Actor) -> bool:
    """Return True if a v1 agenda item belongs to the authenticated actor."""
    item_instructor = item.instructor_name.strip()
    if not item_instructor:
        return True
    actor_name = actor.display_name.strip()
    if not actor_name:
        return True
    return item_instructor.casefold() == actor_name.casefold()


def actor_zone(state: RemoteState) -> ZoneInfo:
    try:
        return ZoneInfo(state.actor.tz)
    except Exception:
        return ZoneInfo("America/Los_Angeles")


def project_agenda(state: RemoteState, now_utc: datetime | None = None) -> ProjectedAgenda:
    """Project a server-normalized RemoteState into bar-ready Agenda with local countdowns."""
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    actor_tz = actor_zone(state)
    local_now = now.astimezone(actor_tz)
    date_label = f"{local_now:%A, %b} {local_now.day}"

    events: list[ProjectedRow] = []
    done: list[ProjectedRow] = []
    for item in state.agenda.events:
        if not _belongs_to_actor(item, state.actor):
            continue
        row = project_item(item, now, actor_tz, is_tomorrow=False)
        if row["status"] == "past":
            done.append(row)
        else:
            events.append(row)

    tomorrow = [
        project_item(item, now, actor_tz, is_tomorrow=True)
        for item in state.agenda.tomorrow
        if _belongs_to_actor(item, state.actor)
    ]

    meetings = [r for r in events if r["meeting"] and not r["all_day"]]
    current = next((r for r in meetings if r["status"] == "current"), None)
    upcoming = [r for r in meetings if r["status"] == "upcoming"]

    live = current is not None
    nxt = current if current is not None else (upcoming[0] if upcoming else None)
    following: ProjectedRow | None = None
    if current is not None:
        cutoff = current["end"] + FOLLOWING_WINDOW.total_seconds()
        following = next((r for r in upcoming if r["start"] <= cutoff), None)

    countdown = ""
    free_label = ""
    next_hour_label = ""
    if current is not None:
        if following is not None:
            f_start = datetime.fromtimestamp(following["start"], tz=actor_tz)
            next_hour_label = f"Next 1h: booked at {format_hm(f_start)}"
        else:
            next_hour_label = "Next 1h: free"
    elif nxt is not None:
        gap = nxt["start"] - now.timestamp()
        countdown = format_countdown(gap)
        if gap >= 3600:
            free_label = "Nothing scheduled for 1 hour"
    else:
        free_label = "Nothing scheduled for the rest of the day"

    return {
        "date": date_label,
        "events": events,
        "done": done,
        "tomorrow": tomorrow,
        "next": nxt,
        "live": live,
        "following": following,
        "next_label": nxt["title"] if nxt else "",
        "countdown": countdown,
        "next_hour_label": next_hour_label,
        "free_label": free_label,
        "error": state.agenda.source_detail if state.agenda.source_status == "offline" else "",
    }


class RemoteStateClient:
    """Background SSE + ETag polling client for /api/bar/v1/{stream,state}."""

    def __init__(
        self,
        *,
        config_dir_override: Path | None = None,
        cache_path_override: Path | None = None,
    ) -> None:
        self._config_dir = config_dir_override
        self._cache_path = cache_path_override or default_cache_path()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._listeners: dict[str, StateListener] = {}
        self._latest: RemoteState | None = read_cached_state(self._cache_path)
        self._etag: str = ""
        self._last_event_id: str = self._latest.version if self._latest else ""
        self._status: tuple[str, str] = ("offline", "connecting")
        self._upgrade_required_http: bool = False

    def add_listener(self, name: str, fn: StateListener) -> None:
        with self._lock:
            self._listeners[name] = fn

    def latest_state(self) -> RemoteState | None:
        with self._lock:
            return self._latest

    def status(self) -> tuple[str, str]:
        with self._lock:
            return self._status

    def upgrade_required_http(self) -> bool:
        with self._lock:
            return self._upgrade_required_http

    def _set_status(self, state: str, reason: str = "") -> None:
        with self._lock:
            self._status = (state, reason)

    def _accept_json(self, raw_json: str, event_id: str = "") -> bool:
        try:
            parsed = parse_state_json(raw_json)
        except ProtocolError as err:
            self._set_status("offline", f"invalid v1 state: {err}")
            return False
        with contextlib.suppress(OSError):
            _write_cache_600(self._cache_path, raw_json)
        with self._lock:
            self._latest = parsed
            self._last_event_id = event_id or parsed.version
            self._status = ("online", "")
            self._upgrade_required_http = False
            listeners = list(self._listeners.values())
        for fn in listeners:
            with contextlib.suppress(Exception):
                fn(parsed)
        return True

    def _resolve(self) -> RemoteConfigStatus:
        return read_remote_config(config_dir_override=self._config_dir)

    def poll_once(self, *, timeout: float = 15.0) -> bool:
        cfg = self._resolve()
        if cfg.error:
            self._set_status("offline", cfg.error)
            return False
        if not cfg.configured:
            self._set_status("disabled", "not configured")
            return False
        headers = {
            "Authorization": f"Bearer {cfg.api_key}",
            "Accept": "application/json",
            "User-Agent": "talos-bar/v1",
        }
        with self._lock:
            if self._etag:
                headers["If-None-Match"] = self._etag
        req = urllib.request.Request(f"{cfg.url.rstrip('/')}/state", headers=headers)
        try:
            resp = cast("http.client.HTTPResponse", urllib.request.urlopen(req, timeout=timeout))
            with resp:
                etag = resp.headers.get("ETag", "") or ""
                if etag:
                    with self._lock:
                        self._etag = etag
                body = resp.read().decode("utf-8")
                return self._accept_json(body)
        except urllib.error.HTTPError as err:
            code = err.code
            err.close()
            if code == 304:
                self._set_status("online", "")
                return True
            if code == 401:
                self._set_status("offline", "HTTP 401 Unauthorized (check remote_key)")
                return False
            if code == 426:
                with self._lock:
                    self._upgrade_required_http = True
                self._set_status("offline", "HTTP 426 Upgrade Required (update Talos Bar)")
                return False
            self._set_status("offline", f"HTTP {code}")
            return False
        except (urllib.error.URLError, OSError):
            self._set_status("offline", "server unreachable")
            return False

    def _stream_once(self) -> bool:
        cfg = self._resolve()
        if cfg.error:
            self._set_status("offline", cfg.error)
            return False
        if not cfg.configured:
            self._set_status("disabled", "not configured")
            return False
        parsed_url = urlparse(f"{cfg.url.rstrip('/')}/stream")
        host = parsed_url.hostname or ""
        port = parsed_url.port or (443 if parsed_url.scheme == "https" else 80)
        path = parsed_url.path or "/api/bar/v1/stream"
        conn: http.client.HTTPConnection
        if parsed_url.scheme == "https":
            conn = http.client.HTTPSConnection(host, port, timeout=IDLE_TIMEOUT)
        else:
            conn = http.client.HTTPConnection(host, port, timeout=IDLE_TIMEOUT)
        headers = {
            "Authorization": f"Bearer {cfg.api_key}",
            "Accept": "text/event-stream",
            "User-Agent": "talos-bar/v1",
        }
        with self._lock:
            if self._last_event_id:
                headers["Last-Event-ID"] = self._last_event_id
        try:
            conn.request("GET", path, headers=headers)
            resp = conn.getresponse()
            if resp.status == 401:
                self._set_status("offline", "HTTP 401 Unauthorized (check remote_key)")
                return False
            if resp.status == 426:
                with self._lock:
                    self._upgrade_required_http = True
                self._set_status("offline", "HTTP 426 Upgrade Required (update Talos Bar)")
                return False
            if resp.status != 200:
                self._set_status("offline", f"stream HTTP {resp.status}")
                return False

            ev_type = ""
            ev_id = ""
            data_lines: list[str] = []
            while not self._stop.is_set():
                raw_line = resp.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                if not line:
                    if data_lines and ev_type in ("state", "message", ""):
                        self._accept_json("\n".join(data_lines), ev_id)
                    ev_type = ""
                    ev_id = ""
                    data_lines = []
                    continue
                if line.startswith(":"):
                    self._set_status("online", "")
                    continue
                field_name, _, field_val = line.partition(":")
                val = field_val.removeprefix(" ")
                if field_name == "event":
                    ev_type = val
                elif field_name == "id":
                    ev_id = val
                elif field_name == "data":
                    data_lines.append(val)
            return True
        except (OSError, http.client.HTTPException):
            self._set_status("offline", "stream disconnected")
            return False
        finally:
            with contextlib.suppress(Exception):
                conn.close()

    def _run_loop(self) -> None:
        backoff = BACKOFF_BASE
        while not self._stop.is_set():
            ok = self._stream_once()
            if self._stop.is_set():
                return
            if ok:
                backoff = BACKOFF_BASE
            else:
                self.poll_once()
                wait = min(BACKOFF_MAX, backoff) + random.uniform(0.0, 0.5)
                self._stop.wait(wait)
                backoff = min(BACKOFF_MAX, backoff * 2.0)

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run_loop, name="talos-bar-remote-v1", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(timeout=2.0)


_GLOBAL_LOCK = threading.Lock()
_global_client: RemoteStateClient | None = None


def get_client() -> RemoteStateClient:
    global _global_client
    with _GLOBAL_LOCK:
        if _global_client is None:
            _global_client = RemoteStateClient()
        return _global_client


def ensure_started(listener_name: str, listener: StateListener) -> RemoteStateClient:
    client = get_client()
    client.add_listener(listener_name, listener)
    if read_remote_config().configured:
        client.start()
    return client


def current_state() -> RemoteState | None:
    return get_client().latest_state()


def status() -> tuple[str, str]:
    return get_client().status()
