"""What else is docked on the bar's row, per desktop (talos-bar#93).

Only KWin needs asking. Layer-shell compositors stack the surfaces that reserve space
on an edge, but a Plasma panel set to "Windows Go Below", "Dodge Windows" or auto-hide
reserves none and can share the bar's row; a small KWin script reports them
(kwin_docks.py). Where the bar floats, it starts under the area docks have reserved.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import cast

from PySide6.QtCore import QRect

from talos_bar.placement import Span


@dataclass(frozen=True, slots=True)
class Dock:
    x: float
    y: float
    width: float
    height: float
    name: str


def parse_docks(payload: str) -> tuple[Dock, ...]:  # pyrighter: edge
    """The script's JSON; anything malformed is an error, never a half-read list."""
    raw = cast("object", json.loads(payload))
    if not isinstance(raw, list):
        raise ValueError("docks: not a list")
    docks: list[Dock] = []
    for entry in cast("list[object]", raw):
        if not isinstance(entry, dict):
            raise ValueError("docks: entry is not an object")
        fields = cast("dict[str, object]", entry)
        numbers: list[float] = []
        for key in ("x", "y", "width", "height"):
            value = fields.get(key)
            if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
                raise ValueError(f"docks: bad {key}")
            numbers.append(float(value))
        docks.append(Dock(*numbers, name=str(fields.get("name", ""))[:80]))
    return tuple(docks)


def spans(docks: tuple[Dock, ...], screen: QRect, height: float) -> list[Span]:
    """The docks crossing the top ``height`` px of ``screen``, in its coordinates."""
    left, top = screen.x(), screen.y()
    return [
        Span(d.x - left, d.x - left + d.width, d.name or "another panel")
        for d in docks
        if d.height > 0
        and d.y < top + height
        and d.y + d.height > top
        and d.x < left + screen.width()
        and d.x + d.width > left
    ]
