//! Versioned `talos-bar-state/v1` protocol models and compatibility checks (#75).
//!
//! All structs use `#[serde(default)]` and ignore unknown additive keys so server
//! protocol additions never break existing Talos Bar binaries.

#![allow(dead_code)]

use serde::Deserialize;
use std::collections::BTreeMap;

pub const PROTOCOL_ID: &str = "talos-bar-state/v1";
pub const SUPPORTED_MAJOR: u32 = 1;

#[derive(Clone, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(default)]
pub struct ClientUpdate {
    pub min_client_version: String,
    pub recommended_client_version: String,
    pub update_required: bool,
    pub reason: String,
    pub release_url: String,
}

#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum ActorRole {
    Owner,
    Instructor,
    #[default]
    #[serde(other)]
    Unknown,
}

#[derive(Clone, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(default)]
pub struct Actor {
    pub role: ActorRole,
    pub slug: String,
    pub display_name: String,
    pub tz: String,
    pub accent_color: String,
}

#[derive(Clone, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(default)]
pub struct Preferences {
    pub tz: String,
    pub accent_color: String,
    pub theme_mode: String,
    pub clock_zones: Vec<String>,
    pub agenda_rows: usize,
}

#[derive(Clone, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(default)]
pub struct Capabilities {
    pub agenda: bool,
    pub alerts: bool,
    pub deadlines: bool,
    pub tasks: bool,
}

#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum BadgeTone {
    Paid,
    Unpaid,
    Warn,
    Info,
    #[default]
    Neutral,
    Error,
    #[serde(other)]
    Unknown,
}

#[derive(Clone, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(default)]
pub struct Badge {
    pub text: String,
    pub tone: BadgeTone,
    pub color: String,
    pub tooltip: String,
}

impl Badge {
    pub const fn normalized_tone(&self) -> BadgeTone {
        match self.tone {
            BadgeTone::Unknown => BadgeTone::Neutral,
            known => known,
        }
    }
}

#[derive(Clone, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(default)]
pub struct Contacts {
    pub emails: Vec<String>,
    pub phones: Vec<String>,
}

#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum AgendaSource {
    Booking,
    Calendar,
    Merged,
    #[default]
    #[serde(other)]
    Unknown,
}

#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq)]
pub enum LinkKind {
    #[serde(rename = "Zoom")]
    Zoom,
    #[serde(rename = "Calendar")]
    Calendar,
    #[default]
    #[serde(other)]
    None,
}

#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq)]
pub enum VisitStatus {
    #[serde(rename = "New")]
    New,
    #[serde(rename = "Returning")]
    Returning,
    #[default]
    #[serde(other)]
    None,
}

impl VisitStatus {
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::New => "New",
            Self::Returning => "Returning",
            Self::None => "",
        }
    }
}

#[derive(Clone, Debug, Default, Deserialize, PartialEq)]
#[serde(default)]
pub struct AgendaItem {
    pub id: String,
    pub source: AgendaSource,
    pub title: String,
    pub start_utc: String,
    pub end_utc: String,
    pub all_day: bool,
    pub meeting: bool,
    pub opaque: bool,
    pub location: String,
    pub url: String,
    pub link_kind: LinkKind,
    pub join_url: String,
    pub web_join_url: String,
    pub details: String,
    pub contacts: Contacts,
    pub badges: Vec<Badge>,
    pub visit_status: VisitStatus,
    pub instructor_name: String,
    pub booking_id: Option<i64>,
    pub session_block: Option<serde_json::Value>,
}

/// Whether an instructor takes bookings; a status this client doesn't know is `Other`.
#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum LaneStatus {
    Active,
    CompliancePaused,
    #[default]
    #[serde(other)]
    Other,
}

/// Another instructor and their sessions (`sections.instructors`, schema 1.1).
#[derive(Clone, Debug, Default, PartialEq)]
pub struct InstructorLane {
    pub display_name: String,
    pub status: LaneStatus,
    /// `#rrggbb`, or empty when the server's value is not one.
    pub accent_color: String,
    pub events: Vec<AgendaItem>,
}

#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum SourceStatus {
    Ok,
    CalendarDegraded,
    Offline,
    #[default]
    #[serde(other)]
    Unknown,
}

#[derive(Clone, Debug, Default, Deserialize, PartialEq)]
#[serde(default)]
pub struct AgendaState {
    pub source_status: SourceStatus,
    pub source_detail: String,
    pub free_until_utc: Option<String>,
    pub events: Vec<AgendaItem>,
    pub tomorrow: Vec<AgendaItem>,
}

#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum AlertSeverity {
    #[default]
    Info,
    Warn,
    Critical,
    #[serde(other)]
    Unknown,
}

#[derive(Clone, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(default)]
pub struct AlertItem {
    pub id: String,
    pub severity: AlertSeverity,
    pub label: String,
    pub tooltip: String,
    pub action_url: String,
    pub sticky: bool,
}

impl AlertItem {
    pub const fn normalized_severity(&self) -> AlertSeverity {
        match self.severity {
            AlertSeverity::Unknown => AlertSeverity::Info,
            known => known,
        }
    }
}

#[derive(Clone, Debug, Default, Deserialize, PartialEq)]
#[serde(default)]
pub struct RemoteState {
    pub protocol: String,
    pub schema_version: String,
    pub version: String,
    pub generated_at: String,
    pub server_now_utc: String,
    pub ttl_seconds: u64,
    pub client_update: Option<ClientUpdate>,
    pub actor: Actor,
    pub preferences: Option<Preferences>,
    pub capabilities: Capabilities,
    pub agenda: AgendaState,
    pub alerts: Vec<AlertItem>,
    pub sections: BTreeMap<String, serde_json::Value>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Compatibility {
    pub update_required: bool,
    pub update_available: bool,
    pub major_incompatible: bool,
    pub recommended_version: String,
    pub reason: String,
    pub release_url: String,
}

pub fn parse_semver(raw: &str) -> Option<(u32, u32, u32)> {
    let mut parts = raw.trim().split('.');
    let major = parts.next()?.parse().ok()?;
    let minor = parts.next()?.parse().ok()?;
    let patch = parts.next()?.parse().ok()?;
    if parts.next().is_some() {
        return None;
    }
    Some((major, minor, patch))
}

pub fn schema_major(raw: &str) -> Option<u32> {
    let mut parts = raw.trim().split('.');
    let major = parts.next()?.parse().ok()?;
    let _minor: u32 = parts.next()?.parse().ok()?;
    if parts.next().is_some() {
        return None;
    }
    Some(major)
}

fn is_hex_color(raw: &str) -> bool {
    let bytes = raw.as_bytes();
    bytes.len() == 7 && bytes[0] == b'#' && bytes[1..].iter().all(u8::is_ascii_hexdigit)
}

/// Parse and validate a `talos-bar-state/v1` JSON string.
pub fn parse_state(raw: &str) -> Result<RemoteState, String> {
    let state: RemoteState = serde_json::from_str(raw).map_err(|e| format!("invalid JSON: {e}"))?;
    if state.protocol != PROTOCOL_ID {
        return Err(format!("unexpected protocol {:?}", state.protocol));
    }
    if schema_major(&state.schema_version).is_none() {
        return Err(format!("invalid schema_version {:?}", state.schema_version));
    }
    if !(8..=128).contains(&state.version.len()) {
        return Err("invalid version length".to_owned());
    }
    if !(15..=86400).contains(&state.ttl_seconds) {
        return Err("ttl_seconds out of range".to_owned());
    }
    if !matches!(state.actor.role, ActorRole::Owner | ActorRole::Instructor) {
        return Err(format!("invalid actor.role {:?}", state.actor.role));
    }
    if state.actor.slug.is_empty()
        || state.actor.display_name.is_empty()
        || state.actor.tz.is_empty()
    {
        return Err("actor identity fields required".to_owned());
    }
    if !is_hex_color(&state.actor.accent_color) {
        return Err(format!(
            "invalid actor.accent_color {:?}",
            state.actor.accent_color
        ));
    }
    if !matches!(
        state.agenda.source_status,
        SourceStatus::Ok | SourceStatus::CalendarDegraded | SourceStatus::Offline
    ) {
        return Err(format!(
            "invalid agenda.source_status {:?}",
            state.agenda.source_status
        ));
    }
    Ok(state)
}

/// An agenda item that has every field the schema requires, else `None`. The structs default a
/// missing field, which would turn a broken session into one at the current time.
fn strict_agenda_item(raw: &serde_json::Value) -> Option<AgendaItem> {
    const REQUIRED: [&str; 17] = [
        "id",
        "source",
        "title",
        "start_utc",
        "end_utc",
        "all_day",
        "meeting",
        "opaque",
        "location",
        "url",
        "link_kind",
        "join_url",
        "web_join_url",
        "details",
        "visit_status",
        "instructor_name",
        "badges",
    ];
    let contacts = raw.get("contacts")?;
    let whole = REQUIRED.iter().all(|key| raw.get(key).is_some())
        && ["emails", "phones"]
            .iter()
            .all(|key| contacts.get(key).is_some())
        && raw
            .get("session_block")
            .is_none_or(|block| block.is_null() || block.is_object());
    if !whole {
        return None;
    }
    let filled = |badge: &serde_json::Value, key: &str| {
        badge
            .get(key)
            .and_then(serde_json::Value::as_str)
            .is_some_and(|text| !text.is_empty())
    };
    let badges = raw.get("badges")?.as_array()?;
    if !badges
        .iter()
        .all(|badge| filled(badge, "text") && filled(badge, "tone"))
    {
        return None;
    }
    let item = AgendaItem::deserialize(raw).ok()?;
    let timed = [&item.start_utc, &item.end_utc]
        .iter()
        .all(|at| chrono::DateTime::parse_from_rfc3339(at).is_ok());
    (timed && !item.id.is_empty() && !item.title.is_empty() && item.source != AgendaSource::Unknown)
        .then_some(item)
}

/// The other instructors, for the owner only; a malformed lane or session is skipped.
pub fn instructor_lanes(state: &RemoteState) -> Vec<InstructorLane> {
    if state.actor.role != ActorRole::Owner {
        return Vec::new();
    }
    let list = |raw: Option<&serde_json::Value>| {
        raw.and_then(serde_json::Value::as_array)
            .cloned()
            .unwrap_or_default()
    };
    list(state.sections.get("instructors"))
        .iter()
        .filter_map(|lane| {
            let text = |key: &str| {
                lane.get(key)
                    .and_then(serde_json::Value::as_str)
                    .unwrap_or_default()
                    .trim()
                    .to_owned()
            };
            let (display_name, color) = (text("display_name"), text("accent_color"));
            (!display_name.is_empty()).then(|| InstructorLane {
                display_name,
                status: lane
                    .get("status")
                    .and_then(|raw| LaneStatus::deserialize(raw).ok())
                    .unwrap_or_default(),
                accent_color: if is_hex_color(&color) {
                    color
                } else {
                    String::new()
                },
                events: list(lane.get("events"))
                    .iter()
                    .filter_map(strict_agenda_item)
                    .collect(),
            })
        })
        .collect()
}

pub fn check_compatibility(state: &RemoteState, current_client_version: &str) -> Compatibility {
    let major_incompatible =
        schema_major(&state.schema_version).is_none_or(|m| m > SUPPORTED_MAJOR);
    let cur = parse_semver(current_client_version).unwrap_or((0, 0, 0));
    let (below_min, rec_newer, explicit_req, rec, rel, mut reason) = match &state.client_update {
        Some(cu) => (
            parse_semver(&cu.min_client_version).is_some_and(|m| cur < m),
            parse_semver(&cu.recommended_client_version).is_some_and(|r| cur < r),
            cu.update_required,
            cu.recommended_client_version.clone(),
            cu.release_url.clone(),
            cu.reason.clone(),
        ),
        None => (
            false,
            false,
            false,
            String::new(),
            String::new(),
            String::new(),
        ),
    };
    let update_required = major_incompatible || below_min || explicit_req;
    let update_available = update_required || rec_newer;
    if reason.is_empty() {
        if major_incompatible {
            reason = format!(
                "Server schema {} requires a newer Talos Bar binary.",
                state.schema_version
            );
        } else if below_min && let Some(cu) = &state.client_update {
            reason = format!(
                "Server requires Talos Bar >= {} (running {current_client_version}).",
                cu.min_client_version
            );
        }
    }
    Compatibility {
        update_required,
        update_available,
        major_incompatible,
        recommended_version: rec,
        reason,
        release_url: rel,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const FIXTURES: [(&str, &str); 6] = [
        (
            "owner_with_instructors",
            include_str!("../../protocol/fixtures/owner_with_instructors.json"),
        ),
        (
            "owner_full",
            include_str!("../../protocol/fixtures/owner_full.json"),
        ),
        (
            "aaron_split",
            include_str!("../../protocol/fixtures/instructor_aaron_split_billing.json"),
        ),
        (
            "empty",
            include_str!("../../protocol/fixtures/empty_schedule.json"),
        ),
        (
            "future",
            include_str!("../../protocol/fixtures/future_additive_fields.json"),
        ),
        (
            "upgrade",
            include_str!("../../protocol/fixtures/client_upgrade_required.json"),
        ),
    ];

    #[test]
    fn all_canonical_fixtures_deserialize_and_validate() {
        for (name, raw) in FIXTURES {
            let state = parse_state(raw).unwrap_or_else(|e| panic!("{name} failed: {e}"));
            assert_eq!(state.protocol, PROTOCOL_ID);
            assert!(!state.actor.display_name.is_empty());
        }
    }

    #[test]
    fn future_additive_fields_degrade_safely() {
        let state = parse_state(include_str!(
            "../../protocol/fixtures/future_additive_fields.json"
        ))
        .expect("parses future fixture");
        assert_eq!(state.schema_version, "1.2");
        assert_eq!(state.alerts[0].normalized_severity(), AlertSeverity::Info);
        assert_eq!(
            state.agenda.events[0].badges[0].normalized_tone(),
            BadgeTone::Neutral
        );
    }

    #[test]
    fn upgrade_required_fixture_triggers_compatibility_warning() {
        let state = parse_state(include_str!(
            "../../protocol/fixtures/client_upgrade_required.json"
        ))
        .expect("parses upgrade fixture");
        let compat = check_compatibility(&state, "0.1.0");
        assert!(compat.update_required);
        assert!(compat.major_incompatible);
        assert_eq!(compat.recommended_version, "0.5.2");
    }

    #[test]
    fn malformed_payloads_are_rejected() {
        assert!(parse_state("{}").is_err());
        assert!(parse_state(r#"{"protocol":"wrong/v1"}"#).is_err());
    }
}
