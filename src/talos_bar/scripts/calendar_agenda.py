"""Present today's synced calendar to the Plasma agenda; never read credentials.

Prints one JSON `Feed` for the panel widget, which reruns this every 30 s.
"""

import html
import json
import re
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import TypedDict
from urllib.parse import parse_qs, urlencode, urlparse

from booking_merge import Booking, booking_title, load_bookings, match
from calendar_ical import IcalEvent, parse_events

SOURCE = Path.home() / ".local/share/calendar-sync/google.ics"
URL_PATTERN = re.compile(r"https?://[^\s<>\"']+")
# Google event types that describe the user's time rather than a meeting.
BLOCK_EVENT_TYPES = frozenset({"focusTime", "outOfOffice", "workingLocation"})
# eventType of a booking the server knows about but the synced calendar lacks.
BOOKING_EVENT_TYPE = "talosBooking"
HOUR_MINUTES = 60
# The TLD must be lowercase: descriptions often run an address straight into
# the next label ("x@site.com.auWebsite: ..."), and that cuts it off there.
EMAIL_PATTERN = re.compile(r"(?<![\w.+/-])[\w.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[a-z]{2,}(?![a-z])")
# Ten or more digits, optionally +country, with the usual separators.
PHONE_PATTERN = re.compile(r"(?<![\w/=])\+?\(?\d[\d ().-]{8,}\d(?![\d,#])")
PHONE_DIGITS = 10
# Zoom invitations list a dozen dial-in numbers; a few contacts are plenty.
CONTACT_LIMIT = 3
# The hover card shows the description, not a whole pasted document.
DETAIL_LIMIT = 8000
MEETING_ID_PATTERN = re.compile(r"(?:meeting id|passcode|password|pin)\s*[:#]?\s*[\d ]+", re.IGNORECASE)
TAG_PATTERN = re.compile(r"<[^>]+>")
BREAK_PATTERN = re.compile(r"<\s*(?:br|/p|/div|/li)\s*/?>", re.IGNORECASE)
# While a meeting runs, the tab also shows one that starts before it ends or
# within this long after: the back-to-back case worth seeing at a glance.
FOLLOWING_WINDOW = timedelta(hours=1)


class Status(Enum):
    """Where an event sits relative to now."""

    PAST = "past"
    CURRENT = "current"
    UPCOMING = "upcoming"
    ALL_DAY = "all-day"


class LinkKind(Enum):
    """What clicking an agenda row opens."""

    ZOOM = "Zoom"
    CALENDAR = "Calendar"
    NONE = ""


@dataclass(frozen=True, slots=True)
class Link:
    """A safe http(s) link for an event."""

    url: str
    kind: LinkKind


NO_LINK = Link("", LinkKind.NONE)


@dataclass(frozen=True, slots=True)
class Row:
    """One agenda entry as the widget renders it."""

    title: str
    time: str
    start: float
    end: float
    all_day: bool
    status: Status
    # A timed, busy scheduled commitment (not all-day, transparent, or a focus/OOO block).
    meeting: bool
    location: str
    url: str
    link_kind: LinkKind
    # zoommtg:// URL that opens the Zoom app straight into the meeting, or "".
    join_url: str
    # The event's description as plain text, for the hover card.
    details: str
    emails: list[str]
    phones: list[str]
    # Listed under Tomorrow; the widget colours these apart from today's.
    tomorrow: bool
    # The matching booking's payment: "$Paid", "unpaid", "waived", ... ("" for none),
    # and its state, "paid" | "unpaid" | "other" ("" for no booking).
    payment_label: str = ""
    payment_state: str = ""
    visit_status: str = ""


@dataclass(frozen=True, slots=True)
class Feed:
    """The whole JSON document the widget reads."""

    date: str
    # Still ahead today: all-day, in progress and upcoming, in start order.
    events: list[Row]
    # Today's finished events, shown greyed in a collapsible section below.
    done: list[Row]
    # Tomorrow's events, once nothing is ahead today.
    tomorrow: list[Row]
    next: Row | None
    # True while `next` is in progress: the tab shows a red dot.
    live: bool
    # The meeting after a live `next`, when it is close; a second tab slot.
    following: Row | None
    next_label: str
    countdown: str
    error: str
    next_hour_label: str = ""
    # The open time before the next timed event today (#58): "Nothing scheduled for
    # 1 hour 30 min", "... for the rest of the day", or "" while an event is running.
    free_label: str = ""


def _is_zoom(host: str) -> bool:
    return any(host == domain or host.endswith("." + domain) for domain in ("zoom.us", "zoom.com"))


ZOOM_MEETING_ID = re.compile(r"/(?:j|w|s|wc)/(\d{9,11})(?:/join)?/?$")


def zoom_join_url(url: str) -> str:
    """Turn a Zoom web link into the app's own join URL.

    The https link opens a browser tab that then asks to launch the app;
    zoommtg:// is the scheme the Zoom desktop entry handles, so the meeting
    opens immediately. A link without a numeric meeting ID -- a personal
    vanity /my/ link, say -- has no app equivalent and returns "".
    """
    parsed = urlparse(url)
    match = ZOOM_MEETING_ID.search(parsed.path)
    if match is None or not _is_zoom((parsed.hostname or "").lower()):
        return ""
    query = [("action", "join"), ("confno", match.group(1))]
    passwords = parse_qs(parsed.query).get("pwd")
    if passwords:
        query.append(("pwd", passwords[0]))
    return "zoommtg://zoom.us/join?" + urlencode(query)


def plain_text(markup: str) -> str:
    """Flatten Google's HTML description into readable plain text."""
    text = html.unescape(TAG_PATTERN.sub("", BREAK_PATTERN.sub("\n", markup)))
    lines = [" ".join(line.split()) for line in text.splitlines()]
    collapsed = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if len(collapsed) > DETAIL_LIMIT:
        return collapsed[:DETAIL_LIMIT].rstrip() + "…"
    return collapsed


def _unique(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))[:CONTACT_LIMIT]


def contacts(event: IcalEvent) -> tuple[list[str], list[str]]:
    """Return the emails and phone numbers written in the event.

    URLs are removed first so an address inside a link is not mistaken for
    a contact, and a number followed by ",," or "#" -- a Zoom dial-in with
    its meeting ID -- is left out, as are labelled meeting IDs and passcodes.
    """
    text = URL_PATTERN.sub(" ", html.unescape(event.location + "\n" + event.description))
    text = TAG_PATTERN.sub(" ", text)
    # Meeting IDs and passcodes look like phone numbers and are not contacts.
    text = MEETING_ID_PATTERN.sub(" ", text)
    emails = _unique([match.group(0).rstrip(".") for match in EMAIL_PATTERN.finditer(text)])
    numbers = (match.group(0).strip() for match in PHONE_PATTERN.finditer(text))
    phones = _unique([n for n in numbers if sum(c.isdigit() for c in n) >= PHONE_DIGITS])
    return emails, phones


def event_link(event: IcalEvent) -> Link:
    """Return the event's Zoom link, else its http(s) calendar URL."""
    for field in (event.location, event.description):
        for match in URL_PATTERN.finditer(html.unescape(field)):
            url = match.group(0).rstrip(".,;)")
            if _is_zoom((urlparse(url).hostname or "").lower()):
                return Link(url, LinkKind.ZOOM)
    if urlparse(event.url).scheme in ("http", "https"):
        return Link(event.url, LinkKind.CALENDAR)
    return NO_LINK


def _local(moment: date) -> datetime:
    """Make an aware local datetime; a floating time or bare date is local."""
    if isinstance(moment, datetime):
        return moment.astimezone()
    return datetime.combine(moment, time.min).astimezone()


def _clock(moment: datetime) -> str:
    return moment.strftime("%-I:%M %p")


def _row(event: IcalEvent, day: date, now: datetime) -> Row | None:
    """Build the agenda row, or None when the event is not on `day`."""
    all_day = not isinstance(event.start, datetime)
    start = _local(event.start)
    if event.end is not None:
        end = _local(event.end)
    else:
        default = timedelta(days=1) if all_day else timedelta(minutes=1)
        end = start + (event.duration or default)
    midnight = _local(day)
    # Resolve each midnight separately so DST transition days have the right length.
    tomorrow = _local(day + timedelta(days=1))
    if start >= tomorrow or end <= midnight:
        return None
    if all_day:
        label, status = "All day", Status.ALL_DAY
    else:
        label = _clock(start) + " – " + _clock(end)
        if start.date() < day:
            label = "Yesterday " + label
        if end.date() > day:
            label += " tomorrow"
        if end <= now:
            status = Status.PAST
        elif start <= now:
            status = Status.CURRENT
        else:
            status = Status.UPCOMING
    link = event_link(event)
    meeting = (
        not all_day
        and not event.transparent
        and event.event_type not in BLOCK_EVENT_TYPES
    )
    emails, phones = contacts(event)
    return Row(
        title=event.summary or "Untitled meeting",
        time=label,
        start=start.timestamp(),
        end=end.timestamp(),
        all_day=all_day,
        status=status,
        meeting=meeting,
        location=event.location,
        url=link.url,
        link_kind=link.kind,
        join_url=zoom_join_url(link.url) if link.kind is LinkKind.ZOOM else "",
        details=plain_text(event.description),
        emails=emails,
        phones=phones,
        tomorrow=start.date() > now.astimezone().date(),
    )


def select_next(rows: list[Row]) -> Row | None:
    """Choose the event the tab shows.

    A scheduled event in progress stays selected until it ends; otherwise the
    next scheduled event to start. When a multi-hour calendar block overlaps an
    active Zoom call, the Zoom call wins; all-day, transparent, and typed
    focus/OOO blocks are considered only when no scheduled event remains today.
    """
    live = [row for row in rows if row.status in (Status.CURRENT, Status.UPCOMING)]
    pool = [row for row in live if row.meeting] or live
    current = [row for row in pool if row.status is Status.CURRENT]
    if current:
        zoom_current = [row for row in current if row.link_kind is LinkKind.ZOOM]
        return min(zoom_current or current, key=lambda row: (row.start, row.end, row.title))
    return min(
        pool,
        key=lambda row: (row.start, row.link_kind is not LinkKind.ZOOM, row.end, row.title),
        default=None,
    )


def select_following(rows: list[Row], chosen: Row | None) -> Row | None:
    """Choose the meeting after a live one, if it starts soon enough to matter."""
    if chosen is None or chosen.status is not Status.CURRENT:
        return None
    horizon = chosen.end + FOLLOWING_WINDOW.total_seconds()
    soon = [
        row
        for row in rows
        if row is not chosen
        and row.status is Status.UPCOMING
        and row.meeting == chosen.meeting
        and row.start < horizon
    ]
    return min(soon, key=lambda row: (row.start, row.end, row.title), default=None)


def _countdown(row: Row, now: datetime) -> str:
    if row.status is Status.CURRENT:
        return "In progress"
    minutes = max(1, int((row.start - now.timestamp()) / 60 + 0.999))
    if minutes < HOUR_MINUTES:
        return f"in {minutes} min"
    return f"in {minutes // HOUR_MINUTES}h {minutes % HOUR_MINUTES:02d}m"


def _rows_on(events: list[IcalEvent], day: date, now: datetime) -> list[Row]:
    rows = [row for event in events if (row := _row(event, day, now))]
    rows.sort(key=lambda row: (not row.all_day, row.start, row.title))
    return rows


def _next_hour_label(events: list[IcalEvent], rows: list[Row], now: datetime) -> str:
    local_day = now.astimezone().date()
    cutoff = now.astimezone(timezone.utc) + timedelta(hours=1)
    if cutoff.astimezone().date() > local_day:
        rows = rows + _rows_on(events, local_day + timedelta(days=1), now)
    booking = min(
        (row.start for row in rows if row.meeting and row.status is Status.UPCOMING),
        default=float("inf"),
    )
    if booking <= cutoff.timestamp():
        return f"Next 1h: booked at {_clock(datetime.fromtimestamp(booking).astimezone())}"
    return "Next 1h: no booking"


def _span(minutes: int) -> str:
    """Word a positive number of minutes: "45 min", "1 hour", "2 hours 5 min"."""
    hours, rest = divmod(minutes, HOUR_MINUTES)
    if not hours:
        return f"{rest} min"
    words = f"{hours} hour" + ("s" if hours > 1 else "")
    return f"{words} {rest} min" if rest else words


def free_label(rows: list[Row], now: datetime) -> str:
    """Say how long nothing is scheduled, from today's rows (#58).

    All-day events do not fill time. While a timed event is in progress there is
    no gap (""); otherwise the gap runs to the next timed event's start, or to the
    end of the day when none is left.
    """
    timed = [row for row in rows if not row.all_day]
    if any(row.status is Status.CURRENT for row in timed):
        return ""
    starts = [row.start for row in timed if row.status is Status.UPCOMING]
    midnight = _local(now.astimezone().date() + timedelta(days=1)).timestamp()
    upcoming = [start for start in starts if start < midnight]
    if not upcoming:
        return "Nothing scheduled for the rest of the day"
    minutes = max(1, int((min(upcoming) - now.timestamp()) / 60 + 0.999))
    return f"Nothing scheduled for {_span(minutes)}"


def today_agenda(events: list[IcalEvent], now: datetime) -> Feed:
    """Build today's feed at `now`, which must be timezone-aware."""
    day = now.astimezone().date()
    live = [event for event in events if not event.cancelled]
    rows = _rows_on(live, day, now)
    ahead = [row for row in rows if row.status is not Status.PAST]
    done = [row for row in rows if row.status is Status.PAST]
    chosen = select_next(ahead)
    tomorrow: list[Row] = []
    if chosen is None:
        # Leave out events already listed today, such as one running past midnight.
        midnight = _local(day + timedelta(days=1)).timestamp()
        tomorrow = [
            row
            for row in _rows_on(live, day + timedelta(days=1), now)
            if row.all_day or row.start >= midnight
        ]
        label = "Today"
        if done:
            countdown = "All of today's meetings are done"
        elif ahead:
            countdown = "No more timed meetings"
        else:
            countdown = "No meetings today"
    else:
        label = (
            "Now"
            if chosen.status is Status.CURRENT
            else _clock(_local(datetime.fromtimestamp(chosen.start, timezone.utc)))
        )
        countdown = _countdown(chosen, now)
    return Feed(
        date=day.strftime("%A, %B %-d"),
        events=ahead,
        done=done,
        tomorrow=tomorrow,
        next=chosen,
        live=chosen is not None and chosen.status is Status.CURRENT,
        following=select_following(ahead, chosen),
        next_label=label,
        countdown=countdown,
        error="",
        next_hour_label=(
            _next_hour_label(live, ahead, now)
            if chosen is not None and chosen.meeting and chosen.status is Status.CURRENT
            else ""
        ),
        free_label=free_label(rows, now),
    )


def _failure(countdown: str, error: str) -> Feed:
    return Feed(
        date="",
        events=[],
        done=[],
        tomorrow=[],
        next=None,
        live=False,
        following=None,
        next_label="Calendar",
        countdown=countdown,
        error=error,
    )


def _event_start(event: IcalEvent) -> float | None:
    return _local(event.start).timestamp() if isinstance(event.start, datetime) else None


def _booking_zoom(booking: Booking) -> str:
    """Only a Zoom join link from the matched booking may supply the agenda action."""
    url = booking.zoom_join_url
    try:
        parts = urlparse(url)
        if (
            parts.scheme == "https"
            and parts.username is None
            and parts.port in (None, 443)
            and _is_zoom((parts.hostname or "").lower())
            and (ZOOM_MEETING_ID.fullmatch(parts.path) or re.fullmatch(r"/my/[a-zA-Z0-9_.-]+", parts.path))
            and not any(c.isspace() for c in url)
        ):
            return url
    except ValueError:
        return ""
    return ""


def with_bookings(events: list[IcalEvent], bookings: list[Booking]) -> list[IcalEvent]:
    """Add an event for each booking no calendar event matches: they are real meetings."""
    merged: list[IcalEvent] = []
    known: list[Booking] = []
    for event in events:
        start = _event_start(event)
        if not event.cancelled and start is not None:
            found = match(bookings, start, contacts(event)[0], event.summary)
            if found:
                known.append(found)
                url = _booking_zoom(found)
                if url:
                    event = replace(event, location=url)
        merged.append(event)
    extra = [
        IcalEvent(
            summary=booking_title(booking),
            start=datetime.fromtimestamp(booking.start, timezone.utc),
            end=datetime.fromtimestamp(booking.end, timezone.utc),
            duration=None,
            cancelled=False,
            location=_booking_zoom(booking),
            description=booking.email,
            url="",
            transparent=False,
            event_type=BOOKING_EVENT_TYPE,
        )
        for booking in bookings
        if booking not in known
    ]
    return merged + extra


def _annotated(row: Row, bookings: list[Booking]) -> Row:
    if row.all_day:
        return row
    found = match(bookings, row.start, row.emails, row.title)
    if found is None:
        return row
    details = row.details
    if found.client_details and found.client_details not in details:
        details = plain_text(details + "\n" + found.client_details)
    return replace(
        row,
        details=details,
        payment_label=found.label,
        payment_state=found.state,
        visit_status=found.visit_status,
    )


def annotate(feed: Feed, bookings: list[Booking]) -> Feed:
    """Give every row that matches a booking its payment label and state."""
    if not bookings:
        return feed

    def one(row: Row | None) -> Row | None:
        return None if row is None else _annotated(row, bookings)

    def many(rows: list[Row]) -> list[Row]:
        return [_annotated(row, bookings) for row in rows]

    return replace(
        feed,
        events=many(feed.events),
        done=many(feed.done),
        tomorrow=many(feed.tomorrow),
        next=one(feed.next),
        following=one(feed.following),
    )


def agenda_with_bookings(events: list[IcalEvent], bookings: list[Booking], now: datetime) -> Feed:
    """today_agenda over the calendar plus missing bookings, annotated with payments."""
    return annotate(today_agenda(with_bookings(events, bookings), now), bookings)


class RowWire(TypedDict):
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


class FeedWire(TypedDict):
    date: str
    events: list[RowWire]
    done: list[RowWire]
    tomorrow: list[RowWire]
    next: RowWire | None
    live: bool
    following: RowWire | None
    next_label: str
    countdown: str
    error: str
    next_hour_label: str
    free_label: str


def _row_to_wire(row: Row) -> RowWire:  # pyrighter: edge
    return {
        "title": row.title,
        "time": row.time,
        "start": row.start,
        "end": row.end,
        "all_day": row.all_day,
        "status": row.status.value,
        "meeting": row.meeting,
        "location": row.location,
        "url": row.url,
        "link_kind": row.link_kind.value,
        "join_url": row.join_url,
        "details": row.details,
        "emails": row.emails,
        "phones": row.phones,
        "tomorrow": row.tomorrow,
        "payment_label": row.payment_label,
        "payment_state": row.payment_state,
        "visit_status": row.visit_status,
    }


def _feed_to_wire(feed: Feed) -> FeedWire:  # pyrighter: edge
    return {
        "date": feed.date,
        "events": [_row_to_wire(r) for r in feed.events],
        "done": [_row_to_wire(r) for r in feed.done],
        "tomorrow": [_row_to_wire(r) for r in feed.tomorrow],
        "next": _row_to_wire(feed.next) if feed.next is not None else None,
        "live": feed.live,
        "following": _row_to_wire(feed.following) if feed.following is not None else None,
        "next_label": feed.next_label,
        "countdown": feed.countdown,
        "error": feed.error,
        "next_hour_label": feed.next_hour_label,
        "free_label": feed.free_label,
    }


def main() -> None:
    """Print the feed for the current moment."""
    bookings = load_bookings()
    try:
        feed = agenda_with_bookings(parse_events(SOURCE.read_bytes()), bookings, datetime.now(timezone.utc))
    except FileNotFoundError:
        feed = (
            agenda_with_bookings([], bookings, datetime.now(timezone.utc))
            if bookings
            else _failure("Waiting for sync", "Waiting for the first calendar sync.")
        )
    except (OSError, ValueError):  # ParseError is a ValueError
        # Do not log calendar contents, private meeting URLs, or parser exceptions.
        feed = _failure("Calendar unavailable", "Calendar could not be read. The sync will retry.")
    print(json.dumps(_feed_to_wire(feed)))  # noqa: T201 -- stdout is the widget's feed


if __name__ == "__main__":
    main()
