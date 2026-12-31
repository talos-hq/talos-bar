"""Glue API: drop a Python file in a glue directory to add items to the bar.

from talos_bar.glue import Context, Output, every, item, on_click

@item("hello", label="Hello")
@every(seconds=5)
def refresh(ctx: Context) -> Output:
    return "hi"
"""

from __future__ import annotations

import contextlib
import importlib
import importlib.util
import inspect
import io
import subprocess
import sys
import threading
import traceback
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypedDict, cast


class Rich(TypedDict, total=False):
    text: str
    subtext: str  # a smaller second line under text (the clock's date)
    icon: str  # freedesktop icon name, e.g. "view-calendar-agenda"
    dot: str  # a small status dot after the icon, as a colour ("#e5322d")
    badge: str  # a short pill after the text ("$Paid"), drawn in badge_color
    badge_color: str
    tooltip: str
    hidden: bool  # nothing to show: the item takes no room on the bar
    # How loudly the cell asks for attention: "" (normal), "soon" (amber),
    # "urgent" (amber, pulsing), "due" (red, pulsing) or "overdue" (solid red).
    alert: str
    # Opens this item's popup when it differs from the token the previous
    # refresh returned. A changing token gives "open once per event": return
    # the same token while nothing new happened, a new one to open again, and
    # "" to stand down. The popup opens without taking the keyboard.
    open_popup: str


Output = str | Rich | None
RefreshFn = Callable[["Context"], Output]
ClickFn = Callable[["Context"], None]
# What a popup shows: a dict handed to QML as `content`. With no "component"
# key it is drawn by the built-in ListPopup.qml ({title, subtitle, rows:
# [{text, subtext, icon, url}]}); otherwise "component" names a .qml file
# beside the glue module (or a built-in one) that draws it.
PopupFn = Callable[["Context"], Mapping[str, object]]
# Called from a popup's QML through bar.action(id, name, payload).
ActionFn = Callable[["Context", str], None]


@dataclass
class Item:
    id: str
    label: str
    refresh: RefreshFn | None = None
    interval: float = 60.0
    click: ClickFn | None = None
    platforms: frozenset[str] | None = None
    source: Path | None = None
    order: int = 100  # left to right, lowest first
    plain: bool = False  # bare text like the clock, not a highlighted tab
    popup: PopupFn | None = None
    hover: bool = False  # popup opens on hover (and closes on leave), not on click
    actions: dict[str, ActionFn] = field(default_factory=dict[str, ActionFn])


@dataclass
class Context:
    os: str = sys.platform
    cache: dict[str, object] = field(default_factory=dict[str, object])


# Filled while a glue module is imported; read back by load_file().
_registry: dict[str, Item] = {}
_intervals: dict[int, float] = {}


def item(
    id: str,
    label: str = "",
    platforms: set[str] | None = None,
    order: int = 100,
    plain: bool = False,
) -> Callable[[RefreshFn], RefreshFn]:
    def deco(fn: RefreshFn) -> RefreshFn:
        it = _registry.setdefault(id, Item(id=id, label=label or id))
        it.refresh = fn
        it.order = order
        it.plain = plain
        it.interval = _intervals.get(id_of(fn), it.interval)
        it.platforms = frozenset(platforms) if platforms else None
        return fn

    return deco


def every(seconds: float) -> Callable[[RefreshFn], RefreshFn]:
    """Refresh interval; place it below @item."""

    def deco(fn: RefreshFn) -> RefreshFn:
        _intervals[id_of(fn)] = seconds
        return fn

    return deco


def popup(id: str, hover: bool = False) -> Callable[[PopupFn], PopupFn]:
    """The tab opens a popup below it; this builds what the popup shows."""

    def deco(fn: PopupFn) -> PopupFn:
        it = _registry.setdefault(id, Item(id=id, label=id))
        it.popup, it.hover = fn, hover
        return fn

    return deco


def action(id: str, name: str) -> Callable[[ActionFn], ActionFn]:
    """Handle ``bar.action(id, name, payload)`` sent by a popup's QML."""

    def deco(fn: ActionFn) -> ActionFn:
        _registry.setdefault(id, Item(id=id, label=id)).actions[name] = fn
        return fn

    return deco


def on_click(id: str) -> Callable[[ClickFn], ClickFn]:
    def deco(fn: ClickFn) -> ClickFn:
        _registry.setdefault(id, Item(id=id, label=id)).click = fn
        return fn

    return deco


def run(cmd: list[str], timeout: float = 10.0) -> str:
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{Path(cmd[0]).name} timed out") from None
    if result.returncode:
        # Command arguments may contain the entire note, so never log argv.
        raise RuntimeError(f"{Path(cmd[0]).name} exited with status {result.returncode}")
    return result.stdout


SCRIPTS = Path(__file__).parent.parent / "scripts"
_script_lock = threading.Lock()


def run_script(name: str, *args: str) -> str:
    """Run a script from talos_bar/scripts in-process and return its stdout.

    The scripts are carried over unchanged from ~/dev/nixos (calendar-py,
    tasks): they import their siblings as top-level modules and print to
    stdout, so this puts their directory on sys.path and captures print().
    ``main()`` is called with ``[name, *args]`` when it takes argv. The lock
    keeps one script at a time on the process-wide stdout redirect.
    """
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    out = io.StringIO()
    # Import under the lock too: forget_scripts() must not drop a module
    # (or its siblings) while another thread is part-way through importing it.
    with _script_lock:
        module = importlib.import_module(name)
        main = cast("Callable[..., object]", getattr(module, "main"))  # noqa: B009
        takes_argv = bool(inspect.signature(main).parameters)
        with contextlib.redirect_stdout(out):
            try:
                status = main([name, *args]) if takes_argv else main()
            except SystemExit as exc:
                status = exc.code
            if status not in (None, 0):
                raise RuntimeError(f"{name} failed with status {status}")
    return out.getvalue()


def forget_scripts() -> None:
    """Drop imported scripts so the next run_script() picks up edits."""
    with _script_lock:
        for name, module in list(sys.modules.items()):
            path: object = getattr(module, "__file__", None)
            if isinstance(path, str) and Path(path).parent == SCRIPTS:
                del sys.modules[name]


_poke: Callable[[str], None] | None = None


def set_poke(fn: Callable[[str], None] | None) -> None:
    """Installed by the app: refresh an item now. Safe to call from any thread."""
    global _poke
    _poke = fn


def poke(id: str) -> None:
    """Refresh item ``id`` now instead of at its next tick (no-op without the app)."""
    if _poke is not None:
        _poke(id)


def id_of(fn: object) -> int:
    return id(fn)


def load_file(path: Path) -> list[Item]:
    """Import one glue file and return the items it registered (empty on error)."""
    _registry.clear()
    _intervals.clear()
    spec = importlib.util.spec_from_file_location(f"talos_glue_{path.stem}", path)
    if spec is None or spec.loader is None:
        return []
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(spec.name, None)
        traceback.print_exc()
        return []
    items = [i for i in _registry.values() if i.platforms is None or os_key() in i.platforms]
    for i in items:
        i.source = path
    return items


def glue_dirs() -> list[Path]:
    return [Path(__file__).parent / "builtin", Path.home() / ".config" / "talos-bar" / "glue"]


def os_key() -> str:
    return {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
