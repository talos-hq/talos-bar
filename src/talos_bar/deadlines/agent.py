"""Hand an obligation to an AI agent: open it in a terminal, already briefed.

The obligation carries the folder to work in (``X-TALOS-AGENT-DIR``) and the
prompt (``X-TALOS-AGENT-PROMPT``). Nothing starts by itself: the user presses
Start with AI. The prompt is one argument of the command, never shell text, and
the command comes from this machine's environment, never from the obligation.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from talos_bar import _env
from talos_bar.deadlines.model import Obligation, RuleError

DEFAULT_COMMAND = "claude"


@dataclass(frozen=True, slots=True)
class Launch:
    argv: tuple[str, ...]
    cwd: Path
    path: str


Spawn = Callable[[Launch], None]


def search_path() -> str:
    """PATH plus ~/.local/bin: a desktop service often starts without the latter."""
    local = str(Path.home() / ".local" / "bin")
    parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    return os.pathsep.join(parts if local in parts else [*parts, local])


def workdir(raw: str) -> Path:
    """The agent's folder: it must exist and be inside the home directory."""
    home = Path.home().resolve()
    path = Path(raw).expanduser().resolve()
    if not path.is_relative_to(home):
        raise RuleError(f"the agent folder must be inside {home}: {path}")
    if not path.is_dir():
        raise RuleError(f"the agent folder is missing, clone it first: {path}")
    return path


def _terminal(cwd: Path, path: str) -> list[str]:
    for name, args in (("kitty", ["--directory", str(cwd)]), ("konsole", ["--workdir", str(cwd), "-e"])):
        exe = shutil.which(name, path=path)
        if exe:
            return [exe, *args]
    raise RuleError("no terminal found: install kitty or konsole")


def _service(argv: Sequence[str], path: str) -> list[str]:
    """Run under the user's systemd, so restarting the bar does not end the session."""
    exe = shutil.which("systemd-run", path=path)
    if not exe:
        return list(argv)
    env = [f"--setenv=PATH={path}"]
    for key in (_env.EnvKey.WAYLAND_DISPLAY, _env.EnvKey.DISPLAY):
        value = _env.get(key)
        if value:
            env.append(f"--setenv={key.value}={value}")
    return [exe, "--user", "--quiet", "--collect", *env, "--", *argv]


def plan(ob: Obligation) -> Launch:
    if not ob.has_agent:
        raise RuleError(f"{ob.title!r} has no agent prompt")
    cwd = workdir(ob.agent_dir)
    path = search_path()
    command = shlex.split(_env.get_non_empty(_env.EnvKey.TALOS_BAR_AGENT_CMD, DEFAULT_COMMAND))
    exe = shutil.which(command[0], path=path) if command else None
    if exe is None:
        raise RuleError("agent command not found: set TALOS_BAR_AGENT_CMD")
    argv = [*_terminal(cwd, path), exe, *command[1:], ob.agent_prompt]
    return Launch(tuple(_service(argv, path)), cwd, path)


def spawn(launch: Launch) -> None:
    subprocess.Popen(
        launch.argv,
        cwd=launch.cwd,
        env={**os.environ, "PATH": launch.path},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
