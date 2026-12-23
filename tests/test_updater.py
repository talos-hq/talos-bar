"""RED -> GREEN tests for #79: schema-version mismatch warning and settings-preserving self-update."""

from __future__ import annotations

import hashlib
import os
import stat
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from talos_bar.protocol import parse_state_json
from talos_bar.remote_config import save_connection_url
from talos_bar.updater import (
    UpdateError,
    evaluate_update,
    is_allowlisted_release_url,
    is_externally_managed,
    perform_self_update,
)

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "protocol" / "fixtures"
SAMPLE_KEY = "aaron_scoped_secret_key_0123456789abcdef012345"


def test_evaluate_update_triggers_warning_on_major_bump_min_version_and_http_426() -> None:
    upgrade_state = parse_state_json(
        (FIXTURES_DIR / "client_upgrade_required.json").read_text(encoding="utf-8")
    )
    banner = evaluate_update(upgrade_state, current_version="0.1.0")
    assert banner.show_warning is True
    assert banner.required is True
    assert banner.recommended_version == "0.5.2"
    assert "Update Talos Bar" in banner.chip_label

    # Compatible client sees no required warning
    ok_state = parse_state_json((FIXTURES_DIR / "owner_full.json").read_text(encoding="utf-8"))
    ok_banner = evaluate_update(ok_state, current_version="0.1.0")
    assert ok_banner.show_warning is False
    assert ok_banner.required is False

    # HTTP 426 always triggers required upgrade warning even without a state body
    b426 = evaluate_update(None, current_version="0.1.0", http_426=True)
    assert b426.show_warning is True
    assert b426.required is True


def test_allowlist_and_nix_detection() -> None:
    assert is_allowlisted_release_url(
        "https://github.com/talos-hq/talos-bar/releases/download/v0.5.2/talos-bar-linux"
    )
    assert not is_allowlisted_release_url("http://github.com/talos-hq/talos-bar/releases/download/v0.5.2/x")
    assert not is_allowlisted_release_url("https://evil.example.com/talos-bar")
    assert not is_allowlisted_release_url("https://github.com/other/repo/releases/download/v1/x")
    assert is_externally_managed(Path("/nix/store/abc123-talos-bar/bin/talos-bar")) is True


def test_self_update_verifies_sha256_swaps_atomically_and_preserves_settings_byte_for_byte(
    tmp_path: Path,
) -> None:
    cfg_dir = tmp_path / "config"
    save_connection_url(
        f"https://www.zachvorhies.com/api/bar/v1#{SAMPLE_KEY}",
        config_dir_override=cfg_dir,
        verify=False,
    )
    orig_toml = (cfg_dir / "config.toml").read_bytes()
    orig_key = (cfg_dir / "remote_key").read_bytes()

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    target = bin_dir / "talos-bar"
    old_script = b"#!/bin/sh\necho 'talos-bar 0.1.0'\n"
    new_script = b"#!/bin/sh\necho 'talos-bar 0.5.2'\n"
    target.write_bytes(old_script)
    os.chmod(target, 0o755)
    expected_sha = hashlib.sha256(new_script).hexdigest()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/releases/talos-bar-0.5.2":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(new_script)
                return
            self.send_response(404)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{port}/releases/talos-bar-0.5.2"

        # 1. Untrusted URL rejected (when allow_localhost=False)
        with pytest.raises(UpdateError, match="allowlist"):
            perform_self_update(
                target_binary=target,
                download_url=url,
                expected_sha256=expected_sha,
                allow_localhost=False,
            )
        assert target.read_bytes() == old_script

        # 2. Bad checksum fails closed and leaves existing binary untouched
        with pytest.raises(UpdateError, match="SHA-256"):
            perform_self_update(
                target_binary=target,
                download_url=url,
                expected_sha256="0" * 64,
                allow_localhost=True,
            )
        assert target.read_bytes() == old_script

        # 3. Valid download swaps atomically, creates backup, and preserves ALL settings byte-for-byte
        res = perform_self_update(
            target_binary=target,
            download_url=url,
            expected_sha256=expected_sha,
            smoke_args=("--version",),
            allow_localhost=True,
        )
        assert res.sha256 == expected_sha
        assert target.read_bytes() == new_script
        assert (bin_dir / "talos-bar.prev").read_bytes() == old_script
        assert (cfg_dir / "config.toml").read_bytes() == orig_toml
        assert (cfg_dir / "remote_key").read_bytes() == orig_key
        assert stat.S_IMODE((cfg_dir / "remote_key").stat().st_mode) == 0o600
    finally:
        server.shutdown()
        server.server_close()
