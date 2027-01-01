//! What the other instructors are doing: the server's `sections.instructors`, for the chip right
//! of everything else and its panel. The wording is the Qt bar's (`instructor_lanes.py`); times
//! are in the owner's zone, like the owner's own agenda.

use crate::panel::{Meeting, actor_zone, countdown, hm, project_item};
use crate::protocol::{AgendaItem, InstructorLane, LaneStatus, RemoteState, instructor_lanes};
use chrono::{DateTime, NaiveDate, TimeDelta, Utc};
use chrono_tz::Tz;
use kernal_api::gfx::Color;

/// The dot while someone is on a call.
pub const LIVE: Color = Color::rgb(0xe5, 0x32, 0x2d);

/// The other instructors as the server last sent them; wording is made when drawn, so a call
/// starts and ends on time between two fetches.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Others {
    lanes: Vec<InstructorLane>,
    /// The owner's zone; `None` only without lanes.
    zone: Option<Tz>,
}

/// The bar's chip.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Chip {
    pub text: String,
    /// Someone is on a call: a red dot.
    pub live: bool,
}

/// One instructor in the panel: a heading and their sessions.
#[derive(Clone, Debug, PartialEq)]
pub struct Group {
    pub name: String,
    pub color: Option<Color>,
    pub headline: String,
    pub live: bool,
    pub rows: Vec<Meeting>,
}

/// An instructor now: the session in progress, else the next one.
struct View<'a> {
    lane: &'a InstructorLane,
    rows: Vec<Meeting>,
    live_until: Option<DateTime<Tz>>,
    next_start: Option<DateTime<Tz>>,
    finished_today: bool,
}

/// "" today, "Tomorrow", or "Sat, Jan 2".
fn day_label(day: NaiveDate, today: NaiveDate) -> String {
    match (day - today).num_days() {
        0 => String::new(),
        1 => "Tomorrow".to_owned(),
        _ => day.format("%a, %b %-d").to_string(),
    }
}

/// A start time for the bar: "2:00 PM", "Tomorrow 2:00 PM" or "Sat 2:00 PM".
fn when(start: DateTime<Tz>, today: NaiveDate) -> String {
    let day = start.date_naive();
    let label = if (2..7).contains(&(day - today).num_days()) {
        day.format("%a").to_string()
    } else {
        day_label(day, today)
    };
    format!("{label} {}", hm(start)).trim_start().to_owned()
}

fn view(lane: &InstructorLane, now: DateTime<Utc>, zone: Tz) -> View<'_> {
    let local_now = now.with_timezone(&zone);
    let today = local_now.date_naive();
    let at = |raw: &str| {
        DateTime::parse_from_rfc3339(raw).map_or(local_now, |time| time.with_timezone(&zone))
    };
    let mut events: Vec<(DateTime<Tz>, &AgendaItem)> = lane
        .events
        .iter()
        .map(|event| (at(&event.start_utc), event))
        .collect();
    events.sort_by_key(|(start, _)| *start);
    let (mut ahead, mut past) = (Vec::new(), Vec::new());
    let (mut live_until, mut next_start) = (None, None);
    let mut finished_today = false;
    for (start, event) in events {
        let end = at(&event.end_utc);
        let mut row = project_item(event, now, zone, false);
        if end <= local_now {
            finished_today |= end.date_naive() == today;
            past.push(row);
            continue;
        }
        let day = start.date_naive();
        row.tomorrow = day - today == TimeDelta::days(1);
        if start > local_now && day != today {
            row.time = format!("{} · {}", day_label(day, today), row.time);
        }
        ahead.push(row);
        if !event.meeting {
            continue;
        }
        if start <= local_now {
            live_until = live_until.max(Some(end));
        } else if next_start.is_none() {
            next_start = Some(start);
        }
    }
    ahead.append(&mut past);
    View {
        lane,
        rows: ahead,
        live_until,
        next_start,
        finished_today,
    }
}

impl View<'_> {
    fn first_name(&self) -> &str {
        self.lane
            .display_name
            .split_whitespace()
            .next()
            .unwrap_or_default()
    }

    fn headline(&self, now: DateTime<Utc>) -> String {
        if let Some(end) = self.live_until {
            return format!("On call until {}", hm(end));
        }
        let Some(next) = self.next_start else {
            return if self.finished_today {
                "Done for today"
            } else {
                "No sessions booked"
            }
            .to_owned();
        };
        let today = now.with_timezone(&next.timezone()).date_naive();
        if next.date_naive() == today {
            #[allow(clippy::cast_precision_loss, reason = "two weeks of seconds")]
            let wait = (next.with_timezone(&Utc) - now).num_seconds() as f64;
            return format!("Next at {} · {}", hm(next), countdown(wait));
        }
        let now_word = if self.finished_today {
            "Done for"
        } else {
            "Free"
        };
        format!("{now_word} today · next {}", when(next, today))
    }
}

impl Others {
    pub fn from_state(state: &RemoteState) -> Self {
        let lanes = instructor_lanes(state);
        Self {
            zone: (!lanes.is_empty()).then(|| actor_zone(state)),
            lanes,
        }
    }

    /// Every instructor: those on a call first, then by next session, then by name.
    fn views(&self, now: DateTime<Utc>) -> Vec<View<'_>> {
        let Some(zone) = self.zone else {
            return Vec::new();
        };
        let mut views: Vec<View<'_>> = self
            .lanes
            .iter()
            .map(|lane| view(lane, now, zone))
            .collect();
        views.sort_by_cached_key(|v| {
            (
                v.live_until.is_none(),
                v.next_start.is_none(),
                v.next_start,
                v.lane.display_name.to_lowercase(),
            )
        });
        views
    }

    /// The chip: who is on a call, else who is next; `None` hides it (no instructors).
    pub fn chip(&self, now: DateTime<Utc>) -> Option<Chip> {
        let views = self.views(now);
        let lead = views.first()?;
        let calls = views.iter().filter(|v| v.live_until.is_some()).count();
        let name = lead.first_name();
        let text = match (calls, lead.next_start) {
            (2.., _) => format!("{calls} instructors on call"),
            (1, _) => format!("{name}: on call"),
            (0, Some(next)) => {
                let today = now.with_timezone(&next.timezone()).date_naive();
                format!("{name}: {}", when(next, today))
            }
            (0, None) if views.len() == 1 => format!("{name}: free"),
            (0, None) => "Instructors: free".to_owned(),
        };
        Some(Chip {
            text,
            live: calls > 0,
        })
    }

    /// The panel's content, one group per instructor.
    pub fn groups(&self, now: DateTime<Utc>) -> Vec<Group> {
        self.views(now)
            .into_iter()
            .map(|view| Group {
                name: if view.lane.status == LaneStatus::CompliancePaused {
                    format!("{} (paused)", view.lane.display_name)
                } else {
                    view.lane.display_name.clone()
                },
                color: crate::theme::parse_color(&view.lane.accent_color).ok(),
                headline: view.headline(now),
                live: view.live_until.is_some(),
                rows: view.rows,
            })
            .collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::panel::{self, Act, Line};
    use crate::protocol::{ActorRole, RemoteState, parse_state};
    use chrono::TimeDelta;

    const WITH: &str = include_str!("../../protocol/fixtures/owner_with_instructors.json");
    const OLDER: &str = include_str!("../../protocol/fixtures/owner_full.json");

    fn load(raw: &str) -> RemoteState {
        parse_state(raw).expect("fixture")
    }

    /// 9:30 AM Pacific, Wednesday: Aaron is done with 8 AM and next at 11 AM; Bea is next on
    /// Saturday.
    fn now() -> DateTime<Utc> {
        "2026-12-23T17:30:00Z".parse().expect("time")
    }

    fn chip_at(state: &RemoteState, now: DateTime<Utc>) -> Option<Chip> {
        Others::from_state(state).chip(now)
    }

    fn text_at(state: &RemoteState, now: DateTime<Utc>) -> String {
        chip_at(state, now).expect("a chip").text
    }

    #[test]
    fn the_chip_leads_with_who_is_on_a_call_then_who_is_next() {
        let state = load(WITH);
        assert_eq!(text_at(&state, now()), "Aaron: 11:00 AM");
        assert_eq!(
            text_at(&state, now() + TimeDelta::hours(2)),
            "Aaron: on call"
        );
        assert_eq!(
            text_at(&state, now() + TimeDelta::hours(4)),
            "Aaron: Tomorrow 11:00 AM"
        );
        // Christmas Day: Aaron is done, Bea is next.
        assert_eq!(
            text_at(&state, now() + TimeDelta::days(2)),
            "Bea: Tomorrow 10:00 AM"
        );
        assert_eq!(
            text_at(&state, now() + TimeDelta::days(5)),
            "Instructors: free"
        );
    }

    #[test]
    fn the_dot_shows_only_while_someone_is_on_a_call() {
        let state = load(WITH);
        let live = |hours| {
            chip_at(&state, now() + TimeDelta::hours(hours))
                .expect("chip")
                .live
        };
        assert!(!live(0));
        assert!(live(2));
        assert!(!live(4));
    }

    #[test]
    fn a_lone_instructor_and_two_calls_at_once() {
        let mut state = load(WITH);
        let lanes = state.sections["instructors"]
            .as_array()
            .expect("lanes")
            .clone();
        state
            .sections
            .insert("instructors".into(), serde_json::json!([lanes[1]]));
        assert_eq!(text_at(&state, now() + TimeDelta::days(5)), "Aaron: free");
        let mut twin = lanes[1].clone();
        twin["display_name"] = "Cy".into();
        state
            .sections
            .insert("instructors".into(), serde_json::json!([lanes[1], twin]));
        assert_eq!(
            text_at(&state, now() + TimeDelta::hours(2)),
            "2 instructors on call"
        );
    }

    #[test]
    fn groups_put_sessions_under_their_instructor_in_the_owners_zone() {
        let others = Others::from_state(&load(WITH));
        let groups = others.groups(now());
        let [aaron, bea] = groups.as_slice() else {
            panic!("two instructors: {groups:?}")
        };
        assert_eq!(
            (aaron.name.as_str(), bea.name.as_str()),
            ("Aaron Armstrong", "Bea Lopez")
        );
        assert_eq!(aaron.headline, "Next at 11:00 AM · in 1h 30m");
        assert_eq!(bea.headline, "Free today · next Sat 10:00 AM");
        // Ahead first, the finished session last.
        let times: Vec<&str> = aaron.rows.iter().map(|r| r.time.as_str()).collect();
        assert_eq!(
            times,
            [
                "11:00 AM - 12:00 PM",
                "Tomorrow · 11:00 AM - 12:00 PM",
                "8:00 AM - 9:00 AM"
            ]
        );
        let tomorrow: Vec<bool> = aaron.rows.iter().map(|r| r.tomorrow).collect();
        assert_eq!(tomorrow, [false, true, false]);
        assert_eq!(bea.rows[0].time, "Sat, Dec 26 · 10:00 AM - 11:00 AM");
        assert_eq!(bea.rows[0].payment_label, "unpaid");

        let evening = others.groups(now() + TimeDelta::hours(4));
        assert_eq!(
            evening[0].headline,
            "Done for today · next Tomorrow 11:00 AM"
        );
        let during = others.groups(now() + TimeDelta::hours(2));
        assert!(during[0].live);
        assert_eq!(during[0].headline, "On call until 12:00 PM");
        let after = others.groups(now() + TimeDelta::days(5));
        assert_eq!(after[0].headline, "No sessions booked");
        // Christmas Eve, 1 PM: Aaron's last session is over.
        let done = others.groups(now() + TimeDelta::minutes(27 * 60 + 30));
        let aaron = done
            .iter()
            .find(|g| g.name == "Aaron Armstrong")
            .expect("Aaron");
        assert_eq!(aaron.headline, "Done for today");
    }

    #[test]
    fn a_paused_instructor_is_marked() {
        let mut state = load(WITH);
        state.sections.get_mut("instructors").expect("lanes")[0]["status"] =
            "compliance_paused".into();
        let groups = Others::from_state(&state).groups(now());
        assert_eq!(groups[1].name, "Bea Lopez (paused)");
    }

    #[test]
    fn the_owners_own_agenda_is_unchanged() {
        let mut with = panel::agenda_from_v1(&load(WITH), now());
        let without = panel::agenda_from_v1(&load(OLDER), now());
        assert_ne!(with.others, without.others);
        with.others = Others::default();
        assert_eq!(with, without);
    }

    #[test]
    fn an_instructor_or_an_older_server_gets_no_chip() {
        assert_eq!(chip_at(&load(OLDER), now()), None);
        let mut state = load(WITH);
        // Even if a server sent the section to an instructor by mistake.
        state.actor.role = ActorRole::Instructor;
        assert_eq!(chip_at(&state, now()), None);
        assert!(Others::from_state(&state).groups(now()).is_empty());
    }

    #[test]
    fn a_malformed_lane_or_session_is_skipped() {
        let mut state = load(WITH);
        let good = state.sections["instructors"]
            .as_array()
            .expect("lanes")
            .clone();
        // Aaron's first session with one field broken or missing at a time.
        let session = &good[1]["events"][0];
        let broken = |key: &str, value: serde_json::Value| {
            let mut bad = session.clone();
            bad[key] = value;
            bad
        };
        let mut no_title = session.clone();
        no_title.as_object_mut().expect("object").remove("title");
        let events = serde_json::json!([
            {"id": 1},
            {},
            "x",
            no_title,
            broken("id", "".into()),
            broken("source", "carrier pigeon".into()),
            broken("start_utc", "soon".into()),
            broken("meeting", "yes".into()),
            broken("contacts", serde_json::json!({"emails": []})),
            broken("badges", serde_json::json!([{"text": "x"}])),
            broken("session_block", 3.into()),
            session,
        ]);
        let mut lanes = vec![
            "x".into(),
            serde_json::json!({"display_name": " "}),
            serde_json::json!({"display_name": "Cy", "accent_color": "red", "events": events}),
        ];
        lanes.extend(good);
        state.sections.insert("instructors".into(), lanes.into());
        let lanes = instructor_lanes(&state);
        let names: Vec<&str> = lanes.iter().map(|l| l.display_name.as_str()).collect();
        assert_eq!(names, ["Cy", "Bea Lopez", "Aaron Armstrong"]);
        assert_eq!(lanes[0].events.len(), 1, "only the whole session is kept");
        assert_eq!(lanes[0].accent_color, "");

        state
            .sections
            .insert("instructors".into(), serde_json::json!({"not": "a list"}));
        assert_eq!(chip_at(&state, now()), None);
    }

    #[test]
    fn the_panel_lists_each_instructor_with_their_sessions() {
        let others = Others::from_state(&load(WITH));
        let lines = panel::instructor_lines(&others, now() + TimeDelta::hours(2), None);
        assert_eq!(lines[0], Line::Heading("Other instructors".into()));
        assert_eq!(
            lines[1],
            Line::Text("Sessions through the next 2 weeks".into())
        );
        let at = |want: &str| {
            lines
                .iter()
                .position(|l| matches!(l, Line::Lane { name, .. } if name == want))
                .unwrap_or_else(|| panic!("no {want}: {lines:?}"))
        };
        let (aaron, bea) = (at("Aaron Armstrong"), at("Bea Lopez"));
        assert!(aaron < bea);
        assert!(matches!(lines[aaron], Line::Lane { color: Some(c), .. } if c == LIVE));
        assert_eq!(
            lines[aaron + 1],
            Line::Text("On call until 12:00 PM".into())
        );
        let rows: Vec<(&str, bool)> = lines
            .iter()
            .filter_map(|l| match l {
                Line::Row { text, current, .. } => Some((text.as_str(), *current)),
                _ => None,
            })
            .collect();
        assert_eq!(
            rows[0],
            (
                "NOW · 11:00 AM - 12:00 PM  AI Bootcamp with Aaron — Eli Stone  [$Paid]",
                true
            )
        );
        assert_eq!(
            rows[3].0,
            "Sat, Dec 26 · 10:00 AM - 11:00 AM  AI Bootcamp with Bea — Gus Hall  [unpaid]"
        );
        // These belong to the owner's own panel.
        let all = format!("{lines:?}");
        assert!(!all.contains("New Zoom Meeting") && !all.contains("No meetings today"));

        // A click on a session shows its details, as in the agenda.
        let picked = lines.iter().rev().find_map(|l| match l {
            Line::Row {
                act: Some(Act::Select(row)),
                ..
            } => Some(row.clone()),
            _ => None,
        });
        let picked = picked.expect("a selectable session");
        let lines = panel::instructor_lines(&others, now(), Some(&picked));
        assert!(lines.contains(&Line::Buttons(vec![(
            "gus@example.com".into(),
            Act::Open("mailto:gus@example.com".into())
        )])));
    }
}
