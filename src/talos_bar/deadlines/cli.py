"""talos-deadlines: sticky obligations (VTODOs in a git-backed vdir).

    talos-deadlines list                       JSON: items, counts, worst stage, stats
    talos-deadlines add --title T --due WHEN [--start WHEN] [--criteria TEXT] [--related-to UID]
    talos-deadlines done UID [--note TEXT]
    talos-deadlines snooze UID {1h,tonight,tomorrow}      (at most 3 per obligation)
    talos-deadlines reschedule UID --to WHEN --reason TEXT
    talos-deadlines cancel UID --reason TEXT
    talos-deadlines import-md FILE [--tz ZONE]  seed from a Markdown timeline table
    talos-deadlines notify                      desktop reminders; run from a timer
    talos-deadlines sync                        git pull --rebase, then push

WHEN is local time: YYYY-MM-DD, YYYY-MM-DDTHH:MM or "YYYY-MM-DD HH:MM".
The store is $DEADLINES_REPO (default ~/dev/obligations), files under todos/.
Exit status 2 means a rule refused the action (the reason is on stderr).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, time, timezone
from pathlib import Path
from typing import cast

from talos_bar.deadlines import importer, model, notify
from talos_bar.deadlines.store import Store


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="talos-deadlines", description=(__doc__ or "").split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    add = sub.add_parser("add")
    add.add_argument("--title", required=True)
    add.add_argument("--due", required=True)
    add.add_argument("--start")
    add.add_argument("--criteria", default="")
    add.add_argument("--related-to")
    done = sub.add_parser("done")
    done.add_argument("uid")
    done.add_argument("--note", default="")
    snooze = sub.add_parser("snooze")
    snooze.add_argument("uid")
    snooze.add_argument("choice", choices=["1h", "tonight", "tomorrow"])
    resched = sub.add_parser("reschedule")
    resched.add_argument("uid")
    resched.add_argument("--to", default="")
    resched.add_argument("--reason", default="")
    cancel = sub.add_parser("cancel")
    cancel.add_argument("uid")
    cancel.add_argument("--reason", default="")
    agent = sub.add_parser("agent")
    agent.add_argument("uid")
    agent.add_argument("--dir", required=True)
    agent.add_argument("--prompt", required=True)
    start = sub.add_parser("start")
    start.add_argument("uid")
    imp = sub.add_parser("import-md")
    imp.add_argument("file", type=Path)
    imp.add_argument("--tz", default="America/Los_Angeles")
    sub.add_parser("notify")
    sub.add_parser("sync")
    return p


def _print(obj: object) -> None:
    print(json.dumps(obj, indent=1, ensure_ascii=False))


def main(argv: list[str] | None = None) -> int:
    ns = cast("dict[str, object]", vars(_parser().parse_args(argv)))

    def arg(name: str) -> str:
        value = ns.get(name)
        return "" if value is None else str(value)

    store = Store()
    now = datetime.now(timezone.utc)
    cmd = arg("cmd")
    try:
        if cmd == "list":
            data = model.listing(store.load(), now, store.tz)
            _print({**data, "synced": store.unpushed() == 0})
        elif cmd == "add":
            due = model.parse_when(arg("due"), store.tz, time(17, 0))
            start = model.parse_when(arg("start"), store.tz) if arg("start") else None
            ob = store.add(
                arg("title"),
                due=due,
                start=start,
                criteria=arg("criteria"),
                related_to=arg("related_to") or None,
                now=now,
            )
            _print({"uid": ob.uid})
        elif cmd == "done":
            store.done(arg("uid"), arg("note"), now)
        elif cmd == "snooze":
            store.snooze(arg("uid"), arg("choice"), now)
        elif cmd == "reschedule":
            to_raw = arg("to")
            if not to_raw:
                raise model.RuleError("a reschedule needs --to (a new date)")
            uid = arg("uid")
            current = store.get(uid).due.astimezone(store.tz)
            to = model.parse_when(to_raw, store.tz, current.time())
            warnings = store.reschedule(uid, to, arg("reason"), now)
            _print({"warnings": warnings})
        elif cmd == "cancel":
            store.cancel(arg("uid"), arg("reason"), now)
        elif cmd == "agent":
            store.set_agent(arg("uid"), arg("dir"), arg("prompt"), now)
        elif cmd == "start":
            store.start_agent(arg("uid"), now)
        elif cmd == "import-md":
            from zoneinfo import ZoneInfo

            path = Path(arg("file"))
            rows = importer.parse(path.read_text(encoding="utf-8"), path.name, ZoneInfo(arg("tz")))
            _print(importer.apply(store, rows, now))
        elif cmd == "notify":
            notify.run(store, notify.default_state(), now, notify.desktop_send)
        elif cmd == "sync":
            return 0 if store.sync() else 1
    except model.RuleError as exc:
        print(f"talos-deadlines: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
