"""RED -> GREEN tests for #77: thin schema-driven v1 state + SSE client and agenda projection."""

from __future__ import annotations

import json
import os
import stat
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import cast

from talos_bar.protocol import parse_state_json
from talos_bar.remote_config import save_connection_url
from talos_bar.remote_state import (
    RemoteStateClient,
    project_agenda,
    read_cached_state,
)

SAMPLE_KEY = "aaron_scoped_secret_key_0123456789abcdef012345"
FIXTURES_DIR = Path(__file__).resolve().parent.parent / "protocol" / "fixtures"


def test_project_agenda_computes_live_countdown_and_preserves_split_badges() -> None:
    state = parse_state_json(
        (FIXTURES_DIR / "instructor_aaron_split_billing.json").read_text(encoding="utf-8")
    )
    # 18:30Z -> 30 minutes before Aaron's 19:00Z session
    now = datetime(2026, 12, 23, 18, 30, tzinfo=timezone.utc)
    agenda = project_agenda(state, now)
    assert agenda["live"] is False
    assert agenda["next"] is not None
    assert agenda["next"]["title"] == "AI Bootcamp with Aaron — Bob Chen"
    assert agenda["next"]["join_url"].startswith("zoommtg://")
    assert "30" in agenda["countdown"]
    assert "Reservation $Paid" in agenda["next"]["payment_label"]
    assert agenda["next"]["visit_status"] == "New"

    # During the session (19:15Z) -> live is True
    during = datetime(2026, 12, 23, 19, 15, tzinfo=timezone.utc)
    live_agenda = project_agenda(state, during)
    assert live_agenda["live"] is True
    assert live_agenda["next"] is not None
    assert live_agenda["next"]["status"] == "current"


def test_sse_stream_pushes_v1_state_writes_mode_600_cache_and_handles_future_fields(tmp_path: Path) -> None:
    first_payload = json.dumps(
        cast("object", json.loads((FIXTURES_DIR / "instructor_aaron_split_billing.json").read_text())),
        separators=(",", ":"),
    ).encode("utf-8")
    second_payload = json.dumps(
        cast("object", json.loads((FIXTURES_DIR / "future_additive_fields.json").read_text())),
        separators=(",", ":"),
    ).encode("utf-8")
    push_second = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.headers.get("Authorization") != f"Bearer {SAMPLE_KEY}":
                self.send_response(401)
                self.end_headers()
                return
            if self.path == "/api/bar/v1/stream":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b"event: state\nid: v1-a\ndata: " + first_payload + b"\n\n")
                self.wfile.flush()
                if push_second.wait(timeout=3.0):
                    self.wfile.write(b"event: state\nid: v1-b\ndata: " + second_payload + b"\n\n")
                    self.wfile.flush()
                return
            if self.path == "/api/bar/v1/state":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("ETag", '"v1-a"')
                self.end_headers()
                self.wfile.write(first_payload)
                return
            self.send_response(404)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    cfg_dir = tmp_path / "cfg"
    cache_file = tmp_path / "cache" / "remote_state.v1.json"
    received: list[str] = []
    got_first = threading.Event()
    got_second = threading.Event()

    def _on_state(st: object) -> None:
        from talos_bar.protocol import RemoteState

        assert isinstance(st, RemoteState)
        received.append(st.version)
        if len(received) == 1:
            got_first.set()
        elif len(received) >= 2:
            got_second.set()

    try:
        save_connection_url(
            f"http://127.0.0.1:{port}/api/bar/v1#{SAMPLE_KEY}",
            config_dir_override=cfg_dir,
            verify=False,
        )
        client = RemoteStateClient(
            config_dir_override=cfg_dir,
            cache_path_override=cache_file,
        )
        client.add_listener("test", _on_state)
        client.start()
        try:
            assert got_first.wait(timeout=3.0), "did not receive initial SSE state"
            assert client.status()[0] == "online"
            assert cache_file.exists()
            assert stat.S_IMODE(cache_file.stat().st_mode) == 0o600
            cached = read_cached_state(cache_file)
            assert cached is not None
            assert cached.actor.slug == "aaron-armstrong"

            push_second.set()
            assert got_second.wait(timeout=3.0), "did not receive pushed SSE update"
            cached2 = read_cached_state(cache_file)
            assert cached2 is not None
            assert cached2.schema_version == "1.2"
        finally:
            client.stop()
    finally:
        server.shutdown()
        server.server_close()


def test_offline_401_keeps_cached_state_and_reports_unauthorized(tmp_path: Path) -> None:
    payload = (FIXTURES_DIR / "instructor_aaron_split_billing.json").read_bytes()
    cache_file = tmp_path / "remote_state.v1.json"
    cache_file.write_bytes(payload)
    os.chmod(cache_file, 0o600)

    class RejectHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(401)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), RejectHandler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()
    cfg_dir = tmp_path / "cfg"
    try:
        save_connection_url(
            f"http://127.0.0.1:{port}/api/bar/v1#{SAMPLE_KEY}",
            config_dir_override=cfg_dir,
            verify=False,
        )
        client = RemoteStateClient(
            config_dir_override=cfg_dir,
            cache_path_override=cache_file,
        )
        assert client.poll_once() is False
        state, reason = client.status()
        assert state == "offline"
        assert "unauthorized" in reason.lower() or "401" in reason
        assert SAMPLE_KEY not in reason
        # Cached last-good meetings stay available despite 401/offline.
        cached = client.latest_state()
        assert cached is not None
        assert cached.actor.slug == "aaron-armstrong"
        time.sleep(0.01)
    finally:
        server.shutdown()
        server.server_close()


def _make_v1_item(
    *,
    item_id: str,
    title: str,
    start_utc: str,
    end_utc: str,
    instructor_name: str,
    source: str = "booking",
) -> dict[str, object]:
    return {
        "id": item_id,
        "source": source,
        "title": title,
        "start_utc": start_utc,
        "end_utc": end_utc,
        "all_day": False,
        "meeting": True,
        "opaque": True,
        "location": "",
        "url": "",
        "link_kind": "Zoom" if source != "calendar" else "",
        "join_url": "",
        "web_join_url": "",
        "details": "",
        "contacts": {"emails": [], "phones": []},
        "badges": [],
        "visit_status": "",
        "instructor_name": instructor_name,
        "booking_id": None if source == "calendar" else 900,
        "session_block": None,
    }


def test_project_agenda_owner_drops_leaked_instructor_items() -> None:
    raw = cast(
        "dict[str, object]",
        json.loads((FIXTURES_DIR / "owner_full.json").read_text(encoding="utf-8")),
    )
    agenda_doc = cast("dict[str, object]", raw["agenda"])
    events_list = list(cast("list[object]", agenda_doc["events"]))
    # Insert an earlier leaked Aaron booking that would otherwise hijack `next` and countdown.
    events_list.insert(
        0,
        _make_v1_item(
            item_id="booking:999",
            title="AI Bootcamp with Aaron — Leaked Client",
            start_utc="2026-12-23T17:30:00Z",
            end_utc="2026-12-23T18:00:00Z",
            instructor_name="Aaron Armstrong",
        ),
    )
    agenda_doc["events"] = events_list
    agenda_doc["tomorrow"] = [
        _make_v1_item(
            item_id="booking:1001",
            title="AI Bootcamp with Aaron — Tomorrow Leak",
            start_utc="2026-12-24T17:00:00Z",
            end_utc="2026-12-24T18:00:00Z",
            instructor_name="Aaron Armstrong",
        ),
        _make_v1_item(
            item_id="booking:1002",
            title="AI Bootcamp — Zach Tomorrow",
            start_utc="2026-12-24T19:00:00Z",
            end_utc="2026-12-24T20:00:00Z",
            instructor_name="Zach Vorhies",
        ),
        _make_v1_item(
            item_id="gcal:tom_1",
            title="Personal Errand",
            start_utc="2026-12-24T21:00:00Z",
            end_utc="2026-12-24T22:00:00Z",
            instructor_name="",
            source="calendar",
        ),
    ]

    state = parse_state_json(json.dumps(raw))
    now = datetime(2026, 12, 23, 17, 15, tzinfo=timezone.utc)
    agenda = project_agenda(state, now)

    assert [r["title"] for r in agenda["events"]] == [
        "AI Bootcamp — Alice Rivera",
        "Dentist Appointment",
    ]
    assert agenda["done"] == []
    assert [r["title"] for r in agenda["tomorrow"]] == [
        "AI Bootcamp — Zach Tomorrow",
        "Personal Errand",
    ]
    assert agenda["next"] is not None
    assert agenda["next"]["title"] == "AI Bootcamp — Alice Rivera"
    assert agenda["live"] is False
    assert "45" in agenda["countdown"]


def test_project_agenda_instructor_drops_leaked_owner_and_other_instructor_items() -> None:
    raw = cast(
        "dict[str, object]",
        json.loads((FIXTURES_DIR / "instructor_aaron_split_billing.json").read_text(encoding="utf-8")),
    )
    agenda_doc = cast("dict[str, object]", raw["agenda"])
    events_list = list(cast("list[object]", agenda_doc["events"]))
    events_list.insert(
        0,
        _make_v1_item(
            item_id="booking:801",
            title="AI Bootcamp — Leaked Zach Client",
            start_utc="2026-12-23T18:45:00Z",
            end_utc="2026-12-23T19:00:00Z",
            instructor_name="Zach Vorhies",
        ),
    )
    events_list.append(
        _make_v1_item(
            item_id="booking:802",
            title="AI Bootcamp — Leaked Jane Client",
            start_utc="2026-12-23T20:00:00Z",
            end_utc="2026-12-23T21:00:00Z",
            instructor_name="Jane Doe",
        )
    )
    events_list.append(
        _make_v1_item(
            item_id="gcal:aaron_personal",
            title="Aaron Personal Block",
            start_utc="2026-12-23T21:00:00Z",
            end_utc="2026-12-23T22:00:00Z",
            instructor_name="",
            source="calendar",
        )
    )
    agenda_doc["events"] = events_list
    agenda_doc["tomorrow"] = [
        _make_v1_item(
            item_id="booking:803",
            title="Leaked Zach Tomorrow",
            start_utc="2026-12-24T17:00:00Z",
            end_utc="2026-12-24T18:00:00Z",
            instructor_name="Zach Vorhies",
        ),
        _make_v1_item(
            item_id="booking:804",
            title="Leaked Jane Tomorrow",
            start_utc="2026-12-24T18:00:00Z",
            end_utc="2026-12-24T19:00:00Z",
            instructor_name="Jane Doe",
        ),
        _make_v1_item(
            item_id="booking:805",
            title="Aaron Tomorrow Session",
            start_utc="2026-12-24T19:00:00Z",
            end_utc="2026-12-24T20:00:00Z",
            instructor_name=" aaron armstrong ",
        ),
    ]

    state = parse_state_json(json.dumps(raw))
    now = datetime(2026, 12, 23, 18, 30, tzinfo=timezone.utc)
    agenda = project_agenda(state, now)

    assert [r["title"] for r in agenda["events"]] == [
        "AI Bootcamp with Aaron — Bob Chen",
        "Aaron Personal Block",
    ]
    assert agenda["done"] == []
    assert [r["title"] for r in agenda["tomorrow"]] == ["Aaron Tomorrow Session"]
    assert agenda["next"] is not None
    assert agenda["next"]["title"] == "AI Bootcamp with Aaron — Bob Chen"
    assert agenda["live"] is False
    assert "30" in agenda["countdown"]
