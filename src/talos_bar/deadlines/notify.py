"""Desktop reminders from a systemd timer, so they fire even when the bar is down.

Run every few minutes; each run sends what has become due since the last and
remembers it (``~/.local/state/talos-deadlines/notified.json``). On a first run
only the tightest threshold already crossed is sent, not the whole ladder.
Keys include the DUE, so a reschedule re-arms every threshold.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import cast

from talos_bar import _env
from talos_bar.deadlines import model
from talos_bar.deadlines.store import Store

Send = Callable[[str, str, str], None]  # title, body, urgency ("normal" | "critical")

LADDER: tuple[tuple[str, timedelta], ...] = (
    ("7d", timedelta(days=7)),
    ("1d", timedelta(days=1)),
    ("60m", timedelta(minutes=60)),
    ("15m", timedelta(minutes=15)),
)
MORNING = time(9, 0)
NAG = timedelta(minutes=30)


def default_state() -> Path:
    base = _env.get_path(_env.EnvKey.XDG_STATE_HOME, Path.home() / ".local" / "state")
    return base / "talos-deadlines" / "notified.json"


def _load(path: Path) -> set[str]:
    try:
        raw = cast("object", json.loads(path.read_text()))
    except (OSError, ValueError):
        return set()
    if isinstance(raw, dict):
        sent = cast("dict[str, object]", raw).get("sent")
        if isinstance(sent, list):
            return {str(k) for k in cast("list[object]", sent)}
    return set()


def _save(path: Path, sent: set[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"sent": sorted(sent)}))
    os.replace(tmp, path)


def _notices(ob: model.Obligation, now: datetime, sent: set[str], store: Store) -> list[tuple[str, str, str]]:
    """New (title, body, urgency) for one obligation; marks what it decides on in `sent`."""
    if ob.snoozed(now):
        return []
    prefix = f"{ob.uid}@{int(ob.due.timestamp())}"
    start = ob.action_at
    when = model.local_label(start, store.tz)
    crit = ob.criteria.split("\n\n")[-1][:240] if ob.criteria else ""

    def mark_ladder() -> None:
        sent.update(f"{prefix}:{name}" for name, _ in LADDER)

    if now >= ob.due:
        mark_ladder()
        sent.add(f"{prefix}:due")
        key = f"{prefix}:overdue:{int((now - ob.due) / NAG)}"
        if key in sent:
            return []
        sent.add(key)
        late = model.human_delta(now - ob.due)
        return [
            (
                f"OVERDUE ({late}): {ob.title}",
                crit or "Mark it done, reschedule it, or cancel it.",
                "critical",
            )
        ]
    if now >= start or model.stage(ob, now) is model.Stage.DUE:
        mark_ladder()
        key = f"{prefix}:due"
        if key in sent:
            return []
        sent.add(key)
        return [(f"Due now: {ob.title}", crit or f"Due by {model.local_label(ob.due, store.tz)}", "critical")]
    left = start - now
    out: list[tuple[str, str, str]] = []
    crossed = [name for name, off in LADDER if left <= off]
    if crossed and f"{prefix}:{crossed[-1]}" not in sent:
        sent.update(f"{prefix}:{name}" for name in crossed)
        out.append((f"In {model.human_delta(left)}: {ob.title}", f"Starts {when}. {crit}".strip(), "normal"))
    local = now.astimezone(store.tz)
    if left <= model.SOON and local.time() >= MORNING:
        key = f"{prefix}:morning:{local.date().isoformat()}"
        if key not in sent:
            sent.add(key)
            if not out:
                out.append(
                    (
                        f"Today's reminder: {ob.title}",
                        f"Starts {when} (in {model.human_delta(left)}).",
                        "normal",
                    )
                )
    return out


def run(store: Store, state: Path, now: datetime, send: Send) -> int:
    """Send what is new; returns how many notifications went out."""
    sent = _load(state)
    count = 0
    live: set[str] = set()
    for ob in sorted(store.open(), key=lambda o: o.action_at):
        live.add(f"{ob.uid}@{int(ob.due.timestamp())}")
        for title, body, urgency in _notices(ob, now, sent, store):
            send(title, body, urgency)
            count += 1
    # Forget finished and moved items so the file stays small.
    _save(state, {k for k in sent if k.split(":", 1)[0] in live})
    return count


def desktop_send(title: str, body: str, urgency: str) -> None:
    """notify-send, else the freedesktop D-Bus call, else stderr."""
    icon = "appointment-missed" if urgency == "critical" else "appointment-soon"
    if shutil.which("notify-send"):
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run(
                ["notify-send", "-a", "Talos Due", "-u", urgency, "-i", icon, title, body],
                check=False,
                timeout=10,
            )
            return
    if shutil.which("gdbus"):
        hints = "{'urgency': <byte 2>}" if urgency == "critical" else "{}"
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run(
                [
                    "gdbus", "call", "--session",
                    "--dest", "org.freedesktop.Notifications",
                    "--object-path", "/org/freedesktop/Notifications",
                    "--method", "org.freedesktop.Notifications.Notify",
                    "Talos Due", "0", icon, title, body, "[]", hints, "-1",
                ],
                check=False,
                timeout=10,
            )  # fmt: skip
            return
    print(f"talos-deadlines: {title}: {body}", file=sys.stderr)
