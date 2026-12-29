"""Stdlib-only typed env helper for standalone scripts (see docs/env.json)."""

from __future__ import annotations

import os
from enum import Enum
from pathlib import Path


class EnvKey(Enum):
    """Environment variables read by standalone scripts in talos_bar/scripts."""

    TASKS_REPO = "TASKS_REPO"
    XDG_CACHE_HOME = "XDG_CACHE_HOME"


def get_path(key: EnvKey, default: Path) -> Path:
    """Return a Path from `key`, falling back to `default` when unset or empty."""
    raw = os.environ.get(key.value)
    return Path(raw) if raw else default
