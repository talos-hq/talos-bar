"""Seed obligations from a compliance timeline's Markdown table (talos-bar#68).

Reads every table whose header has a Date column; the Time Window, Phase and
Milestone columns are found by name. A row becomes one VTODO: DTSTART/DUE from
the date and window (in `tz`), the milestone's first clause as the title and
the whole cell as done criteria. Consecutive rows are chained with RELATED-TO
so a reschedule can warn when it eats the next milestone's buffer.

The UID comes from the source file, the phase and the milestone text, not the
date, so a row moved in the Markdown updates its obligation in place. A
completed or cancelled obligation is never reopened by an import.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, time, tzinfo
from pathlib import Path

from talos_bar.deadlines.store import Store

DATE_FORMATS = ("%a %b %d, %Y", "%b %d, %Y", "%a %B %d, %Y", "%B %d, %Y", "%Y-%m-%d")
_CLOCK = re.compile(r"(\d{1,2})(?::(\d{2}))?\s*([AaPp][Mm])?")


@dataclass(frozen=True)
class Row:
    uid: str
    title: str
    criteria: str
    start: datetime
    due: datetime
    source: str


def plain(md: str) -> str:
    """Markdown inline -> text: drop emphasis, code ticks and links' URLs."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", md)
    text = text.replace("**", "").replace("`", "")
    text = re.sub(r"(?<!\w)\*([^*]+)\*(?!\w)", r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


def title_of(milestone: str) -> str:
    text = re.sub(r"\s*\([^)]*\)", "", plain(milestone))
    text = re.sub(r"\s+", " ", text).strip()
    cut = len(text)
    for sep in ("; ", ", ", ". ", ": "):
        i = text.find(sep, 20)
        if 0 <= i < cut:
            cut = i
    text = text[:cut].rstrip(" .;:,")
    return text if len(text) <= 100 else text[:99].rstrip() + "…"


def _clock(token: str, meridiem: str) -> time:
    m = _CLOCK.fullmatch(token.strip())
    if not m:
        raise ValueError(token)
    hour, minute = int(m.group(1)), int(m.group(2) or 0)
    mer = (m.group(3) or meridiem).lower()
    if mer == "pm" and hour != 12:
        hour += 12
    if mer == "am" and hour == 12:
        hour = 0
    return time(hour, minute)


def parse_window(cell: str) -> tuple[time, time]:
    """'6:15 - 7:30 PM', '11:30 AM - 1:00 PM', '6:15 PM' (an hour); en and em dashes too."""
    found = [_CLOCK.search(part) for part in re.split("\\s*[\u2013\u2014-]\\s*", plain(cell))]
    clocks = [m for m in found if m is not None]
    if not clocks:
        raise ValueError(cell)
    first, last = clocks[0], clocks[-1]
    end_mer = last.group(3) or "pm"
    start = _clock(first.group(0), first.group(3) or end_mer)
    if len(clocks) == 1:
        return start, time(min(23, start.hour + 1), start.minute)
    end = _clock(last.group(0), end_mer)
    if first.group(3) is None and start > end:
        start = _clock(first.group(0), "am")  # "11:30 - 1:00 PM" means 11:30 AM
    return start, end


def _date(cell: str) -> datetime | None:
    text = plain(cell)
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            pass
    return None


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def parse(text: str, source: str, tz: tzinfo) -> list[Row]:
    rows: list[Row] = []
    header: list[str] | None = None
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            header = None
            continue
        cells = _cells(line)
        if header is None:
            header = [plain(c).lower() for c in cells]
            continue
        if all(re.fullmatch(r":?-{3,}:?", c) for c in cells):
            continue
        cols = {name: i for i, name in enumerate(header)}
        date_i = next((i for n, i in cols.items() if "date" in n), None)
        if date_i is None or date_i >= len(cells):
            continue
        day = _date(cells[date_i])
        if day is None:
            continue
        time_i = next((i for n, i in cols.items() if "time" in n), None)
        phase_i = next((i for n, i in cols.items() if "phase" in n or "track" in n), None)
        mile_i = next((i for n, i in cols.items() if "milestone" in n or "criteria" in n), len(header) - 1)
        try:
            begin, end = parse_window(cells[time_i]) if time_i is not None else (time(9, 0), time(17, 0))
        except (ValueError, AttributeError):
            begin, end = time(9, 0), time(17, 0)
        phase = plain(cells[phase_i]) if phase_i is not None and phase_i < len(cells) else ""
        milestone = cells[mile_i] if mile_i < len(cells) else ""
        key = f"{Path(source).name}|{phase}|{plain(milestone)[:120]}"
        uid = hashlib.sha1(key.encode()).hexdigest()[:20] + "@talos-deadlines"
        criteria = f"{phase}\n\n{plain(milestone)}" if phase else plain(milestone)
        rows.append(
            Row(
                uid=uid,
                title=title_of(milestone),
                criteria=criteria,
                start=datetime.combine(day.date(), begin, tzinfo=tz),
                due=datetime.combine(day.date(), end, tzinfo=tz),
                source=Path(source).name,
            )
        )
    return rows


def apply(store: Store, rows: list[Row], now: datetime) -> dict[str, int]:
    counts = {"added": 0, "updated": 0, "unchanged": 0}
    existing = {ob.uid for ob in store.load()}
    previous: str | None = None
    for row in rows:
        if row.uid in existing:
            changed = store.update_from_source(row.uid, row.title, row.due, row.start, row.criteria, now)
            counts["updated" if changed else "unchanged"] += 1
        else:
            store.add(
                row.title,
                due=row.due,
                start=row.start,
                criteria=row.criteria,
                related_to=previous,
                uid=row.uid,
                source=row.source,
                now=now,
            )
            existing.add(row.uid)
            counts["added"] += 1
        previous = row.uid
    return counts
