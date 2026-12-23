"""Schema-mismatch warning detection and settings-preserving one-click self-updater (#79).

Strict invariants:
- Only allowlisted HTTPS release URLs are accepted (never untrusted hosts or plaintext HTTP).
- Downloaded binaries are verified against expected SHA-256 before replacing anything.
- Atomic swap preserves a `.prev` rollback backup and automatically restores it on smoke failure.
- User settings (`~/.config/talos-bar/config.toml`, `remote_key`, `bookings_key`) are NEVER modified.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import os
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from http.client import HTTPResponse
from pathlib import Path
from typing import cast
from urllib.parse import urlparse

from talos_bar.protocol import RemoteState, check_compatibility

CLIENT_VERSION = "0.1.0"
DEFAULT_RELEASE_URL = "https://github.com/talos-hq/talos-bar/releases/latest"
_ALLOWLISTED_HOSTS = frozenset(
    {
        "github.com",
        "objects.githubusercontent.com",
        "releases.githubusercontent.com",
    }
)
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_MAX_BINARY_BYTES = 200 * 1024 * 1024


class UpdateError(RuntimeError):
    """Raised when a self-update check or binary replacement fails safely."""


@dataclass(frozen=True, slots=True)
class UpdateBanner:
    show_warning: bool
    required: bool
    recommended_version: str
    chip_label: str
    reason: str
    release_url: str
    externally_managed: bool
    upgrade_hint: str


@dataclass(frozen=True, slots=True)
class UpdateResult:
    target_binary: Path
    backup_binary: Path
    sha256: str


def is_allowlisted_release_url(url: str, *, allow_localhost: bool = False) -> bool:
    """Verify release download URL points strictly to an allowlisted HTTPS origin."""
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if allow_localhost and scheme == "http" and host in _LOCAL_HOSTS:
        return True
    if scheme != "https" or host not in _ALLOWLISTED_HOSTS:
        return False
    if host == "github.com":
        return parsed.path.startswith("/talos-hq/talos-bar/releases/")
    return True


def is_externally_managed(binary_path: Path) -> bool:
    """True when the binary lives in a Nix store or read-only system directory."""
    resolved = str(binary_path)
    if resolved.startswith("/nix/store/"):
        return True
    parent = binary_path.parent
    return parent.exists() and not os.access(parent, os.W_OK)


def evaluate_update(
    state: RemoteState | None,
    *,
    current_version: str = CLIENT_VERSION,
    http_426: bool = False,
    binary_path: Path | None = None,
) -> UpdateBanner:
    """Determine whether the bar must warn the user and offer a one-click update."""
    managed = is_externally_managed(binary_path) if binary_path is not None else False
    hint = (
        "Managed by Nix/system package — update via: nix profile upgrade talos-bar"
        if managed
        else "Click Update Talos Bar to install the new binary (all settings & keys preserved)."
    )
    if http_426:
        return UpdateBanner(
            show_warning=True,
            required=True,
            recommended_version="",
            chip_label="Update Talos Bar",
            reason="Server schema requires a newer Talos Bar binary (HTTP 426).",
            release_url=DEFAULT_RELEASE_URL,
            externally_managed=managed,
            upgrade_hint=hint,
        )
    if state is None:
        return UpdateBanner(
            show_warning=False,
            required=False,
            recommended_version="",
            chip_label="",
            reason="",
            release_url=DEFAULT_RELEASE_URL,
            externally_managed=managed,
            upgrade_hint=hint,
        )
    compat = check_compatibility(state, current_client_version=current_version)
    rel = compat.release_url or DEFAULT_RELEASE_URL
    ver_suffix = f" (v{compat.recommended_version})" if compat.recommended_version else ""
    chip = f"Update Talos Bar{ver_suffix}" if compat.update_available else ""
    return UpdateBanner(
        show_warning=compat.update_required,
        required=compat.update_required,
        recommended_version=compat.recommended_version,
        chip_label=chip,
        reason=compat.reason,
        release_url=rel,
        externally_managed=managed,
        upgrade_hint=hint,
    )


def _smoke_check(binary: Path, smoke_args: tuple[str, ...]) -> None:
    if not smoke_args:
        return
    try:
        res = subprocess.run(
            [str(binary), *smoke_args],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as err:
        raise UpdateError(f"New binary failed smoke check: {err}") from err
    if res.returncode != 0:
        raise UpdateError(f"New binary smoke check exited {res.returncode}")


def perform_self_update(
    *,
    target_binary: Path,
    download_url: str,
    expected_sha256: str,
    smoke_args: tuple[str, ...] = ("--version",),
    allow_localhost: bool = False,
    timeout: float = 30.0,
) -> UpdateResult:
    """Download, SHA-256 verify, smoke-check, and atomically swap a Talos Bar binary.

    Never touches `~/.config/talos-bar/*` settings or keys.
    """
    if not is_allowlisted_release_url(download_url, allow_localhost=allow_localhost):
        raise UpdateError(f"Download URL is not on the release allowlist: {download_url}")
    if is_externally_managed(target_binary):
        raise UpdateError("Binary is in a read-only/Nix-managed location; upgrade via your package manager.")
    expected = expected_sha256.strip().lower()
    if len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
        raise UpdateError("Invalid expected SHA-256 hex digest")

    req = urllib.request.Request(download_url, headers={"User-Agent": "talos-bar-updater/1"})
    try:
        resp = cast("HTTPResponse", urllib.request.urlopen(req, timeout=timeout))
        with resp:
            payload = resp.read(_MAX_BINARY_BYTES + 1)
    except (urllib.error.URLError, OSError) as err:
        raise UpdateError(f"Download failed: {err}") from err
    if len(payload) > _MAX_BINARY_BYTES:
        raise UpdateError("Downloaded binary exceeds maximum allowed size")

    actual = hashlib.sha256(payload).hexdigest()
    if not hmac.compare_digest(actual, expected):
        raise UpdateError(f"SHA-256 verification failed (expected {expected[:12]}…, got {actual[:12]}…)")

    target_binary.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".talos-bar-upd-", dir=str(target_binary.parent))
    tmp_path = Path(tmp_name)
    backup_path = target_binary.with_name(target_binary.name + ".prev")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
        os.chmod(tmp_path, 0o755)
        _smoke_check(tmp_path, smoke_args)
        if target_binary.exists():
            shutil.copy2(target_binary, backup_path)
        os.replace(tmp_path, target_binary)
        try:
            _smoke_check(target_binary, smoke_args)
        except UpdateError:
            if backup_path.exists():
                os.replace(backup_path, target_binary)
            raise
    except Exception:
        with contextlib.suppress(OSError):
            tmp_path.unlink()
        raise

    return UpdateResult(target_binary=target_binary, backup_binary=backup_path, sha256=actual)
