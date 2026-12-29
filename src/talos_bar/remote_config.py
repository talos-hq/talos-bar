"""Unified #-fragment remote connection URL, mode-600 key storage, and Export/Import (#78).

Connection URL format:
  https://www.zachvorhies.com/api/bar/v1#<API_KEY>
  (also accepts #key=<API_KEY> and talosbar://connect?url=...#key=<API_KEY>)

Per RFC 3986, URL fragments never travel over HTTP requests, keeping API keys out of
Cloudflare, Render, and proxy logs. Credentials are written strictly to mode-600
~/.config/talos-bar/remote_key (never config.toml) and sent only via Authorization: Bearer.
"""

from __future__ import annotations

import contextlib
import os
import re
import stat
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from http.client import HTTPResponse
from pathlib import Path
from typing import cast
from urllib.parse import parse_qs, unquote, urlparse

from talos_bar import _env
from talos_bar.protocol import ProtocolError, RemoteState, parse_state_json

DEFAULT_REMOTE_URL = "https://www.zachvorhies.com/api/bar/v1"
_MIN_KEY_LEN = 16
_FORBIDDEN_QUERY_KEYS = frozenset({"key", "api_key", "apikey", "token", "bearer", "secret"})
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_TRAILING_ENDPOINTS = ("/state", "/stream", "/schema")


class RemoteConfigError(ValueError):
    """Raised when a remote URL, API key, or config operation is invalid."""


@dataclass(frozen=True, slots=True)
class ParsedConnection:
    base_url: str
    api_key: str


@dataclass(frozen=True, slots=True)
class RemoteConfigStatus:
    url: str
    api_key: str
    key_source: str
    error: str = ""

    @property
    def configured(self) -> bool:
        return bool(self.url and self.api_key and not self.error)


@dataclass(frozen=True, slots=True)
class ConnectResult:
    base_url: str
    key_path: Path
    config_path: Path
    verified: bool
    actor_name: str = ""
    actor_role: str = ""
    state: RemoteState | None = None


def config_dir(override: Path | None = None) -> Path:
    if override is not None:
        return override
    base = _env.get_path(_env.EnvKey.XDG_CONFIG_HOME, Path.home() / ".config")
    return base / "talos-bar"


def config_file(override: Path | None = None) -> Path:
    return config_dir(override) / "config.toml"


def remote_key_file(override: Path | None = None) -> Path:
    return config_dir(override) / "remote_key"


def legacy_bookings_key_file(override: Path | None = None) -> Path:
    return config_dir(override) / "bookings_key"


def _normalize_base_url(raw_url: str) -> str:
    parsed = urlparse(raw_url.strip())
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if scheme == "https" or (scheme == "http" and host in _LOCAL_HOSTS):
        pass
    else:
        raise RemoteConfigError("Remote URL must use https:// (http:// is allowed only for localhost)")
    if not host:
        raise RemoteConfigError("Remote URL must include a hostname")
    if parsed.username or parsed.password:
        raise RemoteConfigError("Remote URL must not embed userinfo credentials")
    if parsed.query:
        qs = parse_qs(parsed.query, keep_blank_values=True)
        for qk in qs:
            if qk.lower() in _FORBIDDEN_QUERY_KEYS:
                raise RemoteConfigError("API key must be in the # fragment, never in URL query parameters")
        raise RemoteConfigError("Remote base URL must not contain query parameters")

    path = parsed.path.rstrip("/")
    for suffix in _TRAILING_ENDPOINTS:
        if path.endswith(suffix):
            path = path[: -len(suffix)].rstrip("/")
            break
    if not path:
        path = "/api/bar/v1"
    netloc = parsed.netloc
    return f"{scheme}://{netloc}{path}"


def _extract_fragment_key(fragment: str) -> str:
    frag = fragment.strip()
    if not frag:
        raise RemoteConfigError("Connection URL must include #<API_KEY> fragment")
    if "=" in frag:
        qs = parse_qs(frag, keep_blank_values=True)
        raw_key = (qs.get("key") or qs.get("api_key") or [""])[0]
        key = unquote(raw_key).strip()
    else:
        key = unquote(frag).strip()
    if len(key) < _MIN_KEY_LEN or any(ch.isspace() for ch in key):
        raise RemoteConfigError("API key in # fragment is missing, too short, or contains whitespace")
    return key


def parse_connection_url(raw: str) -> ParsedConnection:
    """Parse a single #-fragment connection URL without letting keys enter query strings."""
    cleaned = raw.strip()
    if not cleaned:
        raise RemoteConfigError("Connection URL is empty")
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() == "talosbar":
        if parsed.netloc.lower() != "connect":
            raise RemoteConfigError("Unsupported talosbar:// URI host (expected talosbar://connect)")
        qs = parse_qs(parsed.query, keep_blank_values=True)
        for qk in qs:
            if qk.lower() in _FORBIDDEN_QUERY_KEYS:
                raise RemoteConfigError("API key must be in the # fragment, never in URL query parameters")
        target = (qs.get("url") or [""])[0].strip()
        if not target:
            raise RemoteConfigError("talosbar://connect URI must specify url=...")
        base_url = _normalize_base_url(target)
        api_key = _extract_fragment_key(parsed.fragment)
        return ParsedConnection(base_url=base_url, api_key=api_key)

    if parsed.query:
        qs = parse_qs(parsed.query, keep_blank_values=True)
        for qk in qs:
            if qk.lower() in _FORBIDDEN_QUERY_KEYS:
                raise RemoteConfigError("API key must be in the # fragment, never in URL query parameters")
    url_no_frag = cleaned.split("#", 1)[0]
    base_url = _normalize_base_url(url_no_frag)
    api_key = _extract_fragment_key(parsed.fragment)
    return ParsedConnection(base_url=base_url, api_key=api_key)


def build_connection_url(base_url: str, api_key: str) -> str:
    """Build the canonical single #-fragment connection URL for Export/Import."""
    norm = _normalize_base_url(base_url)
    key = api_key.strip()
    if len(key) < _MIN_KEY_LEN:
        raise RemoteConfigError("API key is missing or too short")
    return f"{norm}#{key}"


def mask_connection_url(base_url: str, api_key: str) -> str:
    """Display-safe masked connection URL for UI panels and logs."""
    norm = base_url.strip().rstrip("/")
    tail = api_key.strip()[-4:] if len(api_key.strip()) >= 4 else "****"
    return f"{norm}#••••••••{tail}"


def _read_toml_remote_section(path: Path) -> tuple[str, str]:
    """Read [remote] url and optional key_file from config.toml using stdlib only."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return "", ""
    in_remote = False
    url = ""
    key_file_val = ""
    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("["):
            in_remote = stripped == "[remote]"
            continue
        if not in_remote or "=" not in stripped:
            continue
        k, _, v = stripped.partition("=")
        key_name = k.strip()
        val_clean = v.split("#", 1)[0].strip().strip('"').strip("'")
        if key_name == "url":
            url = val_clean
        elif key_name == "key_file":
            key_file_val = val_clean
    return url, key_file_val


def _upsert_toml_remote_url(path: Path, url: str) -> None:
    """Update or append [remote] url = ... in config.toml while preserving all other sections."""
    escaped = url.replace("\\", "\\\\").replace('"', '\\"')
    url_line = f'url = "{escaped}"'
    try:
        existing = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        existing = ""
    lines = existing.splitlines()
    out: list[str] = []
    in_remote = False
    saw_remote = False
    replaced_url = False

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("["):
            if in_remote and not replaced_url:
                out.append(url_line)
                replaced_url = True
            in_remote = stripped == "[remote]"
            if in_remote:
                saw_remote = True
            out.append(line)
            continue
        if in_remote and re.match(r"^\s*url\s*=", line):
            out.append(url_line)
            replaced_url = True
            continue
        out.append(line)

    if in_remote and not replaced_url:
        out.append(url_line)
    elif not saw_remote:
        if out and out[-1].strip():
            out.append("")
        out.append("[remote]")
        out.append(url_line)

    path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(out).rstrip("\n") + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp_name, path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def _write_mode_600(path: Path, secret: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".key-", suffix=".tmp", dir=str(path.parent))
    try:
        os.chmod(tmp_name, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(secret.strip() + "\n")
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, path)
        os.chmod(path, 0o600)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def _read_private_key_file(path: Path) -> tuple[str, str]:
    """Return (key, error). Explicitly diagnoses overly open permissions instead of silent None."""
    if not path.exists():
        return "", ""
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError as err:
        return "", f"Cannot stat {path}: {err}"
    if mode & 0o077:
        return "", f"{path} permissions too open ({oct(mode)}); run: chmod 600 {path}"
    try:
        val = path.read_text(encoding="utf-8").strip()
    except OSError as err:
        return "", f"Cannot read {path}: {err}"
    return val, ""


def read_remote_config(*, config_dir_override: Path | None = None) -> RemoteConfigStatus:
    """Resolve remote URL + API key from env, config.toml + remote_key, or legacy bookings_key."""
    cfg_path = config_file(config_dir_override)
    toml_url, toml_key_file = _read_toml_remote_section(cfg_path)

    env_url = _env.get(_env.EnvKey.TALOS_BAR_REMOTE_URL).strip()
    legacy_url = _env.get(_env.EnvKey.TALOS_BAR_BOOKINGS_URL).strip()
    url = env_url or toml_url
    if not url and legacy_url:
        url = legacy_url.rstrip("/") + "/api/bar/v1"

    env_key = _env.get(_env.EnvKey.TALOS_BAR_REMOTE_KEY).strip()
    if env_key:
        return RemoteConfigStatus(url=url or DEFAULT_REMOTE_URL, api_key=env_key, key_source="env")

    candidates: list[tuple[str, Path]] = []
    if toml_key_file:
        candidates.append(("config.key_file", Path(toml_key_file).expanduser()))
    candidates.append(("remote_key", remote_key_file(config_dir_override)))
    candidates.append(("bookings_key", legacy_bookings_key_file(config_dir_override)))

    for source_name, path in candidates:
        key_val, err = _read_private_key_file(path)
        if err:
            return RemoteConfigStatus(url=url, api_key="", key_source=source_name, error=err)
        if key_val:
            return RemoteConfigStatus(
                url=url or DEFAULT_REMOTE_URL,
                api_key=key_val,
                key_source=source_name,
            )

    legacy_env_key = _env.get(_env.EnvKey.TALOS_BAR_BOOKINGS_KEY).strip()
    if legacy_env_key:
        return RemoteConfigStatus(
            url=url or DEFAULT_REMOTE_URL,
            api_key=legacy_env_key,
            key_source="legacy_env",
        )
    return RemoteConfigStatus(url=url, api_key="", key_source="")


def verify_remote_connection(base_url: str, api_key: str, *, timeout: float = 15.0) -> RemoteState:
    """Verify connection against GET <base_url>/state using strictly Authorization: Bearer."""
    state_url = f"{base_url.rstrip('/')}/state"
    req = urllib.request.Request(
        state_url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
            "User-Agent": "talos-bar/v1",
        },
    )
    try:
        resp = cast("HTTPResponse", urllib.request.urlopen(req, timeout=timeout))
        with resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as err:
        code = err.code
        err.close()
        if code == 401:
            raise RemoteConfigError("Server rejected API key (HTTP 401 Unauthorized)") from None
        if code == 426:
            raise RemoteConfigError(
                "Server requires a newer Talos Bar binary (HTTP 426 Upgrade Required)"
            ) from None
        raise RemoteConfigError(f"Server returned HTTP {code}") from None
    except (urllib.error.URLError, OSError) as err:
        raise RemoteConfigError(f"Could not reach server: {err}") from None
    try:
        return parse_state_json(body)
    except ProtocolError as err:
        raise RemoteConfigError(f"Server returned invalid v1 state: {err}") from None


def save_connection_url(
    raw_url: str,
    *,
    config_dir_override: Path | None = None,
    verify: bool = True,
) -> ConnectResult:
    """Import a #-fragment connection URL, store clean config + mode-600 key, and optionally verify."""
    parsed = parse_connection_url(raw_url)
    state: RemoteState | None = None
    if verify:
        state = verify_remote_connection(parsed.base_url, parsed.api_key)
    cfg_path = config_file(config_dir_override)
    key_path = remote_key_file(config_dir_override)
    _write_mode_600(key_path, parsed.api_key)
    _upsert_toml_remote_url(cfg_path, parsed.base_url)
    return ConnectResult(
        base_url=parsed.base_url,
        key_path=key_path,
        config_path=cfg_path,
        verified=verify,
        actor_name=state.actor.display_name if state else "",
        actor_role=state.actor.role if state else "",
        state=state,
    )


def export_connection_url(*, config_dir_override: Path | None = None) -> str:
    """Re-assemble the single #-fragment connection URL for cloning onto a second computer."""
    status = read_remote_config(config_dir_override=config_dir_override)
    if status.error:
        raise RemoteConfigError(status.error)
    if not status.url or not status.api_key:
        raise RemoteConfigError("Talos Bar remote connection is not configured yet")
    return build_connection_url(status.url, status.api_key)
