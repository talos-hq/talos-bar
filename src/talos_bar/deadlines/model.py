"""Obligations: VTODOs that stay until they are done, moved with a reason, or cancelled.

A calendar event is a time slot that silently scrolls into the past; a VTODO
has a DUE and a STATUS and stays open until someone acts (talos-bar#64).
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from enum import Enum
from typing import TypedDict

from talos_bar.deadlines import ics


class Stage(Enum):
    """Urgency tier of an open obligation relative to now."""

    LATER = "later"
    WEEK = "week"
    SOON = "soon"
    URGENT = "urgent"
    DUE = "due"
    OVERDUE = "overdue"


STAGES: tuple[Stage, ...] = tuple(Stage)
# Thresholds before an obligation's start (its DTSTART, else its DUE).
WEEK = timedelta(days=7)
SOON = timedelta(hours=72)
URGENT = timedelta(hours=2)
# With no DTSTART, the last quarter hour before DUE counts as "due now".
DUE_LEAD = timedelta(minutes=15)
SNOOZE_CAP = 3
# A rescheduled obligation should leave this much room before its successor.
BUFFER = timedelta(days=2)


class RuleError(ValueError):
    """An action the rules refuse: the message says what is missing."""


def utc(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc)


def fmt_utc(dt: datetime) -> str:
    return utc(dt).strftime("%Y%m%dT%H%M%SZ")


def parse_dt(value: str, params: dict[str, str], tz: tzinfo) -> datetime | None:
    """A DATE-TIME (UTC, TZID or floating) or a DATE (end of that day, local)."""
    value = value.strip()
    try:
        if params.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", value):
            d = datetime.strptime(value, "%Y%m%d").date()
            return utc(datetime.combine(d, time(23, 59), tzinfo=tz))
        if value.endswith("Z"):
            return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        naive = datetime.strptime(value, "%Y%m%dT%H%M%S")
    except ValueError:
        return None
    zone: tzinfo = tz
    if "TZID" in params:
        from zoneinfo import ZoneInfo

        try:
            zone = ZoneInfo(params["TZID"])
        except (KeyError, ValueError):
            zone = tz
    return utc(naive.replace(tzinfo=zone))


class Obligation:
    """A typed view over one VTODO. Setters write straight back into it."""

    def __init__(self, todo: ics.Todo, tz: tzinfo) -> None:
        self.todo = todo
        self.tz = tz

    def _dt(self, name: str) -> datetime | None:
        p = self.todo.find(name)
        return None if p is None else parse_dt(p.value, self.todo.params(name), self.tz)

    def _int(self, name: str) -> int:
        try:
            return int(self.todo.get(name, "0"))
        except ValueError:
            return 0

    @property
    def uid(self) -> str:
        return self.todo.get("UID")

    @property
    def title(self) -> str:
        return self.todo.get("SUMMARY") or "(untitled)"

    @property
    def criteria(self) -> str:
        return self.todo.get("DESCRIPTION")

    @property
    def status(self) -> str:
        return self.todo.get("STATUS", "NEEDS-ACTION").upper()

    @property
    def is_open(self) -> bool:
        return self.status not in ("COMPLETED", "CANCELLED")

    @property
    def due(self) -> datetime:
        # An obligation with no usable DUE is treated as due now: never silently dropped.
        return self._dt("DUE") or self._dt("DTSTART") or datetime.now(timezone.utc)

    @property
    def start(self) -> datetime | None:
        return self._dt("DTSTART")

    @property
    def action_at(self) -> datetime:
        """When work should begin: DTSTART, else DUE."""
        return self.start or self.due

    @property
    def completed(self) -> datetime | None:
        return self._dt("COMPLETED")

    @property
    def snoozes(self) -> int:
        return self._int("X-TALOS-SNOOZES")

    @property
    def reschedules(self) -> int:
        return self._int("X-TALOS-RESCHEDULES")

    @property
    def snoozed_until(self) -> datetime | None:
        return self._dt("X-TALOS-SNOOZED-UNTIL")

    @property
    def related_to(self) -> str | None:
        return self.todo.get("RELATED-TO") or None

    @property
    def agent_dir(self) -> str:
        return self.todo.get("X-TALOS-AGENT-DIR")

    @property
    def agent_prompt(self) -> str:
        return self.todo.get("X-TALOS-AGENT-PROMPT")

    @property
    def has_agent(self) -> bool:
        return bool(self.agent_dir and self.agent_prompt)

    @property
    def log(self) -> list[str]:
        return self.todo.get_all("X-TALOS-LOG")

    def snoozed(self, now: datetime) -> bool:
        until = self.snoozed_until
        return until is not None and now < until

    # --- writes -------------------------------------------------------------

    def touch(self, now: datetime) -> None:
        self.todo.set("DTSTAMP", fmt_utc(now))
        self.todo.set("LAST-MODIFIED", fmt_utc(now))
        seq = self._int("SEQUENCE")
        self.todo.set("SEQUENCE", str(seq + 1))

    def note(self, now: datetime, action: str, text: str) -> None:
        line = f"{utc(now):%Y-%m-%dT%H:%MZ} {action}"
        self.todo.add("X-TALOS-LOG", f"{line}: {text}" if text else line)

    def set_due(self, due: datetime, start: datetime | None) -> None:
        self.todo.set("DUE", fmt_utc(due))
        if start is None:
            self.todo.remove("DTSTART")
        else:
            self.todo.set("DTSTART", fmt_utc(start))


def stage(ob: Obligation, now: datetime) -> Stage:
    due = ob.due
    if now >= due:
        return Stage.OVERDUE
    start = ob.start
    if (start is not None and now >= start) or (start is None and now >= due - DUE_LEAD):
        return Stage.DUE
    left = ob.action_at - now
    if left <= URGENT:
        return Stage.URGENT
    if left <= SOON:
        return Stage.SOON
    if left <= WEEK:
        return Stage.WEEK
    return Stage.LATER


def human_delta(delta: timedelta) -> str:
    """Coarse and short: 3d, 5h, 40m."""
    secs = abs(int(delta.total_seconds()))
    if secs >= 2 * 86400:
        return f"{secs // 86400}d"
    if secs >= 3600:
        return f"{secs // 3600}h"
    return f"{max(1, secs // 60)}m"


def local_label(dt: datetime, tz: tzinfo) -> str:
    local = dt.astimezone(tz)
    return f"{local:%a %b} {local.day}, {local:%I:%M %p}".replace(" 0", " ")


class Item(TypedDict):
    uid: str
    title: str
    criteria: str
    stage: str
    due: float
    start: float
    due_label: str
    countdown: str
    snoozes: int
    snooze_cap: int
    reschedules: int
    snoozed_until: float
    successor: str
    successor_start: float
    agent: bool
    log: list[str]


class Stats(TypedDict):
    streak: int
    week_on_time: int
    week_late: int
    week_reschedules: int
    score: int


class Listing(TypedDict):
    now: float
    items: list[Item]
    counts: dict[str, int]
    worst: str
    stats: Stats
    recent: list[Item]


def _successors(obs: list[Obligation]) -> dict[str, Obligation]:
    out: dict[str, Obligation] = {}
    for ob in obs:
        rel = ob.related_to
        if rel and ob.is_open and (rel not in out or ob.action_at < out[rel].action_at):
            out[rel] = ob
    return out


def item(ob: Obligation, now: datetime, tz: tzinfo, successor: Obligation | None = None) -> Item:
    st = stage(ob, now)
    if st is Stage.OVERDUE:
        countdown = f"late {human_delta(now - ob.due)}"
    elif st is Stage.DUE:
        countdown = f"due in {human_delta(ob.due - now)}"
    else:
        countdown = f"in {human_delta(ob.action_at - now)}"
    until = ob.snoozed_until
    return {
        "uid": ob.uid,
        "title": ob.title,
        "criteria": ob.criteria,
        "stage": st.value,
        "due": ob.due.timestamp(),
        "start": ob.action_at.timestamp(),
        "due_label": local_label(ob.action_at, tz),
        "countdown": countdown,
        "snoozes": ob.snoozes,
        "snooze_cap": SNOOZE_CAP,
        "reschedules": ob.reschedules,
        "snoozed_until": until.timestamp() if until and until > now else 0.0,
        "successor": successor.title if successor else "",
        "successor_start": successor.action_at.timestamp() if successor else 0.0,
        "agent": ob.has_agent,
        "log": ob.log,
    }


def _log_time(line: str) -> datetime | None:
    try:
        return datetime.strptime(line[:17], "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def stats(obs: list[Obligation], now: datetime) -> Stats:
    """On-time streak and this week's score: +10 on time, +3 late, -2 per reschedule."""
    done = sorted(
        (ob for ob in obs if ob.status == "COMPLETED" and ob.completed is not None),
        key=lambda ob: ob.completed or now,
        reverse=True,
    )
    streak = 0
    for ob in done:
        if ob.completed is not None and ob.completed <= ob.due:
            streak += 1
        else:
            break
    week_ago = now - timedelta(days=7)
    recent = [ob for ob in done if ob.completed is not None and ob.completed >= week_ago]
    on_time = sum(1 for ob in recent if ob.completed is not None and ob.completed <= ob.due)
    late = len(recent) - on_time
    moved = 0
    for ob in obs:
        for line in ob.log:
            at = _log_time(line)
            if at is not None and at >= week_ago and line[18:].startswith("reschedule"):
                moved += 1
    return {
        "streak": streak,
        "week_on_time": on_time,
        "week_late": late,
        "week_reschedules": moved,
        "score": 10 * on_time + 3 * late - 2 * moved,
    }


def listing(obs: list[Obligation], now: datetime, tz: tzinfo) -> Listing:
    succ = _successors(obs)
    open_obs = sorted((ob for ob in obs if ob.is_open), key=lambda ob: ob.action_at)
    items = [item(ob, now, tz, succ.get(ob.uid)) for ob in open_obs]
    counts = {s.value: 0 for s in STAGES}
    for it in items:
        counts[it["stage"]] += 1
    worst = ""
    for s in STAGES:
        if counts[s.value] and s is not Stage.LATER:
            worst = s.value
    finished = sorted(
        (ob for ob in obs if ob.status == "COMPLETED" and ob.completed is not None),
        key=lambda ob: ob.completed or now,
        reverse=True,
    )[:5]
    return {
        "now": now.timestamp(),
        "items": items,
        "counts": counts,
        "worst": worst,
        "stats": stats(obs, now),
        "recent": [item(ob, now, tz) for ob in finished],
    }


def parse_when(text: str, tz: tzinfo, default_time: time | None = None) -> datetime:
    """YYYY-MM-DD[ T]HH:MM, or YYYY-MM-DD at `default_time` (else 09:00), in local time."""
    text = text.strip().replace(" ", "T")
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=tz)
        except ValueError:
            pass
    try:
        d: date = datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        raise RuleError(f"not a date: {text!r} (use YYYY-MM-DD or YYYY-MM-DDTHH:MM)") from None
    return datetime.combine(d, default_time or time(9, 0), tzinfo=tz)
