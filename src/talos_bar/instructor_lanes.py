"""What the other instructors are doing: the server's `sections.instructors`, for the bar.

Times are in the owner's zone, like the owner's own agenda.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TypedDict
from zoneinfo import ZoneInfo

from talos_bar.protocol import InstructorLane, LaneStatus, RemoteState, instructor_lanes
from talos_bar.remote_state import (
    ProjectedRow,
    actor_zone,
    format_countdown,
    format_hm,
    project_item,
)


class Group(TypedDict):
    """One instructor in the drop-down: a heading and their sessions."""

    name: str
    color: str
    headline: str
    live: bool
    rows: list[ProjectedRow]


@dataclass(frozen=True, slots=True)
class LaneView:
    """An instructor now: the session in progress, else the next one."""

    lane: InstructorLane
    rows: tuple[ProjectedRow, ...]
    live_until: datetime | None
    next_start: datetime | None
    finished_today: bool

    @property
    def first_name(self) -> str:
        return self.lane.display_name.split()[0]


def _day_label(start: datetime, today: datetime) -> str:
    """ "" today, "Tomorrow", or "Sat, Jan 2"."""
    if start.date() == today.date():
        return ""
    if start.date() == today.date() + timedelta(days=1):
        return "Tomorrow"
    return f"{start:%a, %b} {start.day}"


def _view(lane: InstructorLane, now: datetime, zone: ZoneInfo) -> LaneView:
    local_now = now.astimezone(zone)
    tomorrow = local_now.date() + timedelta(days=1)
    ahead: list[ProjectedRow] = []
    past: list[ProjectedRow] = []
    live_until: datetime | None = None
    next_start: datetime | None = None
    for event in sorted(lane.events, key=lambda e: e.start_utc):
        row = project_item(event, now, zone, is_tomorrow=False)
        start = datetime.fromtimestamp(row["start"], tz=zone)
        end = datetime.fromtimestamp(row["end"], tz=zone)
        if end <= local_now:
            past.append(row)
            continue
        row["tomorrow"] = start.date() == tomorrow
        day = _day_label(start, local_now) if start > local_now else ""
        if day:
            row["time"] = f"{day} · {row['time']}"
        ahead.append(row)
        if not event.meeting:
            continue
        if start <= local_now:
            live_until = max(live_until, end) if live_until is not None else end
        elif next_start is None:
            next_start = start
    finished_today = any(
        datetime.fromtimestamp(row["end"], tz=zone).date() == local_now.date() for row in past
    )
    return LaneView(lane, (*ahead, *past), live_until, next_start, finished_today)


def views(state: RemoteState, now_utc: datetime | None = None) -> tuple[LaneView, ...]:
    """Every instructor: those on a call first, then by next session, then by name."""
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    zone = actor_zone(state)
    far = datetime.max.replace(tzinfo=timezone.utc)
    return tuple(
        sorted(
            (_view(lane, now, zone) for lane in instructor_lanes(state)),
            key=lambda v: (v.live_until is None, v.next_start or far, v.lane.display_name.casefold()),
        )
    )


def _when(start: datetime, now: datetime) -> str:
    """A start time for the bar: "2:00 PM", "Tomorrow 2:00 PM" or "Sat 2:00 PM"."""
    local_now = now.astimezone(start.tzinfo)
    day = _day_label(start, local_now)
    if day and (start.date() - local_now.date()).days in range(2, 7):
        day = f"{start:%a}"
    return f"{day} {format_hm(start)}".strip()


def bar_text(lanes: tuple[LaneView, ...], now: datetime) -> str:
    """The chip: who is on a call, else who is next; "" hides it (no instructors)."""
    if not lanes:
        return ""
    live = [v for v in lanes if v.live_until is not None]
    if len(live) > 1:
        return f"{len(live)} instructors on call"
    lead = lanes[0]
    if live:
        return f"{lead.first_name}: on call"
    if lead.next_start is not None:
        return f"{lead.first_name}: {_when(lead.next_start, now)}"
    return f"{lead.first_name}: free" if len(lanes) == 1 else "Instructors: free"


def _headline(view: LaneView, now: datetime) -> str:
    if view.live_until is not None:
        return f"On call until {format_hm(view.live_until)}"
    worked = view.finished_today
    if view.next_start is None:
        return "Done for today" if worked else "No sessions booked"
    wait = (view.next_start - now).total_seconds()
    if view.next_start.date() == now.astimezone(view.next_start.tzinfo).date():
        return f"Next at {format_hm(view.next_start)} · {format_countdown(wait)}"
    return f"{'Done for' if worked else 'Free'} today · next {_when(view.next_start, now)}"


def _name(lane: InstructorLane) -> str:
    paused = lane.status is LaneStatus.COMPLIANCE_PAUSED
    return f"{lane.display_name} (paused)" if paused else lane.display_name


def groups(lanes: tuple[LaneView, ...], now: datetime) -> list[Group]:
    """The drop-down's content, one group per instructor."""
    return [
        Group(
            name=_name(view.lane),
            color=view.lane.accent_color,
            headline=_headline(view, now),
            live=view.live_until is not None,
            rows=list(view.rows),
        )
        for view in lanes
    ]
