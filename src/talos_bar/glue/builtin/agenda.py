"""Today's meetings, from scripts/calendar_agenda.py (carried over from
~/dev/nixos calendar-py unchanged).

The script prints JSON: date, events, done, tomorrow, next, live, following,
next_label, countdown, next_hour_label, free_label, error. free_label ("Nothing
scheduled for 1 hour", "... for the rest of the day") leads the bar and popup during a
break (#58). Rows carry payment_label and payment_state from the booking
server's live feed (talos_bar.booking_payments), which pokes this item as soon as a
snapshot arrives instead of waiting for the next tick. It reads the iCal file calendar-sync writes;
without that file this glue adds nothing. TALOS_BAR_AGENDA_CMD, when set,
runs an external command instead.
"""

import json
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import TypedDict, cast

from talos_bar import _env, booking_payments, remote_config, remote_state
from talos_bar.glue import Context, Output, action, every, item, poke, popup, run, run_script

CMD = _env.get(_env.EnvKey.TALOS_BAR_AGENDA_CMD)
# Enable whenever remote v1 state is configured (zero local google.ics needed!) OR legacy iCal exists.
REMOTE_MODE = not CMD and remote_config.read_remote_config().configured
ENABLED = bool(CMD) or REMOTE_MODE or (Path.home() / ".local/share/calendar-sync/google.ics").exists()


class Row(TypedDict):
    """One meeting, as calendar_agenda.Row serialises it."""

    title: str
    time: str
    start: float
    end: float
    all_day: bool
    status: str
    meeting: bool
    location: str
    url: str
    link_kind: str
    join_url: str
    details: str
    emails: list[str]
    phones: list[str]
    tomorrow: bool
    payment_label: str
    payment_state: str
    visit_status: str


class Agenda(TypedDict, total=False):
    """calendar_agenda.Feed; empty when the script printed nothing."""

    date: str
    events: list[Row]
    done: list[Row]
    tomorrow: list[Row]
    next: Row | None
    live: bool
    following: Row | None
    next_label: str
    countdown: str
    next_hour_label: str
    free_label: str
    error: str


class AgendaPopup(Agenda):
    component: str
    payments_offline: str


class MeetingStatus(Enum):
    PAST = "past"
    CURRENT = "current"
    UPCOMING = "upcoming"
    ALL_DAY = "all-day"
    NONE = ""


class AgendaLinkKind(Enum):
    ZOOM = "Zoom"
    CALENDAR = "Calendar"
    NONE = ""


class AgendaPaymentState(Enum):
    PAID = "paid"
    UNPAID = "unpaid"
    OTHER = "other"
    NONE = ""


class AgendaVisitStatus(Enum):
    NEW = "New"
    RETURNING = "Returning"
    NONE = ""


def _parse_enum(enum_cls: type[Enum], raw: str, default: Enum) -> Enum:  # pyrighter: edge
    try:
        return enum_cls(raw)
    except ValueError:
        return default


@dataclass(frozen=True, slots=True)
class AgendaRow:
    """Typed agenda row parsed at the script/remote boundary."""

    title: str = ""
    time: str = ""
    start: float = 0.0
    end: float = 0.0
    all_day: bool = False
    status: MeetingStatus = MeetingStatus.NONE
    meeting: bool = False
    location: str = ""
    url: str = ""
    link_kind: AgendaLinkKind = AgendaLinkKind.NONE
    join_url: str = ""
    details: str = ""
    emails: tuple[str, ...] = ()
    phones: tuple[str, ...] = ()
    tomorrow: bool = False
    payment_label: str = ""
    payment_state: AgendaPaymentState = AgendaPaymentState.NONE
    visit_status: AgendaVisitStatus = AgendaVisitStatus.NONE

    def to_wire(self) -> Row:  # pyrighter: edge
        return {
            "title": self.title,
            "time": self.time,
            "start": self.start,
            "end": self.end,
            "all_day": self.all_day,
            "status": self.status.value,
            "meeting": self.meeting,
            "location": self.location,
            "url": self.url,
            "link_kind": self.link_kind.value,
            "join_url": self.join_url,
            "details": self.details,
            "emails": list(self.emails),
            "phones": list(self.phones),
            "tomorrow": self.tomorrow,
            "payment_label": self.payment_label,
            "payment_state": self.payment_state.value,
            "visit_status": self.visit_status.value,
        }


@dataclass(frozen=True, slots=True)
class AgendaFeed:
    """Typed agenda feed parsed at the script/remote boundary."""

    date: str = ""
    events: tuple[AgendaRow, ...] = ()
    done: tuple[AgendaRow, ...] = ()
    tomorrow: tuple[AgendaRow, ...] = ()
    next: AgendaRow | None = None
    live: bool = False
    following: AgendaRow | None = None
    next_label: str = ""
    countdown: str = ""
    next_hour_label: str = ""
    free_label: str = ""
    error: str = ""

    def without_join_urls(self) -> "AgendaFeed":
        def strip_row(row: AgendaRow) -> AgendaRow:
            return replace(row, join_url="")

        return replace(
            self,
            events=tuple(strip_row(r) for r in self.events),
            done=tuple(strip_row(r) for r in self.done),
            tomorrow=tuple(strip_row(r) for r in self.tomorrow),
            next=strip_row(self.next) if self.next is not None else None,
            following=strip_row(self.following) if self.following is not None else None,
        )

    def to_wire(self) -> Agenda:
        return {
            "date": self.date,
            "events": [r.to_wire() for r in self.events],
            "done": [r.to_wire() for r in self.done],
            "tomorrow": [r.to_wire() for r in self.tomorrow],
            "next": self.next.to_wire() if self.next is not None else None,
            "live": self.live,
            "following": self.following.to_wire() if self.following is not None else None,
            "next_label": self.next_label,
            "countdown": self.countdown,
            "next_hour_label": self.next_hour_label,
            "free_label": self.free_label,
            "error": self.error,
        }


def _as_mapping(value: object) -> Mapping[str, object] | None:  # pyrighter: edge
    if not isinstance(value, Mapping):
        return None
    raw = cast("Mapping[object, object]", value)
    if not all(isinstance(k, str) for k in raw):
        return None
    return cast("Mapping[str, object]", raw)


def _str(raw: Mapping[str, object], key: str) -> str:  # pyrighter: edge
    val = raw.get(key)
    return val if isinstance(val, str) else ""


def _float(raw: Mapping[str, object], key: str) -> float:  # pyrighter: edge
    val = raw.get(key)
    return float(val) if isinstance(val, int | float) and not isinstance(val, bool) else 0.0


def _bool(raw: Mapping[str, object], key: str) -> bool:  # pyrighter: edge
    val = raw.get(key)
    return val if isinstance(val, bool) else False


def _str_tuple(raw: Mapping[str, object], key: str) -> tuple[str, ...]:  # pyrighter: edge
    val = raw.get(key)
    if not isinstance(val, list):
        return ()
    return tuple(item for item in cast("list[object]", val) if isinstance(item, str))


def parse_row(raw: object) -> AgendaRow | None:
    obj = _as_mapping(raw)
    if obj is None:
        return None
    return AgendaRow(
        title=_str(obj, "title"),
        time=_str(obj, "time"),
        start=_float(obj, "start"),
        end=_float(obj, "end"),
        all_day=_bool(obj, "all_day"),
        status=cast("MeetingStatus", _parse_enum(MeetingStatus, _str(obj, "status"), MeetingStatus.NONE)),
        meeting=_bool(obj, "meeting"),
        location=_str(obj, "location"),
        url=_str(obj, "url"),
        link_kind=cast(
            "AgendaLinkKind", _parse_enum(AgendaLinkKind, _str(obj, "link_kind"), AgendaLinkKind.NONE)
        ),
        join_url=_str(obj, "join_url"),
        details=_str(obj, "details"),
        emails=_str_tuple(obj, "emails"),
        phones=_str_tuple(obj, "phones"),
        tomorrow=_bool(obj, "tomorrow"),
        payment_label=_str(obj, "payment_label"),
        payment_state=cast(
            "AgendaPaymentState",
            _parse_enum(AgendaPaymentState, _str(obj, "payment_state"), AgendaPaymentState.NONE),
        ),
        visit_status=cast(
            "AgendaVisitStatus",
            _parse_enum(AgendaVisitStatus, _str(obj, "visit_status"), AgendaVisitStatus.NONE),
        ),
    )


def _parse_rows(raw: Mapping[str, object], key: str) -> tuple[AgendaRow, ...]:  # pyrighter: edge
    val = raw.get(key)
    if not isinstance(val, list):
        return ()
    out: list[AgendaRow] = []
    for entry in cast("list[object]", val):
        parsed = parse_row(entry)
        if parsed is not None:
            out.append(parsed)
    return tuple(out)


def parse_agenda(raw: object) -> AgendaFeed:
    """Decode a calendar_agenda.py JSON object or projected dict into an AgendaFeed."""
    if isinstance(raw, AgendaFeed):
        return raw
    obj = _as_mapping(raw)
    if obj is None:
        return AgendaFeed()
    return AgendaFeed(
        date=_str(obj, "date"),
        events=_parse_rows(obj, "events"),
        done=_parse_rows(obj, "done"),
        tomorrow=_parse_rows(obj, "tomorrow"),
        next=parse_row(obj.get("next")),
        live=_bool(obj, "live"),
        following=parse_row(obj.get("following")),
        next_label=_str(obj, "next_label"),
        countdown=_str(obj, "countdown"),
        next_hour_label=_str(obj, "next_hour_label"),
        free_label=_str(obj, "free_label"),
        error=_str(obj, "error"),
    )


def parse_agenda_json(raw: str) -> AgendaFeed:
    decoded = cast("object", json.loads(raw or "{}"))
    return parse_agenda(decoded)


# The pill colours for a booking's payment state; other states get no pill.
BADGE_COLORS: dict[AgendaPaymentState, str] = {
    AgendaPaymentState.PAID: "#2ecc71",
    AgendaPaymentState.UNPAID: "#f5c518",
}


# Shown instead of a payment pill when the booking feed is not connected (#54), so a
# missing or rejected key is visible instead of looking like "no payment info".
OFFLINE_COLOR = "#8a8a8a"


@dataclass(frozen=True, slots=True)
class BadgePill:
    """Text and hex colour for a bar payment pill."""

    text: str = ""
    color: str = ""


def payments_offline() -> str:
    """Why the booking/remote feed is offline ("no key", ...), or "" when it is fine."""
    if REMOTE_MODE:
        state, reason = remote_state.status()
        return reason if state == "offline" else ""
    state, reason = booking_payments.status()
    return reason if state == "offline" else ""


def _visit_label(visit: AgendaVisitStatus) -> str:  # pyrighter: edge
    return visit.value


def badge_pill(row: Row | AgendaRow | None) -> BadgePill:
    """Typed payment pill for a row."""
    if row is None:
        return BadgePill()
    parsed = row if isinstance(row, AgendaRow) else parse_row(row)
    if parsed is None:
        return BadgePill()
    color = BADGE_COLORS.get(parsed.payment_state, "")
    return BadgePill(parsed.payment_label, color) if color else BadgePill()


def badge(row: Row | AgendaRow | None) -> tuple[str, str]:  # pyrighter: edge
    """``(text, colour)`` of a row's payment pill, or ``("", "")``."""
    pill = badge_pill(row)
    return pill.text, pill.color


def bar_badge_pill(a: Agenda | AgendaFeed) -> BadgePill:
    """Typed bar cell payment pill."""
    feed = a if isinstance(a, AgendaFeed) else parse_agenda(a)
    row = feed.next
    pill = badge_pill(row)
    text, color = pill.text, pill.color
    if row is not None and row.visit_status is not AgendaVisitStatus.NONE:
        visit = _visit_label(row.visit_status)
        text = f"{visit} · {text}" if text else visit
    if text and feed.live:
        text = f"Now: {text}"
    return BadgePill(text, color)


def bar_badge(a: Agenda | AgendaFeed) -> tuple[str, str]:  # pyrighter: edge
    """``(text, colour)`` of the bar cell's payment pill, or ``("", "")``.

    During a call ``next`` is the meeting in progress while the cell's text ends with
    the *following* slot's time ("On call │ Next 1h: booked at 1:00 PM"), so a bare
    pill read as that later meeting's payment (#61). It says "Now:" instead.
    """
    pill = bar_badge_pill(a)
    return pill.text, pill.color


def _zoom_app_installed() -> bool:
    """Whether something handles zoommtg:// links (the Zoom desktop app)."""
    if not shutil.which("xdg-mime"):
        return True  # can't tell; keep the app links
    handler = run(["xdg-mime", "query", "default", "x-scheme-handler/zoommtg"], timeout=5)
    return bool(handler.strip())


def _fetch(ctx: Context) -> AgendaFeed:
    if REMOTE_MODE:
        st = remote_state.current_state()
        if st is not None:
            feed = parse_agenda(remote_state.project_agenda(st))
        else:
            feed = AgendaFeed(free_label="Connecting to remote state…")
    else:
        raw = run([CMD], timeout=25) if CMD else run_script("calendar_agenda")
        feed = parse_agenda_json(raw)
    zoom_app = ctx.cache.get("zoom_app")
    if not isinstance(zoom_app, bool):
        zoom_app = ctx.cache["zoom_app"] = _zoom_app_installed()
    if not zoom_app:
        # Without the Zoom app a zoommtg:// link does nothing; use the web link.
        feed = feed.without_join_urls()
    ctx.cache["agenda"] = feed.to_wire()
    return feed


def _hm(epoch: float) -> str:
    return f"{datetime.fromtimestamp(epoch):%I:%M %p}".lstrip("0")


def bar_text(a: Agenda | AgendaFeed) -> str:
    """The bar cell's text for a feed."""
    feed = a if isinstance(a, AgendaFeed) else parse_agenda(a)
    nxt, following = feed.next, feed.following
    # A bare clock time reads as "starting now"; say how far off it is.
    next_hour = feed.next_hour_label
    free = feed.free_label
    upcoming = f"Next {_hm(nxt.start)} · {feed.countdown}".rstrip(" ·") if nxt is not None else ""
    if feed.live:
        text = f"On call  │  {next_hour}" if next_hour else "In progress"
    elif free:
        # A break leads with the fact that it is one (#58). Its length is the
        # countdown already in `upcoming` (the gap ends where that event
        # starts), so only the gap with nothing after it spells its own label.
        text = f"Free  │  {upcoming}" if upcoming else free
    else:
        text = upcoming or "—"
    if following is not None and not next_hour:
        text += f"  │  Next {_hm(following.start)}"
    return text


if ENABLED:
    if REMOTE_MODE:
        remote_state.ensure_started("agenda", lambda _state: poke("agenda"))
    else:
        # A new bookings snapshot is in the cache: rerun the agenda now.
        booking_payments.ensure_started("agenda", lambda _snapshot: poke("agenda"))

    @item("agenda", label="Calendar", order=10)
    @every(seconds=30)
    def refresh(ctx: Context) -> Output:
        feed = _fetch(ctx)
        out: Output = {"text": bar_text(feed), "icon": "view-calendar-agenda"}
        pill = bar_badge_pill(feed)
        offline = payments_offline()
        if pill.text and not offline:
            out["badge"], out["badge_color"] = pill.text, pill.color
        elif offline:
            out["badge"], out["badge_color"] = "payments offline", OFFLINE_COLOR
            out["tooltip"] = f"Booking payments offline: {offline}"
        if feed.live:
            out["dot"] = "#e5322d"
        return out

    @popup("agenda", hover=True)
    def agenda(ctx: Context) -> AgendaPopup:
        cached = ctx.cache.get("agenda")
        wire = cast("Agenda", cached) if isinstance(cached, dict) else _fetch(ctx).to_wire()
        return {**wire, "payments_offline": payments_offline(), "component": "Agenda.qml"}

    @action("agenda", "open_calendar")
    def open_calendar(ctx: Context, payload: str) -> None:
        # KOrganizer on KDE; elsewhere Google Calendar in the browser.
        if shutil.which("kioclient"):
            subprocess.Popen(["kioclient", "exec", "org.kde.korganizer.desktop"])
        elif shutil.which("xdg-open"):
            subprocess.Popen(["xdg-open", "https://calendar.google.com"])
