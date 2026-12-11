"""TASKS.md checklist, from scripts/tasks_cli.py (carried over from
~/dev/nixos system/tasks).

`list` gives {open, synced, top}; `read` the whole file; `save64 <b64>`
commits an edit locally (a timer pushes it). Enabled when the tasks clone
exists (TASKS_REPO, default ~/dev/tasks). TALOS_BAR_TASKS_CMD, when set,
runs an external command instead.

Agents change the file through `talos-tasks` (talos_bar/tasks_md.py) while
the editor may hold a draft. A save merges the draft with such a change
(tasks_md.merge) and only stops on overlapping edits. The tab's badge counts
open items an agent has claimed.
"""

import base64
import json
import os
from hashlib import sha256
from pathlib import Path
from typing import TypedDict, cast

from talos_bar.glue import Context, Output, action, every, item, popup, run, run_script
from talos_bar.tasks_board import (
    BoardPayload,
    GameStats,
    add_entry,
    add_section,
    compute_game_stats,
    convert_bullet_to_task,
    delete_line,
    edit_line_text,
    parse_board,
    toggle_line,
)
from talos_bar.tasks_md import claimed_open, merge

CMD = os.environ.get("TALOS_BAR_TASKS_CMD", "")
REPO = Path(os.environ.get("TASKS_REPO", Path.home() / "dev" / "tasks"))
ENABLED = bool(CMD) or (REPO / ".git").exists()


class _SaveLineage(TypedDict):
    ancestors: set[bytes]
    text: str  # what our last save wrote, merged
    draft: str  # the editor text that save was given, before merging


class TaskLine(TypedDict, total=False):
    check: bool | None  # None: a plain bullet, not a checkbox
    text: str


class TaskList(TypedDict, total=False):
    """`tasks_cli list` output."""

    open: int
    synced: bool
    top: list[TaskLine]


class Editor(TypedDict):
    component: str
    text: str
    synced: bool
    board: BoardPayload


def _tasks(*args: str) -> str:
    if not CMD:
        return run_script("tasks_cli", *args)
    result = run([CMD, *args], timeout=25)
    # The external tasks command's read protocol uses print(file_text).
    return result.removesuffix("\n") if args == ("read",) else result


def _list(ctx: Context) -> TaskList:
    data = cast("TaskList", json.loads(_tasks("list") or "{}"))
    ctx.cache["tasks"] = data
    return data


def _stats_for(text: str) -> GameStats:
    return compute_game_stats(text, repo=None if CMD else REPO)


def _tooltip(
    data: TaskList,
    claimed: dict[str, list[str]] | None = None,
    stats: GameStats | None = None,
) -> str:
    claimed = claimed or {}
    marks: dict[bool | None, str] = {None: "•", True: "☑", False: "☐"}
    rows: list[str] = []
    if stats is not None:
        header = f"LVL {stats['level']} {stats['rank']} · ⚡ {stats['doneToday']}/{stats['dailyGoal']} today"
        if stats["streakDays"] > 0:
            header += f" · 🔥 {stats['streakDays']}d"
        rows.append(header)
    for t in data.get("top", []):
        text = t.get("text", "")
        agents = claimed.get(text)
        mark = f"  ⚙ {', '.join(agents)}" if agents else ""
        rows.append(f"{marks.get(t.get('check'), '•')} {text}{mark}")
    tip = "\n".join(rows) or "Nothing yet"
    return tip if data.get("synced", True) else tip + "\nedits waiting for the next sync"


def _local_text() -> str:
    if CMD:
        return ""
    try:
        return (REPO / "TASKS.md").read_text()
    except OSError:
        return ""


def _claimed(text: str) -> dict[str, list[str]]:
    """Open items an agent has claimed: text -> agents. Local clone only."""
    if not text:
        return {}
    return {it.text: it.claimed_by for it in claimed_open(text)}


def _persist_text(ctx: Context, text: str, base: str) -> None:
    """Merge-safe save through tasks_cli save64, preserving save lineage."""
    cached_chain = ctx.cache.get("tasks_save_chain")
    # Glue modules are reimported on hot reload; cache plain structural
    # data so the lineage does not depend on a previous module's class.
    chain: _SaveLineage | None = (
        cast("_SaveLineage", cached_chain) if isinstance(cached_chain, dict) else None
    )
    current = _tasks("read")
    base_hash = sha256(base.encode()).digest()
    # When the editor's base is one of our own saves, the file was last
    # written from our last draft (plus whatever that save merged in), so
    # the draft is the common ancestor; otherwise the editor's base is.
    # (.get: a chain cached by the module before a hot reload has no draft.)
    in_lineage = chain is not None and base_hash in chain["ancestors"]
    merge_base = chain.get("draft", chain["text"]) if in_lineage and chain is not None else base
    draft = text
    if current not in (merge_base, text):
        # Someone else (an agent's `talos-tasks`, another editor) changed
        # the file since: keep both sides unless they touched the same lines.
        merged = merge(text, merge_base, current)
        if merged is None:
            raise RuntimeError("TASKS.md changed outside this editor on the same lines; draft kept")
        text = merged
    if chain is None or not in_lineage:
        chain = {"ancestors": set(), "text": "", "draft": ""}
    chain["ancestors"].update(sha256(t.encode()).digest() for t in (base, draft, text))
    # A failed commit may still have written this text. Retain its lineage
    # so a later edit can retry without mistaking our own write for another editor.
    chain["text"] = text
    chain["draft"] = draft
    ctx.cache["tasks_save_chain"] = chain
    encoded = base64.b64encode(text.encode()).decode()
    if CMD:
        _tasks("save64", encoded)
    else:
        _tasks("save64", encoded, base64.b64encode(current.encode()).decode())


def _apply_board_op(text: str, req: dict[str, object]) -> str:
    op = str(req.get("op", ""))
    if op == "toggle":
        updated, _, _ = toggle_line(text, int(str(req["line"])))
        return updated
    if op == "convert":
        return convert_bullet_to_task(text, int(str(req["line"])))
    if op == "edit":
        return edit_line_text(text, int(str(req["line"])), str(req.get("body", "")))
    if op == "add":
        return add_entry(
            text,
            str(req.get("body", "")),
            kind=str(req.get("kind", "task")),
            section_line=int(str(req.get("sectionLine", -1))),
        )
    if op == "add_section":
        return add_section(text, str(req.get("title", "")))
    if op == "delete":
        return delete_line(text, int(str(req["line"])))
    raise ValueError(f"unknown board operation: {op!r}")


if ENABLED:

    @item("tasks", label="Tasks", order=20)
    @every(seconds=30)
    def refresh(ctx: Context) -> Output:
        data = _list(ctx)
        raw = _local_text()
        claimed = _claimed(raw)
        stats = _stats_for(raw) if raw else None
        out: Output = {
            "text": str(data.get("open", 0)),
            "icon": "view-task",
            "tooltip": _tooltip(data, claimed, stats),
        }
        if claimed:
            out["badge"] = f"⚙{len(claimed)}"  # open items an agent is working on
            out["badge_color"] = "#8e6cef"
        if not data.get("synced", True):
            out["dot"] = "#f67400"  # amber: committed locally, not pushed yet
        return out

    @popup("tasks")
    def editor(ctx: Context) -> Editor:
        cached = ctx.cache.get("tasks")
        data = cast("TaskList", cached) if isinstance(cached, dict) else _list(ctx)
        text = _tasks("read")
        stats = _stats_for(text)
        return {
            "component": "Tasks.qml",
            "text": text,
            "synced": data.get("synced", True),
            "board": parse_board(text, stats),
        }

    @action("tasks", "save")
    def save(ctx: Context, payload: str) -> None:
        edit = cast("dict[str, str]", json.loads(payload))
        _persist_text(ctx, edit["text"], edit["base"])

    @action("tasks", "board_op")
    def board_op(ctx: Context, payload: str) -> None:
        req = cast("dict[str, object]", json.loads(payload))
        src = str(req["text"]) if "text" in req else _tasks("read")
        base = str(req.get("base", src))
        updated = _apply_board_op(src, req)
        _persist_text(ctx, updated, base)
