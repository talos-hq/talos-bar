"""Pure-Markdown board parser, surgical transforms, and git-backed gamification stats.

`TASKS.md` stays 100% pure Markdown on disk. This module turns it into structured
sections/items for the interactive Tasks view, applies surgical line edits without
disturbing untouched bytes or agent notes, and derives XP/level/streak momentum
directly from `TASKS.md` and its local git history.
"""

from __future__ import annotations

import datetime as dt
import html
import re
import subprocess
from pathlib import Path
from typing import TypedDict

from talos_bar.tasks_md import Item, parse

DAILY_GOAL = 5
XP_PER_TASK = 10
XP_SUBTASK_BONUS = 5
XP_PER_CAPTURE = 2
XP_PER_STREAK_DAY = 25

RANKS: tuple[str, ...] = (
    "Spark",
    "Tinkerer",
    "Builder",
    "Craftsman",
    "Architect",
    "Trailblazer",
    "Vanguard",
    "Commander",
    "Legend",
    "Titan",
)

_LINE_PREFIX = re.compile(
    r"^(?P<indent>[ \t]*)(?P<bullet>(?:[-*+]|\d{1,9}[.)])[ \t]+)?"
    r"(?P<box>\[(?P<check>[ xX])\][ \t]+)?(?P<body>.*)$"
)
_DONE_DIFF_LINE = re.compile(r"^\+[ \t]*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)?\[[xX]\][ \t]+")
_MD_LINK = re.compile(r"\[([^\]]+)\]\(((?:https?|file|mailto):[^)\s]+)\)")
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_BOLD = re.compile(r"\*\*([^*\n]+)\*\*")
_ITALIC = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)")
_STRIKE = re.compile(r"~~([^~\n]+)~~")
_BARE_URL = re.compile(r'(?<!href=")(https?://[^\s<>"]*[^\s<>".,;:!?)\]\'])')


class NoteEntry(TypedDict):
    agent: str
    date: str
    text: str


class BoardItem(TypedDict):
    line: int
    id: str
    kind: str  # "checkbox" | "bullet"
    done: bool | None
    depth: int
    text: str
    richHtml: str
    claimedBy: list[str]
    notes: list[NoteEntry]
    subCount: int
    xp: int


class BoardSection(TypedDict):
    id: str
    title: str
    breadcrumb: str
    level: int
    line: int
    openCount: int
    doneCount: int
    noteCount: int
    items: list[BoardItem]


class SectionOption(TypedDict):
    line: int
    label: str


class GameStats(TypedDict):
    level: int
    rank: str
    totalXp: int
    levelXp: int
    nextLevelXp: int
    levelProgress: float
    doneToday: int
    dailyGoal: int
    streakDays: int
    streakActiveToday: bool
    openCount: int
    doneCount: int
    totalTasks: int
    noteCount: int
    claimedCount: int


class BoardPayload(TypedDict):
    sections: list[BoardSection]
    sectionOptions: list[SectionOption]
    stats: GameStats


def render_inline_markdown(text: str) -> str:
    """Render safe inline Markdown (bold, italic, code, strike, links) to QML RichText HTML."""
    placeholders: list[str] = []

    def stash(snippet: str) -> str:
        token = f"\x00MD{len(placeholders)}\x00"
        placeholders.append(snippet)
        return token

    # Extract inline code first so markdown syntax inside backticks stays literal.
    def _code(m: re.Match[str]) -> str:
        code = html.escape(m.group(1), quote=True)
        return stash(
            '<span style="font-family:monospace;background-color:#2b3137;'
            f'color:#8be9fd;">&nbsp;{code}&nbsp;</span>'
        )

    work = _INLINE_CODE.sub(_code, text)

    # Extract markdown links before escaping the surrounding text.
    def _link(m: re.Match[str]) -> str:
        label = html.escape(m.group(1), quote=True)
        href = html.escape(m.group(2), quote=True)
        return stash(f'<a href="{href}" style="color:#5bc0f8;text-decoration:underline;">{label}</a>')

    work = _MD_LINK.sub(_link, work)
    escaped = html.escape(work, quote=True)

    # Linkify bare URLs outside already-stashed anchors.
    def _bare(m: re.Match[str]) -> str:
        url = m.group(1)
        return stash(f'<a href="{url}" style="color:#5bc0f8;text-decoration:underline;">{url}</a>')

    escaped = _BARE_URL.sub(_bare, escaped)
    escaped = _BOLD.sub(r"<b>\1</b>", escaped)
    escaped = _STRIKE.sub(r"<s>\1</s>", escaped)
    escaped = _ITALIC.sub(r"<i>\1</i>", escaped)

    for idx, snippet in enumerate(placeholders):
        escaped = escaped.replace(f"\x00MD{idx}\x00", snippet)
    return escaped


def _xp_for_item(item: Item, sub_count: int) -> int:
    if item.check is None:
        return XP_PER_CAPTURE
    return XP_PER_TASK + (XP_SUBTASK_BONUS if sub_count > 0 else 0)


def _level_from_xp(total_xp: int) -> tuple[int, str, int, int, float]:
    """Progressive level curve: level L needs 50*L*(L+1)/2 cumulative XP to reach L+1."""
    xp = max(0, total_xp)
    level = 1
    floor = 0
    while True:
        span = 50 * (level + 1)
        if xp < floor + span:
            rank = RANKS[min(level - 1, len(RANKS) - 1)]
            within = xp - floor
            return level, rank, within, span, min(1.0, within / span)
        floor += span
        level += 1


def _git_activity(repo: Path, today: dt.date) -> tuple[int, int, int, bool]:
    """Scan local git history of TASKS.md for completions and streak days.

    Returns (historical_done, done_today, streak_days, streak_active_today).
    """
    if not (repo / ".git").exists():
        return 0, 0, 0, False
    try:
        proc = subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "log",
                "-n",
                "200",
                "--since=365 days ago",
                "--format=COMMIT:%cs",
                "-U0",
                "-p",
                "--",
                "TASKS.md",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return 0, 0, 0, False
    if proc.returncode != 0:
        return 0, 0, 0, False

    today_str = today.isoformat()
    active_days: set[dt.date] = set()
    done_by_day: dict[str, int] = {}
    current_day = ""
    for line in proc.stdout.splitlines():
        if line.startswith("COMMIT:"):
            current_day = line[7:].strip()
            try:
                active_days.add(dt.date.fromisoformat(current_day))
            except ValueError:
                current_day = ""
            continue
        if current_day and not line.startswith("+++") and _DONE_DIFF_LINE.match(line):
            done_by_day[current_day] = done_by_day.get(current_day, 0) + 1

    historical_done = sum(done_by_day.values())
    done_today = done_by_day.get(today_str, 0)
    streak_active_today = today in active_days
    cursor = today if streak_active_today else today - dt.timedelta(days=1)
    streak = 0
    while cursor in active_days:
        streak += 1
        cursor -= dt.timedelta(days=1)
    return historical_done, done_today, streak, streak_active_today


def compute_game_stats(
    text: str,
    repo: Path | None = None,
    today: dt.date | None = None,
) -> GameStats:
    """Derive XP, level, rank, daily progress, and streak from TASKS.md + git log."""
    doc = parse(text)
    open_count = sum(1 for it in doc.items if it.check == " ")
    done_count = sum(1 for it in doc.items if it.check in ("x", "X"))
    note_count = sum(1 for it in doc.items if it.check is None)
    claimed_count = sum(1 for it in doc.items if it.claimed_by and it.check not in ("x", "X"))

    day = today or dt.date.today()
    hist_done, done_today, streak_days, streak_active_today = (
        _git_activity(repo, day) if repo is not None else (0, 0, 0, False)
    )
    effective_done = max(done_count, hist_done)
    total_xp = (
        effective_done * XP_PER_TASK + len(doc.items) * XP_PER_CAPTURE + streak_days * XP_PER_STREAK_DAY
    )
    level, rank, level_xp, next_level_xp, progress = _level_from_xp(total_xp)
    return {
        "level": level,
        "rank": rank,
        "totalXp": total_xp,
        "levelXp": level_xp,
        "nextLevelXp": next_level_xp,
        "levelProgress": round(progress, 4),
        "doneToday": done_today,
        "dailyGoal": DAILY_GOAL,
        "streakDays": streak_days,
        "streakActiveToday": streak_active_today,
        "openCount": open_count,
        "doneCount": done_count,
        "totalTasks": open_count + done_count,
        "noteCount": note_count,
        "claimedCount": claimed_count,
    }


def parse_board(text: str, stats: GameStats | None = None) -> BoardPayload:
    """Turn TASKS.md into structured section cards for QML without hiding any items."""
    doc = parse(text)
    section_map: dict[tuple[str, ...], BoardSection] = {}
    sections: list[BoardSection] = []

    def ensure_section(path: list[str], line_idx: int) -> BoardSection:
        key = tuple(path)
        existing = section_map.get(key)
        if existing is not None:
            return existing
        if path:
            title = path[-1]
            breadcrumb = " / ".join(path[:-1])
            level = len(path)
            sec_id = "/".join(path)
        else:
            title = "Inbox"
            breadcrumb = ""
            level = 1
            sec_id = "__root__"
        sec: BoardSection = {
            "id": sec_id,
            "title": title,
            "breadcrumb": breadcrumb,
            "level": level,
            "line": line_idx,
            "openCount": 0,
            "doneCount": 0,
            "noteCount": 0,
            "items": [],
        }
        section_map[key] = sec
        sections.append(sec)
        return sec

    # Create sections in heading order so empty headings (like `# Top Items`) stay available as targets.
    for path, h_line in doc.headings:
        # Skip trailing blank placeholder headings like "## " with no title.
        if not path or not path[-1].strip():
            continue
        ensure_section(path, h_line)

    # Pre-compute direct child counts per item for subtask XP bonus.
    sub_counts: dict[int, int] = {}
    for idx, it in enumerate(doc.items):
        children = 0
        for other in doc.items[idx + 1 :]:
            if other.index > it.end:
                break
            if other.depth == it.depth + 1:
                children += 1
        sub_counts[it.index] = children

    for it in doc.items:
        sec = ensure_section(it.section, -1)
        sub_count = sub_counts.get(it.index, 0)
        done = None if it.check is None else it.check != " "
        if done is False:
            sec["openCount"] += 1
        elif done is True:
            sec["doneCount"] += 1
        else:
            sec["noteCount"] += 1
        entry: BoardItem = {
            "line": it.index,
            "id": it.id,
            "kind": "bullet" if it.check is None else "checkbox",
            "done": done,
            "depth": it.depth,
            "text": it.text,
            "richHtml": render_inline_markdown(it.text),
            "claimedBy": it.claimed_by,
            "notes": [{"agent": n.agent, "date": n.date, "text": n.body} for n in it.notes],
            "subCount": sub_count,
            "xp": _xp_for_item(it, sub_count),
        }
        sec["items"].append(entry)

    # Keep sections with items or top-level capture targets (drop trailing placeholders).
    visible_sections = [s for s in sections if s["items"] or s["level"] <= 2]
    section_options: list[SectionOption] = [
        {
            "line": s["line"],
            "label": f"{s['breadcrumb']} / {s['title']}" if s["breadcrumb"] else s["title"],
        }
        for s in visible_sections
    ]
    return {
        "sections": visible_sections,
        "sectionOptions": section_options,
        "stats": stats if stats is not None else compute_game_stats(text),
    }


def _split_lines(text: str) -> tuple[list[str], str]:
    lines = text.splitlines(keepends=True)
    eol = "\r\n" if lines and lines[0].endswith("\r\n") else "\n"
    return lines, eol


def _line_eol(line: str, default: str) -> str:
    if line.endswith("\r\n"):
        return "\r\n"
    if line.endswith("\n"):
        return "\n"
    return ""


def toggle_line(text: str, line_index: int) -> tuple[str, bool, int]:
    """Flip `[ ]` <-> `[x]` on `line_index`. Returns (new_text, now_done, xp_delta)."""
    lines, _ = _split_lines(text)
    if not 0 <= line_index < len(lines):
        raise ValueError(f"line index out of range: {line_index}")
    doc = parse(text)
    item = next((it for it in doc.items if it.index == line_index), None)
    sub_count = 0
    if item is not None:
        sub_count = sum(
            1 for other in doc.items if item.index < other.index <= item.end and other.depth == item.depth + 1
        )
    raw = lines[line_index]
    body = raw.rstrip("\r\n")
    m = _LINE_PREFIX.match(body)
    if m is None or m.group("check") is None:
        raise ValueError(f"line {line_index} is not a checkbox")
    was_done = m.group("check") != " "
    now_done = not was_done
    pos = m.start("check")
    lines[line_index] = raw[:pos] + ("x" if now_done else " ") + raw[pos + 1 :]
    xp = XP_PER_TASK + (XP_SUBTASK_BONUS if sub_count > 0 else 0)
    return "".join(lines), now_done, xp if now_done else -xp


def convert_bullet_to_task(text: str, line_index: int) -> str:
    """Toggle a plain bullet (`* foo`) into a checkbox (`* [ ] foo`) and vice versa."""
    lines, default_eol = _split_lines(text)
    if not 0 <= line_index < len(lines):
        raise ValueError(f"line index out of range: {line_index}")
    raw = lines[line_index]
    eol = _line_eol(raw, default_eol)
    body = raw.rstrip("\r\n")
    m = _LINE_PREFIX.match(body)
    if m is None:
        return text
    indent = m.group("indent") or ""
    bullet = m.group("bullet") or ""
    box = m.group("box")
    rest = m.group("body")
    if box is not None:
        # Checkbox -> plain bullet (keep indent and existing bullet, or fall back to "- ").
        marker = bullet if bullet else "- "
        lines[line_index] = f"{indent}{marker}{rest}{eol}"
    else:
        marker = bullet if bullet else "- "
        lines[line_index] = f"{indent}{marker}[ ] {rest}{eol}"
    return "".join(lines)


def edit_line_text(text: str, line_index: int, new_body: str) -> str:
    """Replace only the text payload on `line_index`, keeping indent, bullet, and checkbox."""
    cleaned = " ".join(new_body.split())
    if not cleaned:
        raise ValueError("item text cannot be empty")
    lines, default_eol = _split_lines(text)
    if not 0 <= line_index < len(lines):
        raise ValueError(f"line index out of range: {line_index}")
    raw = lines[line_index]
    eol = _line_eol(raw, default_eol)
    body = raw.rstrip("\r\n")
    m = _LINE_PREFIX.match(body)
    if m is None:
        lines[line_index] = cleaned + eol
        return "".join(lines)
    prefix = body[: m.start("body")]
    lines[line_index] = f"{prefix}{cleaned}{eol}"
    return "".join(lines)


def add_entry(text: str, body: str, *, kind: str = "task", section_line: int = -1) -> str:
    """Insert a new `- [ ] body` task or `* body` note into the target section."""
    cleaned = " ".join(body.split())
    if not cleaned:
        raise ValueError("entry text cannot be empty")
    lines, eol = _split_lines(text)
    doc = parse(text)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += eol

    target_heading: tuple[list[str], int] | None = None
    if section_line >= 0:
        target_heading = next((h for h in doc.headings if h[1] == section_line), None)
    if target_heading is None and doc.headings:
        # Default to the first non-empty heading (e.g. `# Top Items`).
        target_heading = next((h for h in doc.headings if h[0] and h[0][-1].strip()), None)

    if target_heading is None:
        prefix = "- [ ] " if kind == "task" else "* "
        lines.append(f"{prefix}{cleaned}{eol}")
        return "".join(lines)

    path, h_line = target_heading
    # Find the next heading after h_line to bound this section cleanly.
    next_heading = next((i for _, i in doc.headings if i > h_line), len(lines))
    direct_items = [it for it in doc.items if it.section == path and it.depth == 0]
    if direct_items:
        last = direct_items[-1]
        indent = " " * last.indent
        at = min(last.end + 1, next_heading)
        if kind == "task":
            task_siblings = [
                it for it in direct_items if it.check is not None and it.bullet in ("-", "*", "+")
            ]
            bullet = task_siblings[-1].bullet if task_siblings else "-"
            new_line = f"{indent}{bullet} [ ] {cleaned}{eol}"
        else:
            note_siblings = [it for it in direct_items if it.check is None and it.bullet in ("*", "-", "+")]
            bullet = note_siblings[-1].bullet if note_siblings else "*"
            new_line = f"{indent}{bullet} {cleaned}{eol}"
        lines.insert(at, new_line)
        return "".join(lines)

    # Empty section: insert right after the heading (and one blank line if present).
    at = h_line + 1
    while at < next_heading and not lines[at].strip():
        at += 1
    if at == h_line + 1:
        lines.insert(at, eol)
        at += 1
    indent = "  "
    new_line = f"{indent}- [ ] {cleaned}{eol}" if kind == "task" else f"{indent}* {cleaned}{eol}"
    lines.insert(at, new_line)
    # Keep a clean blank line before the next heading if directly adjacent.
    if at + 1 < len(lines) and lines[at + 1].lstrip().startswith("#"):
        lines.insert(at + 1, eol)
    return "".join(lines)


def add_section(text: str, title: str) -> str:
    """Append a new `# <title>` section cleanly to TASKS.md."""
    cleaned = " ".join(title.split()).lstrip("#").strip()
    if not cleaned:
        raise ValueError("section title cannot be empty")
    lines, eol = _split_lines(text)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += eol
    if lines and lines[-1].strip():
        lines.append(eol)
    lines.append(f"# {cleaned}{eol}")
    lines.append(eol)
    return "".join(lines)


def delete_line(text: str, line_index: int) -> str:
    """Remove `line_index` from TASKS.md without touching neighboring lines."""
    lines, _ = _split_lines(text)
    if not 0 <= line_index < len(lines):
        raise ValueError(f"line index out of range: {line_index}")
    del lines[line_index]
    return "".join(lines)
