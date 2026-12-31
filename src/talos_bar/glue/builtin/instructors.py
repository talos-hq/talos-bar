"""What the other instructors are doing, right of everything else on the bar.

The owner's own meetings stay in the agenda; this chip and its drop-down (the same
Agenda.qml, one group per instructor) show the server's `sections.instructors`. The chip
is hidden for an instructor's key and for a server older than schema 1.1.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TypedDict

from talos_bar import instructor_lanes, remote_config, remote_state
from talos_bar.glue import Context, Output, every, item, poke, popup

LIVE_DOT = "#e5322d"


class InstructorsPopup(TypedDict):
    component: str
    item_id: str
    heading: str
    date: str
    groups: list[instructor_lanes.Group]
    payments_offline: str


def _lanes(now: datetime) -> tuple[instructor_lanes.LaneView, ...]:
    state = remote_state.current_state()
    return instructor_lanes.views(state, now) if state is not None else ()


if remote_config.read_remote_config().configured:
    remote_state.ensure_started("instructors", lambda _state: poke("instructors"))

    @item("instructors", label="Instructors", order=100)
    @every(seconds=30)
    def refresh(ctx: Context) -> Output:
        now = datetime.now(timezone.utc)
        lanes = _lanes(now)
        text = instructor_lanes.bar_text(lanes, now)
        if not text:
            return {"text": "", "hidden": True}
        out: Output = {"text": text, "icon": "system-users"}
        if any(view.live_until is not None for view in lanes):
            out["dot"] = LIVE_DOT
        return out

    @popup("instructors", hover=True)
    def show(ctx: Context) -> InstructorsPopup:
        now = datetime.now(timezone.utc)
        connection = remote_state.status()
        return {
            "component": "Agenda.qml",
            "item_id": "instructors",
            "heading": "Other instructors",
            "date": "Sessions through the next 2 weeks",
            "groups": instructor_lanes.groups(_lanes(now), now),
            "payments_offline": connection[1] if connection[0] == "offline" else "",
        }
