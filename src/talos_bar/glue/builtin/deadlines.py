"""Due: sticky obligations (tax and compliance deadlines) that cannot scroll away.

Reads the VTODO vdir in $DEADLINES_REPO (default ~/dev/obligations, files under
todos/) through talos_bar.deadlines; enabled only when that directory is a git
repository. The chip turns amber, then pulses, then goes solid red once
something is late, and the popup opens by itself when an obligation comes due,
every 30 minutes while one is overdue and not snoozed, and after a resume. A
live meeting (the agenda's cache) holds the nag until it ends. The popup offers
only Done, Snooze, Reschedule (date + reason) and Cancel (reason): no dismiss.
See docs/DEADLINES.md and talos-bar#64.
"""

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import cast

from talos_bar.deadlines import model, nag
from talos_bar.deadlines.store import Store
from talos_bar.glue import Context, Output, action, every, item, popup

REPO = Path(os.environ.get("DEADLINES_REPO") or Path.home() / "dev" / "obligations")
ENABLED = (REPO / ".git").exists()

ALERT = {"week": "", "soon": "soon", "urgent": "urgent", "due": "due", "overdue": "overdue"}


def _store() -> Store:
    return Store(REPO)


def _listing(ctx: Context) -> model.Listing:
    store = _store()
    data = model.listing(store.load(), datetime.now(timezone.utc), store.tz)
    ctx.cache["deadlines"] = data
    return data


def _live(ctx: Context) -> bool:
    agenda = ctx.cache.get("agenda")
    return isinstance(agenda, dict) and bool(cast("dict[str, object]", agenda).get("live"))


def _text(data: model.Listing) -> str:
    counts = data["counts"]
    late = counts["overdue"]
    if late:
        return f"{late} late"
    if counts["due"]:
        return f"{counts['due']} now"
    soon = counts["week"] + counts["soon"] + counts["urgent"]
    return str(soon)


def _tooltip(data: model.Listing) -> str:
    st = data["stats"]
    rows = [f"🔥 {st['streak']} on time · this week {st['score']} pts"]
    marks = {"overdue": "🟥", "due": "🟥", "urgent": "🟧", "soon": "🟧", "week": "🟨", "later": "▫️"}
    for it in data["items"][:8]:
        rows.append(f"{marks[it['stage']]} {it['title']} · {it['countdown']}")
    if not data["items"]:
        rows.append("Nothing owed")
    return "\n".join(rows)


def _payload(raw: str) -> dict[str, str]:
    obj = cast("object", json.loads(raw))
    if not isinstance(obj, dict):
        raise ValueError("payload must be a JSON object")
    return {str(k): str(v) for k, v in cast("dict[object, object]", obj).items()}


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
        worst = data["worst"]
        out: Output = {
            "text": _text(data),
            "icon": "appointment-missed" if worst in ("due", "overdue") else "view-calendar-tasks",
            "tooltip": _tooltip(data),
            "alert": ALERT.get(worst, ""),
            "open_popup": token,
        }
        if worst == "week":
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
        req = _payload(payload)
        _store().done(req["uid"], req.get("note", ""), datetime.now(timezone.utc))

    @action("deadlines", "snooze")
    def snooze(ctx: Context, payload: str) -> None:
        req = _payload(payload)
        _store().snooze(req["uid"], req.get("choice", ""), datetime.now(timezone.utc))

    @action("deadlines", "reschedule")
    def reschedule(ctx: Context, payload: str) -> None:
        req = _payload(payload)
        store = _store()
        current = store.get(req["uid"]).due.astimezone(store.tz)
        if not req.get("to"):
            raise model.RuleError("pick a new date")
        to = model.parse_when(req["to"], store.tz, current.time())
        ctx.cache["deadlines_warnings"] = store.reschedule(
            req["uid"], to, req.get("reason", ""), datetime.now(timezone.utc)
        )

    @action("deadlines", "cancel")
    def cancel(ctx: Context, payload: str) -> None:
        req = _payload(payload)
        _store().cancel(req["uid"], req.get("reason", ""), datetime.now(timezone.utc))
