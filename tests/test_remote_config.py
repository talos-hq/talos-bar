"""RED -> GREEN tests for #78: single #-fragment connection URL, mode-600 key storage, and Export/Import."""

from __future__ import annotations

import json
import os
import stat
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import cast

import pytest

from talos_bar.remote_config import (
    RemoteConfigError,
    build_connection_url,
    export_connection_url,
    mask_connection_url,
    parse_connection_url,
    read_remote_config,
    save_connection_url,
)

SAMPLE_KEY = "aaron_scoped_secret_key_0123456789abcdef012345"
FIXTURES_DIR = Path(__file__).resolve().parent.parent / "protocol" / "fixtures"


def test_parse_fragment_connection_urls_and_reject_insecure_or_query_keys() -> None:
    p1 = parse_connection_url(f"https://www.zachvorhies.com/api/bar/v1#{SAMPLE_KEY}")
    assert p1.base_url == "https://www.zachvorhies.com/api/bar/v1"
    assert p1.api_key == SAMPLE_KEY

    p2 = parse_connection_url(f"https://www.zachvorhies.com/api/bar/v1/state#key={SAMPLE_KEY}")
    assert p2.base_url == "https://www.zachvorhies.com/api/bar/v1"
    assert p2.api_key == SAMPLE_KEY

    p3 = parse_connection_url(
        f"talosbar://connect?url=https%3A%2F%2Fwww.zachvorhies.com%2Fapi%2Fbar%2Fv1#key={SAMPLE_KEY}"
    )
    assert p3.base_url == "https://www.zachvorhies.com/api/bar/v1"
    assert p3.api_key == SAMPLE_KEY

    # Non-localhost http:// is refused.
    with pytest.raises(RemoteConfigError, match="https://"):
        parse_connection_url(f"http://www.zachvorhies.com/api/bar/v1#{SAMPLE_KEY}")

    # Localhost http:// is allowed for local tests/dev.
    p_local = parse_connection_url(f"http://127.0.0.1:8080/api/bar/v1#{SAMPLE_KEY}")
    assert p_local.base_url == "http://127.0.0.1:8080/api/bar/v1"

    # Query-string API keys are strictly forbidden so secrets never hit proxy logs.
    with pytest.raises(RemoteConfigError, match="fragment"):
        parse_connection_url(f"https://www.zachvorhies.com/api/bar/v1?key={SAMPLE_KEY}")
    with pytest.raises(RemoteConfigError, match="fragment"):
        parse_connection_url(f"https://www.zachvorhies.com/api/bar/v1?api_key={SAMPLE_KEY}")


def test_mask_and_build_connection_url() -> None:
    url = build_connection_url("https://www.zachvorhies.com/api/bar/v1/", SAMPLE_KEY)
    assert url == f"https://www.zachvorhies.com/api/bar/v1#{SAMPLE_KEY}"
    masked = mask_connection_url("https://www.zachvorhies.com/api/bar/v1", SAMPLE_KEY)
    assert SAMPLE_KEY not in masked
    assert masked.endswith(SAMPLE_KEY[-4:])


def test_save_preserves_existing_config_sets_0600_and_never_writes_key_to_toml(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    cfg.write_text('[clock]\nseconds = true\n\n[bar]\nwidth = "fit"\n', encoding="utf-8")

    save_connection_url(
        f"https://www.zachvorhies.com/api/bar/v1#{SAMPLE_KEY}",
        config_dir_override=tmp_path,
        verify=False,
    )
    toml_text = cfg.read_text(encoding="utf-8")
    assert "seconds = true" in toml_text
    assert 'width = "fit"' in toml_text
    assert 'url = "https://www.zachvorhies.com/api/bar/v1"' in toml_text
    assert SAMPLE_KEY not in toml_text

    key_path = tmp_path / "remote_key"
    assert key_path.read_text(encoding="utf-8").strip() == SAMPLE_KEY
    assert stat.S_IMODE(key_path.stat().st_mode) == 0o600


def test_multi_computer_export_import_round_trip_with_live_mock_server(tmp_path: Path) -> None:
    fixture_bytes = (FIXTURES_DIR / "instructor_aaron_split_billing.json").read_bytes()
    seen_paths: list[str] = []
    seen_auth: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen_paths.append(self.path)
            auth = self.headers.get("Authorization", "")
            seen_auth.append(auth)
            if auth != f"Bearer {SAMPLE_KEY}" or self.path != "/api/bar/v1/state":
                self.send_response(401)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(fixture_bytes)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        machine_a = tmp_path / "machine_a"
        machine_b = tmp_path / "machine_b"
        base = f"http://127.0.0.1:{port}/api/bar/v1"
        res_a = save_connection_url(
            f"{base}#{SAMPLE_KEY}",
            config_dir_override=machine_a,
            verify=True,
        )
        assert res_a.actor_name == "Aaron Armstrong"
        assert res_a.actor_role == "instructor"

        exported = export_connection_url(config_dir_override=machine_a)
        assert exported == f"{base}#{SAMPLE_KEY}"

        res_b = save_connection_url(
            exported,
            config_dir_override=machine_b,
            verify=True,
        )
        assert res_b.actor_name == "Aaron Armstrong"
        assert res_b.state is not None
        assert res_b.state.actor.accent_color == "#7c3aed"
        # Key was NEVER sent in HTTP path/query; strictly Authorization: Bearer.
        assert all(SAMPLE_KEY not in p for p in seen_paths)
        assert seen_auth == [f"Bearer {SAMPLE_KEY}", f"Bearer {SAMPLE_KEY}"]
    finally:
        server.shutdown()
        server.server_close()


def test_open_permissions_surface_explicit_diagnostic_and_legacy_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TALOS_BAR_REMOTE_URL", raising=False)
    monkeypatch.delenv("TALOS_BAR_REMOTE_KEY", raising=False)
    monkeypatch.delenv("TALOS_BAR_BOOKINGS_URL", raising=False)
    monkeypatch.delenv("TALOS_BAR_BOOKINGS_KEY", raising=False)

    bad_key = tmp_path / "remote_key"
    bad_key.write_text(SAMPLE_KEY + "\n", encoding="utf-8")
    os.chmod(bad_key, 0o644)
    status_bad = read_remote_config(config_dir_override=tmp_path)
    assert status_bad.api_key == ""
    assert "chmod 600" in status_bad.error

    bad_key.unlink()
    legacy = tmp_path / "bookings_key"
    legacy.write_text(SAMPLE_KEY + "\n", encoding="utf-8")
    os.chmod(legacy, 0o600)
    status_legacy = read_remote_config(config_dir_override=tmp_path)
    assert status_legacy.api_key == SAMPLE_KEY
    assert status_legacy.key_source == "bookings_key"
    assert status_legacy.error == ""
    assert json.loads(json.dumps({"ok": True})) == cast("object", {"ok": True})
