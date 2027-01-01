"""Joins the chip widths QML measures with what is docked beside the bar (talos-bar#93)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import cast

from PySide6.QtCore import Property, QObject, Signal, Slot

from talos_bar.placement import Chip, Result, Span, collapse, place


@dataclass(frozen=True, slots=True)
class Measured:
    chips: tuple[Chip, ...] = ()
    more: float = 0.0
    warning: float = 0.0
    spacing: float = 0.0
    padding: float = 0.0


def parse_measured(payload: str) -> Measured:  # pyrighter: edge
    raw = cast("dict[str, object]", json.loads(payload))

    def number(value: object) -> float:
        if not isinstance(value, int | float):
            raise ValueError(f"layout: not a number: {value!r}")
        return float(value)

    chips: list[Chip] = []
    for entry in cast("list[dict[str, object]]", raw["chips"]):
        full, compact, icon = (number(w) for w in cast("list[object]", entry["widths"]))
        chips.append(Chip(str(entry["id"]), full, compact, icon, pinned=bool(entry["pinned"])))
    return Measured(
        tuple(chips),
        more=number(raw["more"]),
        warning=number(raw["warning"]),
        spacing=number(raw["spacing"]),
        padding=number(raw["padding"]),
    )


class BarLayout(QObject):
    """QML's ``barLayout``: the strip's x, each chip's level, and the overlap warning."""

    changed = Signal()

    def __init__(self, align: str = "center", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._align = align
        self._measured = Measured()
        self._screen = 0.0
        self._obstacles: tuple[Span, ...] = ()
        self._result: Result | None = None
        self._x = 0.0
        self._levels: dict[str, int] = {}
        self._warning = ""

    @Property(float, notify=changed)  # pyright: ignore[reportArgumentType]
    def x(self) -> float:
        return self._x

    @Property("QVariantMap", notify=changed)  # pyright: ignore[reportArgumentType]
    def levels(self) -> dict[str, int]:
        return self._levels

    @Property(str, notify=changed)  # pyright: ignore[reportArgumentType]
    def warning(self) -> str:
        return self._warning

    def overlap(self) -> str:
        """What the bar covers, or empty while it covers nothing."""
        return self._warning

    @Slot(str)
    def measure(self, payload: str) -> None:
        measured = parse_measured(payload)
        if measured != self._measured:
            self._measured = measured
            self._update()

    def set_row(self, screen: float, obstacles: Sequence[Span]) -> None:
        if (screen, tuple(obstacles)) != (self._screen, self._obstacles):
            if screen != self._screen:
                self._result = None  # another screen: nothing to hold on to
            self._screen, self._obstacles = screen, tuple(obstacles)
            self._update()

    def _update(self) -> None:
        m = self._measured
        if self._screen <= 0 or not m.chips:
            return
        result = collapse(
            m.chips,
            self._screen,
            self._obstacles,
            more=m.more,
            spacing=m.spacing,
            padding=m.padding,
            align=self._align,
            previous=self._result,
        )
        self._result = result
        spot, warning = result.spot, ""
        if spot.overlaps or not result.fitted.fits:
            # Decided without the warning's own width, so showing it cannot undo it.
            width = result.fitted.width + m.spacing + m.warning
            spot = place(self._screen, width, self._obstacles, align=self._align)
            names = ", ".join(dict.fromkeys(s.name for s in spot.overlaps))
            warning = f"The bar covers: {names}" if names else "The bar is wider than this screen"
        levels = {chip: int(level) for chip, level in result.fitted.levels.items()}
        if (spot.x, levels, warning) != (self._x, self._levels, self._warning):
            self._x, self._levels, self._warning = spot.x, levels, warning
            self.changed.emit()
