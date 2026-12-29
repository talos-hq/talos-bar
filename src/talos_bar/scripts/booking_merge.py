"""Booking payment status for the agenda, from the cache talos_bar.booking_payments writes.

Standard library only: calendar_agenda imports it as a sibling, and the Rust bar runs that
script with a bare interpreter. Never logs booking contents.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import cast

from _env import EnvKey, get_path

# A calendar event and a booking are the same meeting when they start this close.
MATCH_WINDOW_SECONDS = 5 * 60
# Ignore a cache nothing has refreshed for this long: the feed is not running.
STALE_SECONDS = 24 * 60 * 60
CANCELLED = frozenset({"cancelled", "canceled", "rejected", "declined"})
PAID_LABEL = "$Paid"
UNPAID_LABEL = "unpaid"


class PaymentState(Enum):
    """Normalized booking payment classification."""

    PAID = "paid"
    UNPAID = "unpaid"
    OTHER = "other"


class ActorRole(Enum):
    """Authenticated actor role attached to a booking snapshot."""

    OWNER = "owner"
    INSTRUCTOR = "instructor"


def cache_path() -> Path:
    """``$XDG_CACHE_HOME/talos-bar/bookings.json`` (``~/.cache`` by default)."""
    base = get_path(EnvKey.XDG_CACHE_HOME, Path.home() / ".cache")
    return base / "talos-bar" / "bookings.json"


@dataclass(frozen=True, slots=True)
class Booking:
    """One booking from /api/bar/bookings, with the fields the agenda uses."""

    id: str
    start: float
    end: float
    name: str
    email: str
    event_type: str
    status: str
    label: str
    state: str
    visit_status: str = ""
    zoom_join_url: str = ""
    client_details: str = ""
    instructor_id: int | None = None
    instructor_name: str = ""


def _as_mapping(value: object) -> Mapping[str, object] | None:  # pyrighter: edge
    if not isinstance(value, Mapping):
        return None
    raw = cast("Mapping[object, object]", value)
    if not all(isinstance(k, str) for k in raw):
        return None
    return cast("Mapping[str, object]", raw)


def _as_list(value: object) -> list[object] | None:
    if not isinstance(value, list):
        return None
    return cast("list[object]", value)


def _str(raw: Mapping[str, object], key: str) -> str:  # pyrighter: edge
    val = raw.get(key)
    return "" if val is None else str(val)


def _optional_int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _epoch(value: object) -> float | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp()


@dataclass(frozen=True, slots=True)
class PaymentClassification:
    """Classified payment label and normalized state."""

    label: str
    state: PaymentState


def parse_payment(raw: Mapping[str, object]) -> PaymentClassification:  # pyrighter: edge
    label = _str(raw, "payment_label").strip()
    status = _str(raw, "payment_status").strip().lower()
    if raw.get("paid") is True or label == PAID_LABEL:
        return PaymentClassification(PAID_LABEL, PaymentState.PAID)
    if label.lower() == UNPAID_LABEL or (not label and status == UNPAID_LABEL):
        return PaymentClassification(UNPAID_LABEL, PaymentState.UNPAID)
    return PaymentClassification(label or status, PaymentState.OTHER)


def payment_state(raw: Mapping[str, object]) -> tuple[str, str]:  # pyrighter: edge
    """Return ``(payment_label, payment_state)`` for one booking.

    ``paid: true`` (or the server's "$Paid" label) is "paid"; an "unpaid" label or
    payment_status is "unpaid"; anything else (waived, refunded, ...) is "other".
    """
    classified = parse_payment(raw)
    return classified.label, classified.state.value


def event_type_title(value: object) -> str:  # pyrighter: edge
    """The server sends ``{"slug", "title"}``; a bare string is accepted too."""
    obj = _as_mapping(value)
    if obj is not None:
        title = obj.get("title") or obj.get("slug")
        return str(title or "").strip()
    return str(value or "").strip() if isinstance(value, str) else ""


def _parse_booking(raw: Mapping[str, object]) -> Booking | None:  # pyrighter: edge
    start, end = _epoch(raw.get("start_utc")), _epoch(raw.get("end_utc"))
    if start is None:
        return None
    status = _str(raw, "status").lower()
    if status in CANCELLED:
        return None
    classified = parse_payment(raw)
    label = classified.label
    pay_state = classified.state
    if raw.get("payment_scope") == "reservation":
        suffix = pay_state.value if pay_state in (PaymentState.PAID, PaymentState.UNPAID) else label
        label = "Reservation " + suffix
    visit = _str(raw, "visit_status")
    raw_inst_name = raw.get("instructor_name")
    instructor_name = raw_inst_name.strip() if isinstance(raw_inst_name, str) else ""
    return Booking(
        id=_str(raw, "id"),
        start=start,
        end=end if end is not None and end > start else start + 1800,
        name=_str(raw, "name").strip(),
        email=_str(raw, "email").strip().lower(),
        event_type=event_type_title(raw.get("event_type")),
        status=status,
        label=label,
        state=pay_state.value,
        zoom_join_url=_str(raw, "zoom_join_url"),
        client_details=_str(raw, "client_details"),
        visit_status=visit if visit in ("New", "Returning") else "",
        instructor_id=_optional_int(raw.get("instructor_id")),
        instructor_name=instructor_name,
    )


def parse_bookings(snapshot: object) -> list[Booking]:
    """The usable bookings in a snapshot; malformed entries are skipped."""
    doc = _as_mapping(snapshot)
    if doc is None:
        return []
    entries = _as_list(doc.get("bookings"))
    if entries is None:
        return []
    out: list[Booking] = []
    for entry in entries:
        raw = _as_mapping(entry)
        if raw is None:
            continue
        parsed = _parse_booking(raw)
        if parsed is not None:
            out.append(parsed)
    actor = _as_mapping(doc.get("actor"))
    if actor is not None:
        role_raw = _str(actor, "role").strip().lower()
        if role_raw == ActorRole.OWNER.value:
            return [b for b in out if b.instructor_id is None]
        if role_raw == ActorRole.INSTRUCTOR.value:
            actor_inst_id = _optional_int(actor.get("instructor_id"))
            if actor_inst_id is None:
                return []
            return [b for b in out if b.instructor_id == actor_inst_id]
    else:
        has_owner = any(b.instructor_id is None for b in out)
        has_instructor = any(b.instructor_id is not None for b in out)
        if has_owner and has_instructor:
            return [b for b in out if b.instructor_id is None]
    return out


def parse_bookings_json(raw_json: str) -> list[Booking]:
    """Decode JSON text and parse usable bookings."""
    loaded = cast("object", json.loads(raw_json))
    return parse_bookings(loaded)


def load_bookings(path: Path | None = None, now: float | None = None) -> list[Booking]:
    """Bookings from the cache file; none when it is missing, unreadable or stale."""
    path = path or cache_path()
    try:
        if (now if now is not None else time.time()) - path.stat().st_mtime > STALE_SECONDS:
            return []
        return parse_bookings_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def match(bookings: list[Booking], start: float, emails: list[str], title: str) -> Booking | None:
    """The booking for an event starting at ``start``: by attendee email first, then by name.

    Both need the start within MATCH_WINDOW_SECONDS; the closest start wins.
    """
    near = [b for b in bookings if abs(b.start - start) <= MATCH_WINDOW_SECONDS]
    lowered = {e.lower() for e in emails}
    by_email = [b for b in near if b.email and b.email in lowered]
    folded = title.casefold()
    pool = by_email or [b for b in near if b.name and b.name.casefold() in folded]
    return min(pool, key=lambda b: abs(b.start - start), default=None)


def booking_title(booking: Booking) -> str:
    """The title a booking missing from the calendar is shown under."""
    who = booking.name or booking.email or "Booking"
    return f"{booking.event_type}: {who}" if booking.event_type else who
