"""Contract tests for the versioned talos-bar-state/v1 JSON Schema and Python parser (#75)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import pytest

from talos_bar.protocol import (
    PROTOCOL_ID,
    ProtocolError,
    check_compatibility,
    load_schema,
    parse_state,
    parse_state_json,
    validate_state_dict,
)

ROOT = Path(__file__).resolve().parent.parent
FIXTURES_DIR = ROOT / "protocol" / "fixtures"
SCHEMA_PATH = ROOT / "protocol" / "talos-bar-state.v1.schema.json"

ALL_FIXTURES = [
    "owner_full.json",
    "instructor_aaron_split_billing.json",
    "empty_schedule.json",
    "future_additive_fields.json",
    "client_upgrade_required.json",
]


def test_schema_file_is_valid_draft_2020_12_document() -> None:
    schema = load_schema(SCHEMA_PATH)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"] == "https://www.zachvorhies.com/api/bar/v1/schema"
    props = schema["properties"]
    assert isinstance(props, dict)
    assert props["protocol"]["const"] == PROTOCOL_ID
    assert schema.get("additionalProperties") is True


@pytest.mark.parametrize("name", ALL_FIXTURES)
def test_all_canonical_fixtures_validate_and_parse(name: str) -> None:
    text = (FIXTURES_DIR / name).read_text(encoding="utf-8")
    raw = cast("object", json.loads(text))
    errors = validate_state_dict(raw)
    assert errors == [], f"{name} failed validation: {errors}"
    state = parse_state_json(text)
    assert state.protocol == PROTOCOL_ID
    assert state.actor.display_name
    assert state.actor.accent_color.startswith("#")


def test_aaron_split_billing_fixture_preserves_badges_and_zoom() -> None:
    state = parse_state_json(
        (FIXTURES_DIR / "instructor_aaron_split_billing.json").read_text(encoding="utf-8")
    )
    assert state.actor.role == "instructor"
    assert state.actor.accent_color == "#7c3aed"
    assert len(state.agenda.events) == 1
    ev = state.agenda.events[0]
    assert ev.join_url.startswith("zoommtg://")
    assert [b.text for b in ev.badges] == ["Reservation $Paid", "Direct $100 pending"]
    assert ev.badges[0].tone == "paid"
    assert ev.badges[1].tone == "unpaid"


def test_future_additive_fields_degrade_gracefully() -> None:
    state = parse_state_json((FIXTURES_DIR / "future_additive_fields.json").read_text(encoding="utf-8"))
    assert state.schema_version == "1.2"
    assert state.agenda.source_status == "calendar_degraded"
    # Unknown severity degrades safely to "info" for client rendering.
    assert state.alerts[0].normalized_severity == "info"
    assert state.agenda.events[0].badges[0].normalized_tone == "neutral"


def test_malformed_payloads_fail_validation_and_parsing() -> None:
    bad_cases: list[object] = [
        "not-a-dict",
        {},
        {"protocol": "wrong/v99"},
        {
            "protocol": PROTOCOL_ID,
            "schema_version": "bad",
            "version": "12345678",
            "generated_at": "2026-12-23T18:00:00Z",
            "server_now_utc": "2026-12-23T18:00:00Z",
            "ttl_seconds": 300,
            "actor": {
                "role": "owner",
                "slug": "z",
                "display_name": "Z",
                "tz": "UTC",
                "accent_color": "#0069ff",
            },
            "capabilities": {"agenda": True, "alerts": True},
            "agenda": {"source_status": "ok", "events": [], "tomorrow": []},
            "alerts": [],
        },
        {
            "protocol": PROTOCOL_ID,
            "schema_version": "1.0",
            "version": "12345678",
            "generated_at": "2026-12-23T18:00:00Z",
            "server_now_utc": "2026-12-23T18:00:00Z",
            "ttl_seconds": 300,
            "actor": {
                "role": "superuser",
                "slug": "z",
                "display_name": "Z",
                "tz": "UTC",
                "accent_color": "blue",
            },
            "capabilities": {"agenda": True, "alerts": True},
            "agenda": {"source_status": "ok", "events": [], "tomorrow": []},
            "alerts": [],
        },
    ]
    for payload in bad_cases:
        assert validate_state_dict(payload) != []
        with pytest.raises(ProtocolError):
            parse_state(payload)


def test_compatibility_detects_major_bump_and_min_client_version() -> None:
    upgrade_state = parse_state_json(
        (FIXTURES_DIR / "client_upgrade_required.json").read_text(encoding="utf-8")
    )
    compat = check_compatibility(upgrade_state, current_client_version="0.1.0")
    assert compat.update_required is True
    assert compat.major_incompatible is True
    assert "0.5.0" in compat.reason or "2.0" in compat.reason

    ok_state = parse_state_json((FIXTURES_DIR / "owner_full.json").read_text(encoding="utf-8"))
    ok_compat = check_compatibility(ok_state, current_client_version="0.1.0")
    assert ok_compat.update_required is False
    assert ok_compat.major_incompatible is False
