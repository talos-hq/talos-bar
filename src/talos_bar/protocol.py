"""Versioned talos-bar-state/v1 schema contract, strict parser, and compatibility checks (#75).

Clients must treat this payload as extensible: unknown additive fields, unknown alert
severities, and unknown badge tones degrade gracefully rather than failing to render.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import TypeGuard, cast

PROTOCOL_ID = "talos-bar-state/v1"
SUPPORTED_MAJOR = 1
_SCHEMA_VER_RE = re.compile(r"^([0-9]+)\.([0-9]+)$")
_SEMVER_RE = re.compile(r"^([0-9]+)\.([0-9]+)\.([0-9]+)$")
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_ROLES = frozenset({"owner", "instructor"})
_SOURCES = frozenset({"booking", "calendar", "merged"})
_SOURCE_STATUSES = frozenset({"ok", "calendar_degraded", "offline"})
_KNOWN_SEVERITIES = frozenset({"info", "warn", "critical"})
_KNOWN_TONES = frozenset({"paid", "unpaid", "warn", "info", "neutral", "error"})


class ProtocolError(ValueError):
    """Raised when a payload violates the talos-bar-state/v1 contract."""


@dataclass(frozen=True, slots=True, order=True)
class Semver:
    """Parsed `<major>.<minor>.<patch>` semantic version."""

    major: int
    minor: int
    patch: int


@dataclass(frozen=True, slots=True)
class ClientUpdate:
    min_client_version: str
    recommended_client_version: str
    update_required: bool
    reason: str = ""
    release_url: str = ""


@dataclass(frozen=True, slots=True)
class Actor:
    role: str
    slug: str
    display_name: str
    tz: str
    accent_color: str


@dataclass(frozen=True, slots=True)
class Preferences:
    tz: str = ""
    accent_color: str = ""
    theme_mode: str = ""
    clock_zones: tuple[str, ...] = ()
    agenda_rows: int = 0


@dataclass(frozen=True, slots=True)
class Capabilities:
    agenda: bool = True
    alerts: bool = True
    deadlines: bool = False
    tasks: bool = False


@dataclass(frozen=True, slots=True)
class Badge:
    text: str
    tone: str
    color: str = ""
    tooltip: str = ""

    @property
    def normalized_tone(self) -> str:
        return self.tone if self.tone in _KNOWN_TONES else "neutral"


@dataclass(frozen=True, slots=True)
class Contacts:
    emails: tuple[str, ...] = ()
    phones: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AgendaItem:
    id: str
    source: str
    title: str
    start_utc: str
    end_utc: str
    all_day: bool
    meeting: bool
    opaque: bool
    location: str
    url: str
    link_kind: str
    join_url: str
    web_join_url: str
    details: str
    contacts: Contacts
    badges: tuple[Badge, ...]
    visit_status: str
    instructor_name: str
    booking_id: int | None = None
    session_block: Mapping[str, object] | None = None  # pyrighter: edge


@dataclass(frozen=True, slots=True)
class AgendaState:
    source_status: str
    source_detail: str = ""
    free_until_utc: str | None = None
    events: tuple[AgendaItem, ...] = ()
    tomorrow: tuple[AgendaItem, ...] = ()


@dataclass(frozen=True, slots=True)
class AlertItem:
    id: str
    severity: str
    label: str
    tooltip: str = ""
    action_url: str = ""
    sticky: bool = False

    @property
    def normalized_severity(self) -> str:
        return self.severity if self.severity in _KNOWN_SEVERITIES else "info"


class LaneStatus(Enum):
    """Whether an instructor takes bookings; a status this client doesn't know is OTHER."""

    ACTIVE = "active"
    COMPLIANCE_PAUSED = "compliance_paused"
    OTHER = ""

    @classmethod
    def parse(cls, raw: str) -> LaneStatus:
        try:
            return cls(raw)
        except ValueError:
            return cls.OTHER


class ActorRole(Enum):
    OWNER = "owner"
    INSTRUCTOR = "instructor"

    @classmethod
    def parse(cls, raw: str) -> ActorRole:
        """An unknown role gets the lesser one."""
        try:
            return cls(raw)
        except ValueError:
            return cls.INSTRUCTOR


@dataclass(frozen=True, slots=True)
class InstructorLane:
    """Another instructor and their sessions (`sections.instructors`, schema 1.1)."""

    slug: str
    display_name: str
    status: LaneStatus
    accent_color: str
    events: tuple[AgendaItem, ...] = ()


def _empty_sections() -> Mapping[str, object]:  # pyrighter: edge
    return {}


@dataclass(frozen=True, slots=True)
class RemoteState:
    protocol: str
    schema_version: str
    version: str
    generated_at: str
    server_now_utc: str
    ttl_seconds: int
    actor: Actor
    capabilities: Capabilities
    agenda: AgendaState
    alerts: tuple[AlertItem, ...] = ()
    client_update: ClientUpdate | None = None
    preferences: Preferences | None = None
    sections: Mapping[str, object] = field(default_factory=_empty_sections)  # pyrighter: edge


@dataclass(frozen=True, slots=True)
class CompatibilityResult:
    update_required: bool
    update_available: bool
    major_incompatible: bool
    recommended_version: str
    reason: str
    release_url: str


@dataclass(frozen=True, slots=True)
class _JsonObject:  # pyrighter: edge
    """Boundary reader wrapping a decoded JSON mapping."""

    data: Mapping[str, object]  # pyrighter: edge

    @classmethod
    def from_raw(cls, value: object) -> _JsonObject | None:
        if not isinstance(value, Mapping):
            return None
        raw = cast("Mapping[object, object]", value)
        if not all(isinstance(k, str) for k in raw):
            return None
        return cls(cast("Mapping[str, object]", raw))

    def field(self, key: str) -> object:
        return self.data.get(key)

    def str_or(self, key: str, default: str = "") -> str:
        val = self.data.get(key)
        return val if isinstance(val, str) else default

    def bool_or(self, key: str, default: bool = False) -> bool:
        val = self.data.get(key)
        return val if isinstance(val, bool) else default

    def int_or(self, key: str, default: int = 0) -> int:
        val = self.data.get(key)
        return val if _is_int(val) else default

    def opt_int(self, key: str) -> int | None:
        val = self.data.get(key)
        return val if _is_int(val) else None

    def obj(self, key: str) -> _JsonObject | None:
        return _JsonObject.from_raw(self.data.get(key))

    def items(self, key: str) -> list[object] | None:
        val = self.data.get(key)
        return cast("list[object]", val) if isinstance(val, list) else None


def _is_iso_datetime(value: object) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _is_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def load_schema(path: Path) -> Mapping[str, object]:  # pyrighter: edge
    """Load and structurally verify the talos-bar-state/v1 JSON Schema file."""
    loaded = cast("object", json.loads(path.read_text(encoding="utf-8")))
    doc = _JsonObject.from_raw(loaded)
    if doc is None:
        raise ProtocolError("Schema document must be a JSON object")
    if doc.field("$schema") != "https://json-schema.org/draft/2020-12/schema":
        raise ProtocolError("Schema must declare JSON Schema Draft 2020-12")
    if doc.obj("properties") is None:
        raise ProtocolError("Schema must define properties")
    return doc.data


def _validate_agenda_item(raw: object, prefix: str, errors: list[str]) -> None:
    item = _JsonObject.from_raw(raw)
    if item is None:
        errors.append(f"{prefix}: must be an object")
        return
    for key in ("id", "title"):
        val = item.field(key)
        if not isinstance(val, str) or not val:
            errors.append(f"{prefix}.{key}: must be a non-empty string")
    if item.field("source") not in _SOURCES:
        errors.append(f"{prefix}.source: must be one of {sorted(_SOURCES)}")
    for key in ("start_utc", "end_utc"):
        if not _is_iso_datetime(item.field(key)):
            errors.append(f"{prefix}.{key}: must be ISO-8601 date-time")
    for key in ("all_day", "meeting", "opaque"):
        if not isinstance(item.field(key), bool):
            errors.append(f"{prefix}.{key}: must be boolean")
    for key in (
        "location",
        "url",
        "link_kind",
        "join_url",
        "web_join_url",
        "details",
        "visit_status",
        "instructor_name",
    ):
        if not isinstance(item.field(key), str):
            errors.append(f"{prefix}.{key}: must be string")
    contacts = item.obj("contacts")
    if contacts is None:
        errors.append(f"{prefix}.contacts: must be an object")
    else:
        for ck in ("emails", "phones"):
            vals = contacts.items(ck)
            if vals is None or not all(isinstance(v, str) for v in vals):
                errors.append(f"{prefix}.contacts.{ck}: must be list of strings")
    badges = item.items("badges")
    if badges is None:
        errors.append(f"{prefix}.badges: must be a list")
    else:
        for idx, b_raw in enumerate(badges):
            b = _JsonObject.from_raw(b_raw)
            if b is None:
                errors.append(f"{prefix}.badges[{idx}]: must be an object")
                continue
            for bk in ("text", "tone"):
                bv = b.field(bk)
                if not isinstance(bv, str) or not bv:
                    errors.append(f"{prefix}.badges[{idx}].{bk}: must be non-empty string")
    bid = item.field("booking_id")
    if bid is not None and not _is_int(bid):
        errors.append(f"{prefix}.booking_id: must be integer or null")
    sblock = item.field("session_block")
    if sblock is not None and _JsonObject.from_raw(sblock) is None:
        errors.append(f"{prefix}.session_block: must be object or null")


def validate_state_dict(raw: object) -> list[str]:
    """Validate a decoded JSON value against the talos-bar-state/v1 schema."""
    errors: list[str] = []
    doc = _JsonObject.from_raw(raw)
    if doc is None:
        return ["root: must be a JSON object"]
    if doc.field("protocol") != PROTOCOL_ID:
        errors.append(f"protocol: must equal {PROTOCOL_ID!r}")
    sv = doc.field("schema_version")
    if not isinstance(sv, str) or not _SCHEMA_VER_RE.fullmatch(sv):
        errors.append("schema_version: must match '<major>.<minor>'")
    ver = doc.field("version")
    if not isinstance(ver, str) or not (8 <= len(ver) <= 128):
        errors.append("version: must be string of length 8..128")
    for tk in ("generated_at", "server_now_utc"):
        if not _is_iso_datetime(doc.field(tk)):
            errors.append(f"{tk}: must be ISO-8601 date-time")
    ttl = doc.opt_int("ttl_seconds")
    if ttl is None or not (15 <= ttl <= 86400):
        errors.append("ttl_seconds: must be integer in 15..86400")

    cu_raw = doc.field("client_update")
    if cu_raw is not None:
        cu = _JsonObject.from_raw(cu_raw)
        if cu is None:
            errors.append("client_update: must be object or null")
        else:
            for vk in ("min_client_version", "recommended_client_version"):
                vv = cu.field(vk)
                if not isinstance(vv, str) or not _SEMVER_RE.fullmatch(vv):
                    errors.append(f"client_update.{vk}: must be semver '<x>.<y>.<z>'")
            if not isinstance(cu.field("update_required"), bool):
                errors.append("client_update.update_required: must be boolean")

    actor = doc.obj("actor")
    if actor is None:
        errors.append("actor: must be an object")
    else:
        if actor.field("role") not in _ROLES:
            errors.append(f"actor.role: must be one of {sorted(_ROLES)}")
        for ak in ("slug", "display_name", "tz"):
            av = actor.field(ak)
            if not isinstance(av, str) or not av:
                errors.append(f"actor.{ak}: must be non-empty string")
        ac = actor.field("accent_color")
        if not isinstance(ac, str) or not _HEX_COLOR_RE.fullmatch(ac):
            errors.append("actor.accent_color: must match '#RRGGBB'")

    prefs_raw = doc.field("preferences")
    if prefs_raw is not None:
        prefs = _JsonObject.from_raw(prefs_raw)
        if prefs is None:
            errors.append("preferences: must be object or null")
        else:
            p_color = prefs.field("accent_color")
            if p_color is not None and (not isinstance(p_color, str) or not _HEX_COLOR_RE.fullmatch(p_color)):
                errors.append("preferences.accent_color: must match '#RRGGBB'")
            p_rows_raw = prefs.field("agenda_rows")
            if p_rows_raw is not None:
                p_rows = prefs.opt_int("agenda_rows")
                if p_rows is None or not (1 <= p_rows <= 50):
                    errors.append("preferences.agenda_rows: must be integer in 1..50")

    caps = doc.obj("capabilities")
    if caps is None:
        errors.append("capabilities: must be an object")
    else:
        for ck in ("agenda", "alerts"):
            if not isinstance(caps.field(ck), bool):
                errors.append(f"capabilities.{ck}: must be boolean")

    agenda = doc.obj("agenda")
    if agenda is None:
        errors.append("agenda: must be an object")
    else:
        if agenda.field("source_status") not in _SOURCE_STATUSES:
            errors.append(f"agenda.source_status: must be one of {sorted(_SOURCE_STATUSES)}")
        free_until = agenda.field("free_until_utc")
        if free_until is not None and not _is_iso_datetime(free_until):
            errors.append("agenda.free_until_utc: must be ISO-8601 date-time or null")
        for list_key in ("events", "tomorrow"):
            items = agenda.items(list_key)
            if items is None:
                errors.append(f"agenda.{list_key}: must be a list")
            else:
                for idx, entry in enumerate(items):
                    _validate_agenda_item(entry, f"agenda.{list_key}[{idx}]", errors)

    alerts = doc.items("alerts")
    if alerts is None:
        errors.append("alerts: must be a list")
    else:
        for idx, a_raw in enumerate(alerts):
            a = _JsonObject.from_raw(a_raw)
            if a is None:
                errors.append(f"alerts[{idx}]: must be an object")
                continue
            for ak in ("id", "severity", "label"):
                av = a.field(ak)
                if not isinstance(av, str) or not av:
                    errors.append(f"alerts[{idx}].{ak}: must be non-empty string")
    return errors


def _parse_agenda_item(raw: object) -> AgendaItem:
    item = _JsonObject.from_raw(raw)
    assert item is not None
    c_obj = item.obj("contacts")
    emails = tuple(v for v in (c_obj.items("emails") or [] if c_obj else []) if isinstance(v, str))
    phones = tuple(v for v in (c_obj.items("phones") or [] if c_obj else []) if isinstance(v, str))
    badges: list[Badge] = []
    for b_raw in item.items("badges") or []:
        b = _JsonObject.from_raw(b_raw)
        if b is not None:
            badges.append(
                Badge(
                    text=b.str_or("text"),
                    tone=b.str_or("tone"),
                    color=b.str_or("color"),
                    tooltip=b.str_or("tooltip"),
                )
            )
    sblock_obj = item.obj("session_block")
    return AgendaItem(
        id=item.str_or("id"),
        source=item.str_or("source"),
        title=item.str_or("title"),
        start_utc=item.str_or("start_utc"),
        end_utc=item.str_or("end_utc"),
        all_day=item.bool_or("all_day"),
        meeting=item.bool_or("meeting"),
        opaque=item.bool_or("opaque"),
        location=item.str_or("location"),
        url=item.str_or("url"),
        link_kind=item.str_or("link_kind"),
        join_url=item.str_or("join_url"),
        web_join_url=item.str_or("web_join_url"),
        details=item.str_or("details"),
        contacts=Contacts(emails=emails, phones=phones),
        badges=tuple(badges),
        visit_status=item.str_or("visit_status"),
        instructor_name=item.str_or("instructor_name"),
        booking_id=item.opt_int("booking_id"),
        session_block=sblock_obj.data if sblock_obj is not None else None,
    )


def parse_state(raw: object) -> RemoteState:
    """Validate and parse a talos-bar-state/v1 JSON object into typed dataclasses."""
    errors = validate_state_dict(raw)
    if errors:
        raise ProtocolError("; ".join(errors))
    doc = _JsonObject.from_raw(raw)
    assert doc is not None
    actor_d = doc.obj("actor")
    assert actor_d is not None
    caps_d = doc.obj("capabilities")
    assert caps_d is not None
    agenda_d = doc.obj("agenda")
    assert agenda_d is not None

    cu_d = doc.obj("client_update")
    client_update = (
        ClientUpdate(
            min_client_version=cu_d.str_or("min_client_version"),
            recommended_client_version=cu_d.str_or("recommended_client_version"),
            update_required=cu_d.bool_or("update_required"),
            reason=cu_d.str_or("reason"),
            release_url=cu_d.str_or("release_url"),
        )
        if cu_d is not None
        else None
    )

    prefs_d = doc.obj("preferences")
    preferences: Preferences | None = None
    if prefs_d is not None:
        cz = tuple(v for v in (prefs_d.items("clock_zones") or []) if isinstance(v, str))
        preferences = Preferences(
            tz=prefs_d.str_or("tz"),
            accent_color=prefs_d.str_or("accent_color"),
            theme_mode=prefs_d.str_or("theme_mode"),
            clock_zones=cz,
            agenda_rows=prefs_d.int_or("agenda_rows"),
        )

    free_until = agenda_d.field("free_until_utc")
    agenda = AgendaState(
        source_status=agenda_d.str_or("source_status"),
        source_detail=agenda_d.str_or("source_detail"),
        free_until_utc=free_until if isinstance(free_until, str) else None,
        events=tuple(_parse_agenda_item(e) for e in (agenda_d.items("events") or [])),
        tomorrow=tuple(_parse_agenda_item(e) for e in (agenda_d.items("tomorrow") or [])),
    )

    alerts: list[AlertItem] = []
    for a_raw in doc.items("alerts") or []:
        a = _JsonObject.from_raw(a_raw)
        if a is not None:
            alerts.append(
                AlertItem(
                    id=a.str_or("id"),
                    severity=a.str_or("severity"),
                    label=a.str_or("label"),
                    tooltip=a.str_or("tooltip"),
                    action_url=a.str_or("action_url"),
                    sticky=a.bool_or("sticky"),
                )
            )

    sections_obj = doc.obj("sections")
    return RemoteState(
        protocol=doc.str_or("protocol"),
        schema_version=doc.str_or("schema_version"),
        version=doc.str_or("version"),
        generated_at=doc.str_or("generated_at"),
        server_now_utc=doc.str_or("server_now_utc"),
        ttl_seconds=doc.int_or("ttl_seconds"),
        actor=Actor(
            role=actor_d.str_or("role"),
            slug=actor_d.str_or("slug"),
            display_name=actor_d.str_or("display_name"),
            tz=actor_d.str_or("tz"),
            accent_color=actor_d.str_or("accent_color"),
        ),
        capabilities=Capabilities(
            agenda=caps_d.bool_or("agenda", True),
            alerts=caps_d.bool_or("alerts", True),
            deadlines=caps_d.bool_or("deadlines", False),
            tasks=caps_d.bool_or("tasks", False),
        ),
        agenda=agenda,
        alerts=tuple(alerts),
        client_update=client_update,
        preferences=preferences,
        sections=sections_obj.data if sections_obj is not None else {},
    )


def instructor_lanes(state: RemoteState) -> tuple[InstructorLane, ...]:
    """The other instructors, for the owner only; a malformed lane or session is skipped."""
    if ActorRole.parse(state.actor.role) is not ActorRole.OWNER:
        return ()
    lanes: list[InstructorLane] = []
    for raw in _JsonObject(state.sections).items("instructors") or []:
        lane = _JsonObject.from_raw(raw)
        name = lane.str_or("display_name").strip() if lane is not None else ""
        if lane is None or not name:
            continue
        events: list[AgendaItem] = []
        for entry in lane.items("events") or []:
            errors: list[str] = []
            _validate_agenda_item(entry, "event", errors)
            if not errors:
                events.append(_parse_agenda_item(entry))
        color = lane.str_or("accent_color")
        lanes.append(
            InstructorLane(
                slug=lane.str_or("slug") or name,
                display_name=name,
                status=LaneStatus.parse(lane.str_or("status")),
                accent_color=color if _HEX_COLOR_RE.fullmatch(color) else "",
                events=tuple(events),
            )
        )
    return tuple(lanes)


def parse_state_json(raw_json: str) -> RemoteState:
    """Decode JSON text and validate/parse it as a talos-bar-state/v1 payload."""
    try:
        loaded = cast("object", json.loads(raw_json))
    except ValueError as err:
        raise ProtocolError(f"invalid JSON: {err}") from err
    return parse_state(loaded)


def parse_semver(version: str) -> Semver | None:
    m = _SEMVER_RE.fullmatch(version.strip())
    if not m:
        return None
    return Semver(int(m.group(1)), int(m.group(2)), int(m.group(3)))


def schema_major(schema_version: str) -> int | None:
    m = _SCHEMA_VER_RE.fullmatch(schema_version.strip())
    return int(m.group(1)) if m else None


def check_compatibility(
    state: RemoteState,
    *,
    current_client_version: str,
    supported_major: int = SUPPORTED_MAJOR,
) -> CompatibilityResult:
    """Evaluate whether the running Talos Bar binary needs an update for this server state."""
    major = schema_major(state.schema_version)
    major_incompat = major is None or major > supported_major
    cur = parse_semver(current_client_version) or Semver(0, 0, 0)
    cu = state.client_update
    min_ver = parse_semver(cu.min_client_version) if cu else None
    rec_ver = parse_semver(cu.recommended_client_version) if cu else None
    below_min = bool(min_ver is not None and cur < min_ver)
    update_required = major_incompat or below_min or bool(cu and cu.update_required)
    update_available = update_required or bool(rec_ver is not None and cur < rec_ver)
    recommended = cu.recommended_client_version if cu else ""
    release_url = cu.release_url if cu else ""
    reason = cu.reason if (cu and cu.reason) else ""
    if not reason:
        if major_incompat:
            reason = f"Server schema {state.schema_version} requires a newer Talos Bar binary."
        elif below_min and cu is not None:
            reason = (
                f"Server requires Talos Bar >= {cu.min_client_version} (running {current_client_version})."
            )
    return CompatibilityResult(
        update_required=update_required,
        update_available=update_available,
        major_incompatible=major_incompat,
        recommended_version=recommended,
        reason=reason,
        release_url=release_url,
    )
