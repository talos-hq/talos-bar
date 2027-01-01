"""The obligations store: a git repository holding a vdir of one VTODO per file.

Layout: ``<root>/todos/<uid>.ics`` (the vdir vdirsyncer and todoman use, and
KOrganizer's iCal-directory resource reads). Every change is written to a
temporary file and renamed over the old one, under a lock, then committed on
its own, so git history is the audit trail of what was done, moved and why.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import subprocess
import tempfile
import uuid
from collections.abc import Generator
from datetime import datetime, time, timedelta, timezone, tzinfo
from pathlib import Path

from talos_bar import _env
from talos_bar.deadlines import agent, ics, model
from talos_bar.deadlines.model import Obligation, RuleError

# Default VALARMs on new obligations, for other clients that read the store.
ALARMS = ("-P7D", "-P1D", "-PT1H", "-PT15M")
EVENING = time(18, 15)  # "tonight" and "tomorrow" snoozes land here


def default_root() -> Path:
    return _env.get_path(_env.EnvKey.DEADLINES_REPO, Path.home() / "dev" / "obligations")


def local_tz() -> tzinfo:
    tz = datetime.now().astimezone().tzinfo
    try:
        from tzlocal import get_localzone

        return get_localzone()
    except Exception:  # a fixed offset is still correct today
        return tz or timezone.utc


def _safe(uid: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]", "_", uid)
    if name != uid or len(name) > 120:
        name = f"{name[:80]}-{hashlib.sha1(uid.encode()).hexdigest()[:10]}"
    return name


class Store:
    def __init__(self, root: Path | None = None, tz: tzinfo | None = None) -> None:
        self.root = root or default_root()
        self.dir = self.root / "todos"
        self.tz = tz or local_tz()

    # --- files --------------------------------------------------------------

    def path_of(self, uid: str) -> Path:
        return self.dir / f"{_safe(uid)}.ics"

    def load(self) -> list[Obligation]:
        if not self.dir.is_dir():
            return []
        out: list[Obligation] = []
        for path in sorted(self.dir.glob("*.ics")):
            try:
                todo = ics.parse(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError):
                continue
            if todo.get("UID"):
                out.append(Obligation(todo, self.tz))
        return out

    def open(self) -> list[Obligation]:
        return [ob for ob in self.load() if ob.is_open]

    def get(self, uid: str) -> Obligation:
        path = self.path_of(uid)
        if path.is_file():
            return Obligation(ics.parse(path.read_text(encoding="utf-8")), self.tz)
        for ob in self.load():  # a file named by another client
            if ob.uid == uid:
                return ob
        raise RuleError(f"no obligation {uid!r}")

    @property
    def is_git(self) -> bool:
        return (self.root / ".git").exists()

    @contextlib.contextmanager
    def lock(self) -> Generator[None, None, None]:
        lock_dir = self.root / ".git" if (self.root / ".git").is_dir() else self.root
        lock_dir.mkdir(parents=True, exist_ok=True)
        with open(lock_dir / "talos-deadlines.lock", "a+") as fh:
            try:
                import fcntl

                fcntl.flock(fh, fcntl.LOCK_EX)
            except ImportError:  # Windows: one writer at a time is the norm there
                pass
            yield

    def _write(self, ob: Obligation, message: str, path: Path | None = None) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        target = path or self.path_of(ob.uid)
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".tmp-", suffix=".ics")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
                fh.write(ics.dump(ob.todo))
            os.replace(tmp, target)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise
        self._commit(target, message)

    def _git(self, *args: str, timeout: float = 30) -> bool:
        try:
            result = subprocess.run(
                ["git", "-C", str(self.root), *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return result.returncode == 0

    def _commit(self, path: Path, message: str) -> None:
        if not self.is_git:
            return
        rel = str(path.relative_to(self.root))
        if not self._git("add", "--", rel):
            raise RuntimeError(f"git add {rel} failed")
        if self._git("diff", "--cached", "--quiet", "--", rel):
            return  # nothing changed
        if not self._git("commit", "-q", "-m", message, "--only", "--", rel):
            raise RuntimeError(f"git commit of {rel} failed")

    def _existing_path(self, uid: str) -> Path:
        path = self.path_of(uid)
        if path.is_file():
            return path
        for p in self.dir.glob("*.ics"):
            with contextlib.suppress(OSError, UnicodeDecodeError):
                if ics.parse(p.read_text(encoding="utf-8")).get("UID") == uid:
                    return p
        return path

    def save(self, ob: Obligation, message: str) -> None:
        self._write(ob, message, self._existing_path(ob.uid))

    # --- actions ------------------------------------------------------------

    def add(
        self,
        title: str,
        due: datetime,
        now: datetime,
        start: datetime | None = None,
        criteria: str = "",
        related_to: str | None = None,
        uid: str | None = None,
        source: str = "",
    ) -> Obligation:
        if not title.strip():
            raise RuleError("an obligation needs a title")
        if start is not None and start > due:
            raise RuleError("start is after due")
        todo = ics.new_todo(uid or f"{uuid.uuid4()}@talos-deadlines")
        ob = Obligation(todo, self.tz)
        todo.set("DTSTAMP", model.fmt_utc(now))
        todo.set("CREATED", model.fmt_utc(now))
        todo.set("SUMMARY", title.strip())
        if criteria:
            todo.set("DESCRIPTION", criteria)
        ob.set_due(due, start)
        todo.set("STATUS", "NEEDS-ACTION")
        todo.set("PRIORITY", "1")
        if related_to:
            todo.set("RELATED-TO", related_to)
        if source:
            todo.set("X-TALOS-SOURCE", source)
        for trigger in ALARMS:
            todo.nested += [
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                "DESCRIPTION:" + ics.escape(title.strip()),
                f"TRIGGER;RELATED=START:{trigger}" if start else f"TRIGGER;RELATED=END:{trigger}",
                "END:VALARM",
            ]
        with self.lock():
            if self.path_of(ob.uid).exists():
                raise RuleError(f"obligation {ob.uid!r} already exists")
            self._write(ob, f"Add: {title.strip()}")
        return ob

    def done(self, uid: str, note: str, now: datetime) -> Obligation:
        with self.lock():
            ob = self._open_one(uid)
            ob.todo.set("STATUS", "COMPLETED")
            ob.todo.set("COMPLETED", model.fmt_utc(now))
            ob.todo.set("PERCENT-COMPLETE", "100")
            ob.todo.remove("X-TALOS-SNOOZED-UNTIL")
            late = now > ob.due
            ob.note(now, "done" + (" (late)" if late else ""), note.strip())
            ob.touch(now)
            self.save(
                ob,
                f"Done{' late' if late else ''}: {ob.title}"
                + (f"\n\n{note.strip()}" if note.strip() else ""),
            )
        return ob

    def snooze(self, uid: str, choice: str, now: datetime) -> Obligation:
        with self.lock():
            ob = self._open_one(uid)
            if ob.snoozes >= model.SNOOZE_CAP:
                raise RuleError(
                    f"snoozed {model.SNOOZE_CAP} times already: reschedule or cancel it, with a reason"
                )
            until = self._snooze_until(choice, now)
            ob.todo.set("X-TALOS-SNOOZED-UNTIL", model.fmt_utc(until))
            ob.todo.set("X-TALOS-SNOOZES", str(ob.snoozes + 1))
            ob.note(now, f"snooze {choice}", f"until {model.local_label(until, self.tz)}")
            ob.touch(now)
            self.save(ob, f"Snooze ({ob.snoozes}/{model.SNOOZE_CAP}) {choice}: {ob.title}")
        return ob

    def _snooze_until(self, choice: str, now: datetime) -> datetime:
        local = now.astimezone(self.tz)
        if choice == "1h":
            return now + timedelta(hours=1)
        if choice == "tonight":
            at = datetime.combine(local.date(), EVENING, tzinfo=self.tz)
            if at <= now:
                raise RuleError("it is already past 6:15 PM: snooze 1h or until tomorrow")
            return at
        if choice == "tomorrow":
            return datetime.combine(local.date() + timedelta(days=1), EVENING, tzinfo=self.tz)
        raise RuleError(f"snooze for 1h, tonight or tomorrow, not {choice!r}")

    def reschedule(self, uid: str, to: datetime, reason: str, now: datetime) -> list[str]:
        """Move DUE (and the window with it). Returns buffer warnings for successors."""
        if not reason.strip():
            raise RuleError("a reschedule needs a reason")
        if to <= now:
            raise RuleError("the new date must be in the future")
        with self.lock():
            ob = self._open_one(uid)
            old_due = ob.due
            start = ob.start
            new_start = None if start is None else to - (old_due - start)
            ob.set_due(to, new_start)
            ob.todo.set("X-TALOS-RESCHEDULES", str(ob.reschedules + 1))
            ob.todo.remove("X-TALOS-SNOOZES")
            ob.todo.remove("X-TALOS-SNOOZED-UNTIL")
            moved = f"{model.local_label(old_due, self.tz)} -> {model.local_label(to, self.tz)}"
            ob.note(now, "reschedule", f"{reason.strip()} ({moved})")
            ob.touch(now)
            self.save(ob, f"Reschedule: {ob.title}\n\n{reason.strip()}")
        warnings: list[str] = []
        for other in self.open():
            if other.related_to == uid and other.action_at < to + model.BUFFER:
                warnings.append(
                    f"{other.title!r} starts {model.local_label(other.action_at, self.tz)}, "
                    f"less than {model.BUFFER.days} days after the new date: move it too?"
                )
        return warnings

    def cancel(self, uid: str, reason: str, now: datetime) -> Obligation:
        if not reason.strip():
            raise RuleError("a cancel needs a reason")
        with self.lock():
            ob = self._open_one(uid)
            ob.todo.set("STATUS", "CANCELLED")
            ob.todo.remove("X-TALOS-SNOOZED-UNTIL")
            ob.note(now, "cancel", reason.strip())
            ob.touch(now)
            self.save(ob, f"Cancel: {ob.title}\n\n{reason.strip()}")
        return ob

    def set_agent(self, uid: str, directory: str, prompt: str, now: datetime) -> Obligation:
        """Give an obligation the folder and prompt that Start with AI uses."""
        if not directory.strip() or not prompt.strip():
            raise RuleError("an agent needs a folder and a prompt")
        with self.lock():
            ob = self._open_one(uid)
            if (ob.agent_dir, ob.agent_prompt) == (directory.strip(), prompt.strip()):
                return ob
            ob.todo.set("X-TALOS-AGENT-DIR", directory.strip())
            ob.todo.set("X-TALOS-AGENT-PROMPT", prompt.strip())
            ob.touch(now)
            self.save(ob, f"Agent: {ob.title}")
        return ob

    def start_agent(self, uid: str, now: datetime, spawn: agent.Spawn = agent.spawn) -> Obligation:
        """Open the agent, then log it. The obligation stays open until it is done."""
        with self.lock():
            ob = self._open_one(uid)
            spawn(agent.plan(ob))
            ob.note(now, "agent started", "")
            ob.touch(now)
            self.save(ob, f"Start with AI: {ob.title}")
        return ob

    def update_from_source(
        self, uid: str, title: str, due: datetime, start: datetime | None, criteria: str, now: datetime
    ) -> bool:
        """The importer's edit of an open obligation. False when nothing changed."""
        with self.lock():
            ob = self.get(uid)
            if not ob.is_open:
                return False
            same = (
                ob.title == title
                and ob.criteria == criteria
                and ob.due == model.utc(due)
                and ob.start == (model.utc(start) if start else None)
            )
            if same:
                return False
            ob.todo.set("SUMMARY", title)
            ob.todo.set("DESCRIPTION", criteria)
            ob.set_due(due, start)
            ob.touch(now)
            self.save(ob, f"Update from source: {title}")
        return True

    def _open_one(self, uid: str) -> Obligation:
        ob = self.get(uid)
        if not ob.is_open:
            raise RuleError(f"{ob.title!r} is already {ob.status.lower()}")
        return ob

    # --- sync ---------------------------------------------------------------

    def unpushed(self) -> int:
        if not self.is_git:
            return 0
        try:
            out = subprocess.run(
                ["git", "-C", str(self.root), "rev-list", "--count", "@{u}..HEAD"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return 0
        return int(out.stdout.strip() or 0) if out.returncode == 0 else 0

    def sync(self) -> bool:
        """Pull (rebase) then push, as tasks_cli does; one file per item keeps conflicts rare."""
        if not self.is_git:
            return False
        with self.lock():
            pulled = self._git("pull", "-q", "--rebase", "--autostash", timeout=60)
            if not pulled:
                self._git("rebase", "--abort")
            pushed = self._git("push", "-q", "origin", "HEAD", timeout=60)
        return pulled and pushed
