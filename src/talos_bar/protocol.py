"""Versioned talos-bar-state/v1 schema contract, strict parser, and compatibility checks (#75).

Clients must treat this payload as extensible: unknown additive fields, unknown alert
severities, and unknown badge tones degrade gracefully rather than failing to render.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import cast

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
    session_block: dict[str, object] | None = None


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
    sections: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CompatibilityResult:
    update_required: bool
    update_available: bool
    major_incompatible: bool
    recommended_version: str
    reason: str
    release_url: str


def _as_dict(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None
    raw = cast(dict[object, object], value)
    if not all(isinstance(k, str) for k in raw):
        return None
    return cast(dict[str, object], raw)


def _as_list(value: object) -> list[object] | None:
    if not isinstance(value, list):
        return None
    return cast(list[object], value)


def _is_iso_datetime(value: object) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def load_schema(path: Path) -> dict[str, object]:
    """Load and structurally verify the talos-bar-state/v1 JSON Schema file."""
    loaded = cast("object", json.loads(path.read_text(encoding="utf-8")))
    doc = _as_dict(loaded)
    if doc is None:
        raise ProtocolError("Schema document must be a JSON object")
    if doc.get("$schema") != "https://json-schema.org/draft/2020-12/schema":
        raise ProtocolError("Schema must declare JSON Schema Draft 2020-12")
    if not isinstance(doc.get("properties"), dict):
        raise ProtocolError("Schema must define properties")
    return doc


def _validate_agenda_item(raw: object, prefix: str, errors: list[str]) -> None:
    item = _as_dict(raw)
    if item is None:
        errors.append(f"{prefix}: must be an object")
        return
    for key in ("id", "title"):
        val = item.get(key)
        if not isinstance(val, str) or not val:
            errors.append(f"{prefix}.{key}: must be a non-empty string")
    if item.get("source") not in _SOURCES:
        errors.append(f"{prefix}.source: must be one of {sorted(_SOURCES)}")
    for key in ("start_utc", "end_utc"):
        if not _is_iso_datetime(item.get(key)):
            errors.append(f"{prefix}.{key}: must be ISO-8601 date-time")
    for key in ("all_day", "meeting", "opaque"):
        if not isinstance(item.get(key), bool):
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
        if not isinstance(item.get(key), str):
            errors.append(f"{prefix}.{key}: must be string")
    contacts = _as_dict(item.get("contacts"))
    if contacts is None:
        errors.append(f"{prefix}.contacts: must be an object")
    else:
        for ck in ("emails", "phones"):
            vals = _as_list(contacts.get(ck))
            if vals is None or not all(isinstance(v, str) for v in vals):
                errors.append(f"{prefix}.contacts.{ck}: must be list of strings")
    badges = _as_list(item.get("badges"))
    if badges is None:
        errors.append(f"{prefix}.badges: must be a list")
    else:
        for idx, b_raw in enumerate(badges):
            b = _as_dict(b_raw)
            if b is None:
                errors.append(f"{prefix}.badges[{idx}]: must be an object")
                continue
            for bk in ("text", "tone"):
                bv = b.get(bk)
                if not isinstance(bv, str) or not bv:
                    errors.append(f"{prefix}.badges[{idx}].{bk}: must be non-empty string")
    bid = item.get("booking_id")
    if bid is not None and not _is_int(bid):
        errors.append(f"{prefix}.booking_id: must be integer or null")
    sblock = item.get("session_block")
    if sblock is not None and _as_dict(sblock) is None:
        errors.append(f"{prefix}.session_block: must be object or null")


def validate_state_dict(raw: object) -> list[str]:
    """Validate a decoded JSON value against the talos-bar-state/v1 schema."""
    errors: list[str] = []
    doc = _as_dict(raw)
    if doc is None:
        return ["root: must be a JSON object"]
    if doc.get("protocol") != PROTOCOL_ID:
        errors.append(f"protocol: must equal {PROTOCOL_ID!r}")
    sv = doc.get("schema_version")
    if not isinstance(sv, str) or not _SCHEMA_VER_RE.fullmatch(sv):
        errors.append("schema_version: must match '<major>.<minor>'")
    ver = doc.get("version")
    if not isinstance(ver, str) or not (8 <= len(ver) <= 128):
        errors.append("version: must be string of length 8..128")
    for tk in ("generated_at", "server_now_utc"):
        if not _is_iso_datetime(doc.get(tk)):
            errors.append(f"{tk}: must be ISO-8601 date-time")
    ttl = doc.get("ttl_seconds")
    if not _is_int(ttl) or not (15 <= cast(int, ttl) <= 86400):
        errors.append("ttl_seconds: must be integer in 15..86400")

    cu_raw = doc.get("client_update")
    if cu_raw is not None:
        cu = _as_dict(cu_raw)
        if cu is None:
            errors.append("client_update: must be object or null")
        else:
            for vk in ("min_client_version", "recommended_client_version"):
                vv = cu.get(vk)
                if not isinstance(vv, str) or not _SEMVER_RE.fullmatch(vv):
                    errors.append(f"client_update.{vk}: must be semver '<x>.<y>.<z>'")
            if not isinstance(cu.get("update_required"), bool):
                errors.append("client_update.update_required: must be boolean")

    actor = _as_dict(doc.get("actor"))
    if actor is None:
        errors.append("actor: must be an object")
    else:
        if actor.get("role") not in _ROLES:
            errors.append(f"actor.role: must be one of {sorted(_ROLES)}")
        for ak in ("slug", "display_name", "tz"):
            av = actor.get(ak)
            if not isinstance(av, str) or not av:
                errors.append(f"actor.{ak}: must be non-empty string")
        ac = actor.get("accent_color")
        if not isinstance(ac, str) or not _HEX_COLOR_RE.fullmatch(ac):
            errors.append("actor.accent_color: must match '#RRGGBB'")

    prefs_raw = doc.get("preferences")
    if prefs_raw is not None:
        prefs = _as_dict(prefs_raw)
        if prefs is None:
            errors.append("preferences: must be object or null")
        else:
            p_color = prefs.get("accent_color")
            if p_color is not None and (not isinstance(p_color, str) or not _HEX_COLOR_RE.fullmatch(p_color)):
                errors.append("preferences.accent_color: must match '#RRGGBB'")
            p_rows = prefs.get("agenda_rows")
            if p_rows is not None and (not _is_int(p_rows) or not (1 <= cast(int, p_rows) <= 50)):
                errors.append("preferences.agenda_rows: must be integer in 1..50")

    caps = _as_dict(doc.get("capabilities"))
    if caps is None:
        errors.append("capabilities: must be an object")
    else:
        for ck in ("agenda", "alerts"):
            if not isinstance(caps.get(ck), bool):
                errors.append(f"capabilities.{ck}: must be boolean")

    agenda = _as_dict(doc.get("agenda"))
    if agenda is None:
        errors.append("agenda: must be an object")
    else:
        if agenda.get("source_status") not in _SOURCE_STATUSES:
            errors.append(f"agenda.source_status: must be one of {sorted(_SOURCE_STATUSES)}")
        free_until = agenda.get("free_until_utc")
        if free_until is not None and not _is_iso_datetime(free_until):
            errors.append("agenda.free_until_utc: must be ISO-8601 date-time or null")
        for list_key in ("events", "tomorrow"):
            items = _as_list(agenda.get(list_key))
            if items is None:
                errors.append(f"agenda.{list_key}: must be a list")
            else:
                for idx, entry in enumerate(items):
                    _validate_agenda_item(entry, f"agenda.{list_key}[{idx}]", errors)

    alerts = _as_list(doc.get("alerts"))
    if alerts is None:
        errors.append("alerts: must be a list")
    else:
        for idx, a_raw in enumerate(alerts):
            a = _as_dict(a_raw)
            if a is None:
                errors.append(f"alerts[{idx}]: must be an object")
                continue
            for ak in ("id", "severity", "label"):
                av = a.get(ak)
                if not isinstance(av, str) or not av:
                    errors.append(f"alerts[{idx}].{ak}: must be non-empty string")
    return errors


def _str(d: dict[str, object], key: str, default: str = "") -> str:
    val = d.get(key)
    return val if isinstance(val, str) else default


def _bool(d: dict[str, object], key: str, default: bool = False) -> bool:
    val = d.get(key)
    return val if isinstance(val, bool) else default


def _parse_agenda_item(raw: object) -> AgendaItem:
    item = _as_dict(raw)
    assert item is not None
    c_dict = _as_dict(item.get("contacts")) or {}
    emails = tuple(v for v in (_as_list(c_dict.get("emails")) or []) if isinstance(v, str))
    phones = tuple(v for v in (_as_list(c_dict.get("phones")) or []) if isinstance(v, str))
    badges: list[Badge] = []
    for b_raw in _as_list(item.get("badges")) or []:
        b = _as_dict(b_raw)
        if b is not None:
            badges.append(
                Badge(
                    text=_str(b, "text"),
                    tone=_str(b, "tone"),
                    color=_str(b, "color"),
                    tooltip=_str(b, "tooltip"),
                )
            )
    bid_raw = item.get("booking_id")
    booking_id = cast(int, bid_raw) if _is_int(bid_raw) else None
    sblock = _as_dict(item.get("session_block"))
    return AgendaItem(
        id=_str(item, "id"),
        source=_str(item, "source"),
        title=_str(item, "title"),
        start_utc=_str(item, "start_utc"),
        end_utc=_str(item, "end_utc"),
        all_day=_bool(item, "all_day"),
        meeting=_bool(item, "meeting"),
        opaque=_bool(item, "opaque"),
        location=_str(item, "location"),
        url=_str(item, "url"),
        link_kind=_str(item, "link_kind"),
        join_url=_str(item, "join_url"),
        web_join_url=_str(item, "web_join_url"),
        details=_str(item, "details"),
        contacts=Contacts(emails=emails, phones=phones),
        badges=tuple(badges),
        visit_status=_str(item, "visit_status"),
        instructor_name=_str(item, "instructor_name"),
        booking_id=booking_id,
        session_block=sblock,
    )


def parse_state(raw: object) -> RemoteState:
    """Validate and parse a talos-bar-state/v1 JSON object into typed dataclasses."""
    errors = validate_state_dict(raw)
    if errors:
        raise ProtocolError("; ".join(errors))
    doc = _as_dict(raw)
    assert doc is not None
    actor_d = _as_dict(doc["actor"])
    assert actor_d is not None
    caps_d = _as_dict(doc["capabilities"])
    assert caps_d is not None
    agenda_d = _as_dict(doc["agenda"])
    assert agenda_d is not None

    cu_d = _as_dict(doc.get("client_update"))
    client_update = (
        ClientUpdate(
            min_client_version=_str(cu_d, "min_client_version"),
            recommended_client_version=_str(cu_d, "recommended_client_version"),
            update_required=_bool(cu_d, "update_required"),
            reason=_str(cu_d, "reason"),
            release_url=_str(cu_d, "release_url"),
        )
        if cu_d is not None
        else None
    )

    prefs_d = _as_dict(doc.get("preferences"))
    preferences: Preferences | None = None
    if prefs_d is not None:
        cz = tuple(v for v in (_as_list(prefs_d.get("clock_zones")) or []) if isinstance(v, str))
        ar_raw = prefs_d.get("agenda_rows")
        preferences = Preferences(
            tz=_str(prefs_d, "tz"),
            accent_color=_str(prefs_d, "accent_color"),
            theme_mode=_str(prefs_d, "theme_mode"),
            clock_zones=cz,
            agenda_rows=cast(int, ar_raw) if _is_int(ar_raw) else 0,
        )

    free_until = agenda_d.get("free_until_utc")
    agenda = AgendaState(
        source_status=_str(agenda_d, "source_status"),
        source_detail=_str(agenda_d, "source_detail"),
        free_until_utc=free_until if isinstance(free_until, str) else None,
        events=tuple(_parse_agenda_item(e) for e in (_as_list(agenda_d.get("events")) or [])),
        tomorrow=tuple(_parse_agenda_item(e) for e in (_as_list(agenda_d.get("tomorrow")) or [])),
    )

    alerts: list[AlertItem] = []
    for a_raw in _as_list(doc.get("alerts")) or []:
        a = _as_dict(a_raw)
        if a is not None:
            alerts.append(
                AlertItem(
                    id=_str(a, "id"),
                    severity=_str(a, "severity"),
                    label=_str(a, "label"),
                    tooltip=_str(a, "tooltip"),
                    action_url=_str(a, "action_url"),
                    sticky=_bool(a, "sticky"),
                )
            )

    sections = _as_dict(doc.get("sections")) or {}
    return RemoteState(
        protocol=_str(doc, "protocol"),
        schema_version=_str(doc, "schema_version"),
        version=_str(doc, "version"),
        generated_at=_str(doc, "generated_at"),
        server_now_utc=_str(doc, "server_now_utc"),
        ttl_seconds=cast(int, doc["ttl_seconds"]),
        actor=Actor(
            role=_str(actor_d, "role"),
            slug=_str(actor_d, "slug"),
            display_name=_str(actor_d, "display_name"),
            tz=_str(actor_d, "tz"),
            accent_color=_str(actor_d, "accent_color"),
        ),
        capabilities=Capabilities(
            agenda=_bool(caps_d, "agenda", True),
            alerts=_bool(caps_d, "alerts", True),
            deadlines=_bool(caps_d, "deadlines", False),
            tasks=_bool(caps_d, "tasks", False),
        ),
        agenda=agenda,
        alerts=tuple(alerts),
        client_update=client_update,
        preferences=preferences,
        sections=sections,
    )


def parse_state_json(raw_json: str) -> RemoteState:
    """Decode JSON text and validate/parse it as a talos-bar-state/v1 payload."""
    try:
        loaded = cast("object", json.loads(raw_json))
    except ValueError as err:
        raise ProtocolError(f"invalid JSON: {err}") from err
    return parse_state(loaded)


def parse_semver(version: str) -> tuple[int, int, int] | None:
    m = _SEMVER_RE.fullmatch(version.strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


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
    cur = parse_semver(current_client_version) or (0, 0, 0)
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
