"""Where the bar sits on its edge, and how far its chips collapse (talos-bar#93).

Pure arithmetic over one row of a screen: x runs from 0 to the screen's width in
logical px. The platform reports what else is docked on that row (``Span``), QML
reports how wide each chip is at each level (``Chip``), and ``collapse`` decides.

The bar would rather move than lose text, and would rather lose text than cover
something: it moves to the nearest gap, collapses chips until one is wide enough,
and only then overlaps, which the bar reports in yellow.

Chip text changes all the time (countdowns), so every decision takes the previous
one and needs ``SLACK`` px to go back. Without it the bar would flap at a threshold.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import IntEnum

GAP = 8.0  # kept clear between the bar and a neighbour
SLACK = 24.0
_EPS = 1e-6


@dataclass(frozen=True, slots=True)
class Span:
    """Something else docked on the bar's row."""

    left: float
    right: float
    name: str = ""


@dataclass(frozen=True, slots=True)
class Spot:
    x: float
    moved: bool = False  # dodging: not at the preferred position
    overlaps: tuple[Span, ...] = ()


class Level(IntEnum):
    FULL = 0
    COMPACT = 1  # text cut short
    ICON = 2
    HIDDEN = 3  # listed by the "more" chip


@dataclass(frozen=True, slots=True)
class Chip:
    id: str
    full: float  # its width at each level
    compact: float
    icon: float
    pinned: bool = False  # never collapses (an alert, the clock)

    def width(self, level: Level) -> float:
        return {Level.FULL: self.full, Level.COMPACT: self.compact, Level.ICON: self.icon}.get(level, 0.0)


@dataclass(frozen=True, slots=True)
class Fitted:
    levels: dict[str, Level]
    width: float
    step: int
    fits: bool


@dataclass(frozen=True, slots=True)
class Result:
    fitted: Fitted
    spot: Spot


def _on_screen(screen: float, obstacles: Iterable[Span]) -> list[Span]:
    return sorted(
        (s for s in obstacles if s.right > s.left and s.right > 0 and s.left < screen),
        key=lambda s: (s.left, s.right, s.name),
    )


def gaps(screen: float, obstacles: Iterable[Span], gap: float = GAP) -> list[Span]:
    """The free stretches of the row, keeping ``gap`` from each obstacle."""
    free: list[Span] = []
    at = 0.0
    for s in _on_screen(screen, obstacles):
        if s.left - gap > at:
            free.append(Span(at, s.left - gap))
        at = max(at, s.right + gap)
    if at < screen:
        free.append(Span(at, screen))
    return free


def _preferred(screen: float, width: float, align: str) -> float:
    room = max(0.0, screen - width)
    return {"left": 0.0, "right": room}.get(align, room / 2)


def _holds(free: Span, x: float, width: float, slack: float, screen: float) -> bool:
    left, right = free.left, free.right
    # Slack is distance from a neighbour; the screen's own edges need none.
    left += slack if left > 0 else 0
    right -= slack if right < screen else 0
    return left <= x + _EPS and x + width <= right + _EPS


def place(
    screen: float,
    width: float,
    obstacles: Sequence[Span],
    *,
    align: str = "center",
    gap: float = GAP,
    slack: float = SLACK,
    previous: Spot | None = None,
) -> Spot:
    """The preferred position when it is clear, else the nearest gap that fits."""
    wanted = _preferred(screen, width, align)
    free = gaps(screen, obstacles, gap)
    dodging = previous is not None and previous.moved
    if any(_holds(f, wanted, width, slack if dodging else 0.0, screen) for f in free):
        return Spot(wanted)
    # While dodging, stay beside where the bar already is instead of switching sides.
    near = previous.x if previous is not None and previous.moved else wanted
    spots = [max(f.left, min(near, f.right - width)) for f in free if width <= f.right - f.left + _EPS]
    if spots:
        return Spot(min(spots, key=lambda x: abs(x - near)), moved=True)
    covered = (s for s in _on_screen(screen, obstacles) if s.left < wanted + width and s.right > wanted)
    return Spot(wanted, overlaps=tuple(covered))


def _steps(chips: Sequence[Chip]) -> Iterable[dict[str, Level]]:
    """Every collapse state from nothing to everything, losing the least first."""
    levels = {c.id: Level.FULL for c in chips}
    yield dict(levels)
    for level in (Level.COMPACT, Level.ICON, Level.HIDDEN):
        for c in reversed(chips):
            if not c.pinned:
                levels[c.id] = level
                yield dict(levels)


def fit(
    chips: Sequence[Chip],
    room: float,
    *,
    more: float = 0.0,
    spacing: float = 0.0,
    padding: float = 0.0,
    previous: int = 0,
    slack: float = SLACK,
) -> Fitted:
    """Collapse from the right until the bar is at most ``room`` wide."""
    result = Fitted({}, padding, 0, padding <= room)
    for step, levels in enumerate(_steps(chips)):
        shown = [c.width(levels[c.id]) for c in chips if levels[c.id] is not Level.HIDDEN]
        if len(shown) < len(chips):
            shown.append(more)
        width = padding + sum(shown) + spacing * max(0, len(shown) - 1)
        limit = room - slack if step < previous else room
        result = Fitted(levels, width, step, width <= limit + _EPS)
        if result.fits:
            break
    return result


def collapse(
    chips: Sequence[Chip],
    screen: float,
    obstacles: Sequence[Span],
    *,
    more: float = 0.0,
    spacing: float = 0.0,
    padding: float = 0.0,
    align: str = "center",
    gap: float = GAP,
    previous: Result | None = None,
) -> Result:
    """Collapse only as far as the widest gap demands, then place the bar."""
    room = max((g.right - g.left for g in gaps(screen, obstacles, gap)), default=0.0)
    step = previous.fitted.step if previous is not None else 0
    fitted = fit(chips, room, more=more, spacing=spacing, padding=padding, previous=step)
    last = previous.spot if previous is not None else None
    return Result(fitted, place(screen, fitted.width, obstacles, align=align, gap=gap, previous=last))
