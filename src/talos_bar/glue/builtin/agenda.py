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
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import TypedDict, cast

from talos_bar import booking_payments, remote_config, remote_state
from talos_bar.glue import Context, Output, action, every, item, poke, popup, run, run_script

CMD = os.environ.get("TALOS_BAR_AGENDA_CMD", "")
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


# The pill colours for a booking's payment state; other states get no pill.
BADGE_COLORS = {"paid": "#2ecc71", "unpaid": "#f5c518"}


# Shown instead of a payment pill when the booking feed is not connected (#54), so a
# missing or rejected key is visible instead of looking like "no payment info".
OFFLINE_COLOR = "#8a8a8a"


def payments_offline() -> str:
    """Why the booking/remote feed is offline ("no key", ...), or "" when it is fine."""
    if REMOTE_MODE:
        state, reason = remote_state.status()
        return reason if state == "offline" else ""
    state, reason = booking_payments.status()
    return reason if state == "offline" else ""


def badge(row: Row | None) -> tuple[str, str]:
    """``(text, colour)`` of a row's payment pill, or ``("", "")``."""
    if row is None:
        return "", ""
    color = BADGE_COLORS.get(row.get("payment_state", ""), "")
    return (row.get("payment_label", "") or "", color) if color else ("", "")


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


def bar_badge(a: Agenda) -> tuple[str, str]:
    """``(text, colour)`` of the bar cell's payment pill, or ``("", "")``.

    During a call ``next`` is the meeting in progress while the cell's text ends with
    the *following* slot's time ("On call │ Next 1h: booked at 1:00 PM"), so a bare
    pill read as that later meeting's payment (#61). It says "Now:" instead.
    """
    row = a.get("next")
    text, color = badge(row)
    if row and (visit := row.get("visit_status")):
        text = f"{visit} · {text}" if text else visit
    if text and a.get("live"):
        text = f"Now: {text}"
    return text, color


class AgendaPopup(Agenda):
    component: str
    payments_offline: str


def _zoom_app_installed() -> bool:
    """Whether something handles zoommtg:// links (the Zoom desktop app)."""
    if not shutil.which("xdg-mime"):
        return True  # can't tell; keep the app links
    handler = run(["xdg-mime", "query", "default", "x-scheme-handler/zoommtg"], timeout=5)
    return bool(handler.strip())


def _fetch(ctx: Context) -> Agenda:
    if REMOTE_MODE:
        st = remote_state.current_state()
        if st is not None:
            agenda = cast("Agenda", remote_state.project_agenda(st))
        else:
            agenda = cast(
                "Agenda",
                {
                    "date": "",
                    "events": [],
                    "done": [],
                    "tomorrow": [],
                    "next": None,
                    "live": False,
                    "following": None,
                    "next_label": "",
                    "countdown": "",
                    "next_hour_label": "",
                    "free_label": "Connecting to remote state…",
                    "error": "",
                },
            )
    else:
        raw = run([CMD], timeout=25) if CMD else run_script("calendar_agenda")
        agenda = cast("Agenda", json.loads(raw or "{}"))
    zoom_app = ctx.cache.get("zoom_app")
    if not isinstance(zoom_app, bool):
        zoom_app = ctx.cache["zoom_app"] = _zoom_app_installed()
    if not zoom_app:
        # Without the Zoom app a zoommtg:// link does nothing; use the web link.
        rows = [*agenda.get("events", []), *agenda.get("done", []), *agenda.get("tomorrow", [])]
        rows += [row for row in (agenda.get("next"), agenda.get("following")) if row]
        for row in rows:
            row["join_url"] = ""
    ctx.cache["agenda"] = agenda
    return agenda


def _hm(epoch: float) -> str:
    return f"{datetime.fromtimestamp(epoch):%I:%M %p}".lstrip("0")


def bar_text(a: Agenda) -> str:
    """The bar cell's text for a feed."""
    nxt, following = a.get("next"), a.get("following")
    # A bare clock time reads as "starting now"; say how far off it is.
    next_hour = a.get("next_hour_label")
    free = a.get("free_label", "")
    upcoming = f"Next {_hm(nxt['start'])} · {a.get('countdown', '')}".rstrip(" ·") if nxt else ""
    if a.get("live"):
        text = f"On call  │  {next_hour}" if next_hour else "In progress"
    elif free:
        # A break leads with the fact that it is one (#58). Its length is the
        # countdown already in `upcoming` (the gap ends where that event
        # starts), so only the gap with nothing after it spells its own label.
        text = f"Free  │  {upcoming}" if upcoming else free
    else:
        text = upcoming or "—"
    if following and not next_hour:
        text += f"  │  Next {_hm(following['start'])}"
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
        a = _fetch(ctx)
        out: Output = {"text": bar_text(a), "icon": "view-calendar-agenda"}
        pill, color = bar_badge(a)
        offline = payments_offline()
        if pill and not offline:
            out["badge"], out["badge_color"] = pill, color
        elif offline:
            out["badge"], out["badge_color"] = "payments offline", OFFLINE_COLOR
            out["tooltip"] = f"Booking payments offline: {offline}"
        if a.get("live"):
            out["dot"] = "#e5322d"
        return out

    @popup("agenda", hover=True)
    def agenda(ctx: Context) -> AgendaPopup:
        cached = ctx.cache.get("agenda")
        a = cast("Agenda", cached) if isinstance(cached, dict) else _fetch(ctx)
        return {**a, "payments_offline": payments_offline(), "component": "Agenda.qml"}

    @action("agenda", "open_calendar")
    def open_calendar(ctx: Context, payload: str) -> None:
        # KOrganizer on KDE; elsewhere Google Calendar in the browser.
        if shutil.which("kioclient"):
            subprocess.Popen(["kioclient", "exec", "org.kde.korganizer.desktop"])
        elif shutil.which("xdg-open"):
            subprocess.Popen(["xdg-open", "https://calendar.google.com"])
