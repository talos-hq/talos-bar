"""Due: sticky obligations (tax and compliance deadlines) that cannot scroll away.

Reads the VTODO vdir in $DEADLINES_REPO (default ~/dev/obligations, files under
todos/) through talos_bar.deadlines; enabled only when that directory is a git
repository. The chip turns amber, then pulses, then goes solid red once
something is late, and the popup opens by itself when an obligation comes due,
every 30 minutes while one is overdue and not snoozed, and after a resume. A
live meeting (the agenda's cache) holds the nag until it ends. The popup offers
only Done, Snooze, Reschedule (date + reason) and Cancel (reason): no dismiss.
An obligation that carries an agent prompt also offers Start with AI.
See docs/DEADLINES.md and talos-bar#64.
"""

import json
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import cast

from talos_bar import _env
from talos_bar.deadlines import model, nag
from talos_bar.deadlines.model import Stage
from talos_bar.deadlines.store import Store
from talos_bar.glue import Context, Output, action, every, item, popup

REPO = _env.get_path(_env.EnvKey.DEADLINES_REPO, Path.home() / "dev" / "obligations")
ENABLED = (REPO / ".git").exists()

ALERT: dict[Stage, str] = {
    Stage.WEEK: "",
    Stage.SOON: "soon",
    Stage.URGENT: "urgent",
    Stage.DUE: "due",
    Stage.OVERDUE: "overdue",
}
STAGE_MARKS: dict[Stage, str] = {
    Stage.OVERDUE: "🟥",
    Stage.DUE: "🟥",
    Stage.URGENT: "🟧",
    Stage.SOON: "🟧",
    Stage.WEEK: "🟨",
    Stage.LATER: "▫️",
}


@dataclass(frozen=True, slots=True)
class DoneRequest:
    uid: str
    note: str = ""


@dataclass(frozen=True, slots=True)
class SnoozeRequest:
    uid: str
    choice: str = ""


@dataclass(frozen=True, slots=True)
class RescheduleRequest:
    uid: str
    to: str = ""
    reason: str = ""


@dataclass(frozen=True, slots=True)
class CancelRequest:
    uid: str
    reason: str = ""


@dataclass(frozen=True, slots=True)
class AgentRequest:
    uid: str


def _parse_stage(raw: str) -> Stage | None:
    try:
        return Stage(raw)
    except ValueError:
        return None


def _parse_fields(raw: str) -> Mapping[str, str]:
    obj = cast("object", json.loads(raw))
    if not isinstance(obj, Mapping):
        raise ValueError("payload must be a JSON object")
    return {str(k): str(v) for k, v in cast("Mapping[object, object]", obj).items()}


def parse_done(raw: str) -> DoneRequest:
    fields = _parse_fields(raw)
    return DoneRequest(uid=fields["uid"], note=fields.get("note", ""))


def parse_snooze(raw: str) -> SnoozeRequest:
    fields = _parse_fields(raw)
    return SnoozeRequest(uid=fields["uid"], choice=fields.get("choice", ""))


def parse_reschedule(raw: str) -> RescheduleRequest:
    fields = _parse_fields(raw)
    return RescheduleRequest(uid=fields["uid"], to=fields.get("to", ""), reason=fields.get("reason", ""))


def parse_cancel(raw: str) -> CancelRequest:
    fields = _parse_fields(raw)
    return CancelRequest(uid=fields["uid"], reason=fields.get("reason", ""))


def parse_agent(raw: str) -> AgentRequest:
    return AgentRequest(uid=_parse_fields(raw)["uid"])


def _store() -> Store:
    return Store(REPO)


def _listing(ctx: Context) -> model.Listing:
    store = _store()
    data = model.listing(store.load(), datetime.now(timezone.utc), store.tz)
    ctx.cache["deadlines"] = data
    return data


def _parse_agenda_live(raw: object) -> bool:  # pyrighter: edge
    if not isinstance(raw, Mapping):
        return False
    return bool(cast("Mapping[str, object]", raw).get("live"))


def _live(ctx: Context) -> bool:
    return _parse_agenda_live(ctx.cache.get("agenda"))


def _stage_count(counts: Mapping[str, int], st: Stage) -> int:  # pyrighter: edge
    return counts[st.value]


def _text(data: model.Listing) -> str:
    counts = data["counts"]
    late = _stage_count(counts, Stage.OVERDUE)
    if late:
        return f"{late} late"
    if _stage_count(counts, Stage.DUE):
        return f"{_stage_count(counts, Stage.DUE)} now"
    soon = (
        _stage_count(counts, Stage.WEEK)
        + _stage_count(counts, Stage.SOON)
        + _stage_count(counts, Stage.URGENT)
    )
    return str(soon)


def _tooltip(data: model.Listing) -> str:
    st = data["stats"]
    rows = [f"🔥 {st['streak']} on time · this week {st['score']} pts"]
    for it in data["items"][:8]:
        st_enum = _parse_stage(it["stage"]) or Stage.LATER
        rows.append(f"{STAGE_MARKS[st_enum]} {it['title']} · {it['countdown']}")
    if not data["items"]:
        rows.append("Nothing owed")
    return "\n".join(rows)


if ENABLED:

    @item("deadlines", label="Due", order=30)
    @every(seconds=30)
    def refresh(ctx: Context) -> Output:
        data = _listing(ctx)
        now = time.time()
        last = ctx.cache.get("deadlines_last_refresh")
        ctx.cache["deadlines_last_refresh"] = now
        token = nag.open_token(
            [
                {"uid": i["uid"], "stage": i["stage"], "snoozed_until": i["snoozed_until"]}
                for i in data["items"]
            ],
            now,
            last if isinstance(last, float) else None,
            live=_live(ctx),
        )
        worst = _parse_stage(data["worst"])
        out: Output = {
            "text": _text(data),
            "icon": ("appointment-missed" if worst in (Stage.DUE, Stage.OVERDUE) else "view-calendar-tasks"),
            "tooltip": _tooltip(data),
            "alert": ALERT.get(worst, "") if worst is not None else "",
            "open_popup": token,
        }
        if worst is Stage.WEEK:
            out["dot"] = "#f6c400"
        return out

    @popup("deadlines")
    def board(ctx: Context) -> dict[str, object]:
        data = _listing(ctx)
        # A reschedule's buffer warnings show once, on the popup it refreshed.
        warnings = ctx.cache.pop("deadlines_warnings", [])
        return {"component": "Deadlines.qml", **data, "warnings": warnings}

    @action("deadlines", "done")
    def done(ctx: Context, payload: str) -> None:
        req = parse_done(payload)
        _store().done(req.uid, req.note, datetime.now(timezone.utc))

    @action("deadlines", "snooze")
    def snooze(ctx: Context, payload: str) -> None:
        req = parse_snooze(payload)
        _store().snooze(req.uid, req.choice, datetime.now(timezone.utc))

    @action("deadlines", "reschedule")
    def reschedule(ctx: Context, payload: str) -> None:
        req = parse_reschedule(payload)
        store = _store()
        current = store.get(req.uid).due.astimezone(store.tz)
        if not req.to:
            raise model.RuleError("pick a new date")
        to = model.parse_when(req.to, store.tz, current.time())
        ctx.cache["deadlines_warnings"] = store.reschedule(
            req.uid, to, req.reason, datetime.now(timezone.utc)
        )

    @action("deadlines", "cancel")
    def cancel(ctx: Context, payload: str) -> None:
        req = parse_cancel(payload)
        _store().cancel(req.uid, req.reason, datetime.now(timezone.utc))

    @action("deadlines", "agent")
    def start_agent(ctx: Context, payload: str) -> None:
        _store().start_agent(parse_agent(payload).uid, datetime.now(timezone.utc))
