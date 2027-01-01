"""Typed environment variable access for talos-bar (see docs/env.json)."""

from __future__ import annotations

import os
from collections.abc import Mapping
from enum import Enum
from pathlib import Path

_TRUTHY = frozenset({"1", "true", "yes", "on"})
_FALSY = frozenset({"0", "false", "no", "off"})


class EnvKey(Enum):
    """Every environment variable read or written by talos-bar (see docs/env.json)."""

    DEADLINES_REPO = "DEADLINES_REPO"
    DISPLAY = "DISPLAY"
    QT_FORCE_STDERR_LOGGING = "QT_FORCE_STDERR_LOGGING"
    QT_PLUGIN_PATH = "QT_PLUGIN_PATH"
    QT_QPA_PLATFORM = "QT_QPA_PLATFORM"
    QT_WAYLAND_SHELL_INTEGRATION = "QT_WAYLAND_SHELL_INTEGRATION"
    TALOS_BAR_AGENDA_CMD = "TALOS_BAR_AGENDA_CMD"
    TALOS_BAR_AGENT_CMD = "TALOS_BAR_AGENT_CMD"
    TALOS_BAR_ALIGN = "TALOS_BAR_ALIGN"
    TALOS_BAR_BOOKINGS_KEY = "TALOS_BAR_BOOKINGS_KEY"
    TALOS_BAR_BOOKINGS_URL = "TALOS_BAR_BOOKINGS_URL"
    TALOS_BAR_LAYER_SHELL = "TALOS_BAR_LAYER_SHELL"
    TALOS_BAR_REMOTE_KEY = "TALOS_BAR_REMOTE_KEY"
    TALOS_BAR_REMOTE_URL = "TALOS_BAR_REMOTE_URL"
    TALOS_BAR_SCREEN = "TALOS_BAR_SCREEN"
    TALOS_BAR_TASKS_CMD = "TALOS_BAR_TASKS_CMD"
    TALOS_SEARCHD_ENDPOINT = "TALOS_SEARCHD_ENDPOINT"
    TASKS_AGENT = "TASKS_AGENT"
    TASKS_REPO = "TASKS_REPO"
    TASKS_SESSION = "TASKS_SESSION"
    WAYLAND_DISPLAY = "WAYLAND_DISPLAY"
    XDG_CACHE_HOME = "XDG_CACHE_HOME"
    XDG_CONFIG_HOME = "XDG_CONFIG_HOME"
    XDG_CURRENT_DESKTOP = "XDG_CURRENT_DESKTOP"
    XDG_RUNTIME_DIR = "XDG_RUNTIME_DIR"
    XDG_STATE_HOME = "XDG_STATE_HOME"


def get(key: EnvKey, default: str = "", *, env: Mapping[str, str] | None = None) -> str:
    """Return the string value of `key`, or `default` when unset."""
    source = os.environ if env is None else env
    return source.get(key.value, default)


def get_non_empty(key: EnvKey, default: str = "", *, env: Mapping[str, str] | None = None) -> str:
    """Return the value of `key` when non-empty, else `default`."""
    source = os.environ if env is None else env
    return source.get(key.value) or default


def get_path(key: EnvKey, default: Path, *, env: Mapping[str, str] | None = None) -> Path:
    """Return a Path from `key`, falling back to `default` when unset or empty."""
    raw = get_non_empty(key, env=env)
    return Path(raw) if raw else default


def flag(key: EnvKey, *, default: bool = False, env: Mapping[str, str] | None = None) -> bool:
    """Canonical boolean env parser: 1/true/yes/on vs 0/false/no/off."""
    source = os.environ if env is None else env
    raw = source.get(key.value)
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if not normalized:
        return default
    if normalized in _TRUTHY:
        return True
    if normalized in _FALSY:
        return False
    return default


def set_value(key: EnvKey, value: str) -> None:
    """Set an environment variable in the current process."""
    os.environ[key.value] = value


def set_default(key: EnvKey, value: str) -> str:
    """Set an environment variable in the current process if not already set."""
    return os.environ.setdefault(key.value, value)


def snapshot() -> dict[str, str]:
    """Return a shallow copy of the current process environment."""
    return dict(os.environ)
