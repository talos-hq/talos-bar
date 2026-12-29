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
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from hashlib import sha256
from pathlib import Path
from typing import TypedDict, cast

from talos_bar import _env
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

CMD = _env.get(_env.EnvKey.TALOS_BAR_TASKS_CMD)
REPO = _env.get_path(_env.EnvKey.TASKS_REPO, Path.home() / "dev" / "tasks")
ENABLED = bool(CMD) or (REPO / ".git").exists()


class _SaveLineage(TypedDict):
    ancestors: set[bytes]
    text: str  # what our last save wrote, merged
    draft: str  # the editor text that save was given, before merging


@dataclass(frozen=True, slots=True)
class TaskEntry:
    """One top-level entry from `tasks_cli list`."""

    text: str
    check: bool | None = None


@dataclass(frozen=True, slots=True)
class TaskListData:
    """Typed `tasks_cli list` payload."""

    open: int = 0
    synced: bool = True
    top: tuple[TaskEntry, ...] = ()


@dataclass(frozen=True, slots=True)
class SaveRequest:
    """Payload sent by Tasks.qml on explicit/auto save."""

    text: str
    base: str


class BoardOpKind(Enum):
    """Supported structured board mutations from Tasks.qml."""

    TOGGLE = "toggle"
    CONVERT = "convert"
    EDIT = "edit"
    ADD = "add"
    ADD_SECTION = "add_section"
    DELETE = "delete"


class EntryKind(Enum):
    """Supported entry types added to a TASKS.md section."""

    TASK = "task"
    BULLET = "bullet"


@dataclass(frozen=True, slots=True)
class BoardOpRequest:
    """Typed board operation parsed at the QML JSON boundary."""

    op: BoardOpKind
    line: int | None = None
    body: str = ""
    entry_kind: EntryKind = EntryKind.TASK
    section_line: int = -1
    title: str = ""
    text: str | None = None
    base: str | None = None


class Editor(TypedDict):
    component: str
    text: str
    synced: bool
    board: BoardPayload


def _as_mapping(raw: object) -> Mapping[str, object]:  # pyrighter: edge
    if not isinstance(raw, Mapping):
        raise ValueError("expected JSON object")
    data = cast("Mapping[object, object]", raw)
    if not all(isinstance(k, str) for k in data):
        raise ValueError("expected JSON object with string keys")
    return cast("Mapping[str, object]", data)


def _opt_str(raw: Mapping[str, object], key: str, default: str = "") -> str:  # pyrighter: edge
    val = raw.get(key)
    return default if val is None else str(val)


def _opt_int(raw: Mapping[str, object], key: str, default: int) -> int:  # pyrighter: edge
    val = raw.get(key)
    return default if val is None else int(str(val))


def parse_task_list(raw: str) -> TaskListData:
    """Parse `tasks_cli list` JSON stdout into a frozen TaskListData."""
    loaded = cast("object", json.loads(raw or "{}"))
    obj: Mapping[str, object] = _as_mapping(loaded) if isinstance(loaded, Mapping) else {}
    open_val = obj.get("open")
    open_count = open_val if isinstance(open_val, int) and not isinstance(open_val, bool) else 0
    synced_val = obj.get("synced")
    synced = synced_val if isinstance(synced_val, bool) else True
    top_raw = obj.get("top")
    entries: list[TaskEntry] = []
    if isinstance(top_raw, list):
        for entry in cast("list[object]", top_raw):
            if not isinstance(entry, Mapping):
                continue
            item_map = _as_mapping(entry)
            chk = item_map.get("check")
            entries.append(
                TaskEntry(
                    text=_opt_str(item_map, "text"),
                    check=chk if isinstance(chk, bool) else None,
                )
            )
    return TaskListData(open=open_count, synced=synced, top=tuple(entries))


def parse_save_request(payload: str) -> SaveRequest:
    """Parse the QML save payload JSON into a SaveRequest."""
    obj = _as_mapping(cast("object", json.loads(payload)))
    return SaveRequest(text=str(obj["text"]), base=str(obj["base"]))


def parse_board_op(payload: str) -> BoardOpRequest:
    """Parse a QML board_op payload JSON into a typed BoardOpRequest."""
    obj = _as_mapping(cast("object", json.loads(payload)))
    op_raw = _opt_str(obj, "op")
    try:
        op = BoardOpKind(op_raw)
    except ValueError as exc:
        raise ValueError(f"unknown board operation: {op_raw!r}") from exc
    line_raw = obj.get("line")
    line = int(str(line_raw)) if line_raw is not None else None
    text_raw = obj.get("text")
    base_raw = obj.get("base")
    kind_raw = _opt_str(obj, "kind", EntryKind.TASK.value)
    entry_kind = EntryKind.BULLET if kind_raw == EntryKind.BULLET.value else EntryKind.TASK
    return BoardOpRequest(
        op=op,
        line=line,
        body=_opt_str(obj, "body"),
        entry_kind=entry_kind,
        section_line=_opt_int(obj, "sectionLine", -1),
        title=_opt_str(obj, "title"),
        text=str(text_raw) if text_raw is not None else None,
        base=str(base_raw) if base_raw is not None else None,
    )


def _tasks(*args: str) -> str:
    if not CMD:
        return run_script("tasks_cli", *args)
    result = run([CMD, *args], timeout=25)
    # The external tasks command's read protocol uses print(file_text).
    return result.removesuffix("\n") if args == ("read",) else result


def _list(ctx: Context) -> TaskListData:
    data = parse_task_list(_tasks("list"))
    ctx.cache["tasks"] = data
    return data


def _stats_for(text: str) -> GameStats:
    return compute_game_stats(text, repo=None if CMD else REPO)


def _tooltip(
    data: TaskListData,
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
    for entry in data.top:
        agents = claimed.get(entry.text)
        mark = f"  ⚙ {', '.join(agents)}" if agents else ""
        rows.append(f"{marks.get(entry.check, '•')} {entry.text}{mark}")
    tip = "\n".join(rows) or "Nothing yet"
    return tip if data.synced else tip + "\nedits waiting for the next sync"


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


def _entry_kind_wire(kind: EntryKind) -> str:  # pyrighter: edge
    return kind.value


def _apply_board_op(text: str, req: BoardOpRequest) -> str:
    if req.op is BoardOpKind.TOGGLE:
        assert req.line is not None
        updated, _, _ = toggle_line(text, req.line)
        return updated
    if req.op is BoardOpKind.CONVERT:
        assert req.line is not None
        return convert_bullet_to_task(text, req.line)
    if req.op is BoardOpKind.EDIT:
        assert req.line is not None
        return edit_line_text(text, req.line, req.body)
    if req.op is BoardOpKind.ADD:
        return add_entry(text, req.body, kind=_entry_kind_wire(req.entry_kind), section_line=req.section_line)
    if req.op is BoardOpKind.ADD_SECTION:
        return add_section(text, req.title)
    if req.op is BoardOpKind.DELETE:
        assert req.line is not None
        return delete_line(text, req.line)
    raise ValueError(f"unknown board operation: {req.op!r}")


if ENABLED:

    @item("tasks", label="Tasks", order=20)
    @every(seconds=30)
    def refresh(ctx: Context) -> Output:
        data = _list(ctx)
        raw = _local_text()
        claimed = _claimed(raw)
        stats = _stats_for(raw) if raw else None
        out: Output = {
            "text": str(data.open),
            "icon": "view-task",
            "tooltip": _tooltip(data, claimed, stats),
        }
        if claimed:
            out["badge"] = f"⚙{len(claimed)}"  # open items an agent is working on
            out["badge_color"] = "#8e6cef"
        if not data.synced:
            out["dot"] = "#f67400"  # amber: committed locally, not pushed yet
        return out

    @popup("tasks")
    def editor(ctx: Context) -> Editor:
        cached = ctx.cache.get("tasks")
        data = cached if isinstance(cached, TaskListData) else _list(ctx)
        text = _tasks("read")
        stats = _stats_for(text)
        return {
            "component": "Tasks.qml",
            "text": text,
            "synced": data.synced,
            "board": parse_board(text, stats),
        }

    @action("tasks", "save")
    def save(ctx: Context, payload: str) -> None:
        edit = parse_save_request(payload)
        _persist_text(ctx, edit.text, edit.base)

    @action("tasks", "board_op")
    def board_op(ctx: Context, payload: str) -> None:
        req = parse_board_op(payload)
        src = req.text if req.text is not None else _tasks("read")
        base = req.base if req.base is not None else src
        updated = _apply_board_op(src, req)
        _persist_text(ctx, updated, base)
