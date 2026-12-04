import importlib.util
import json
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import cast

import pytest

from talos_bar import glue


def test_builtin_glue_loads_and_refreshes() -> None:
    builtin = glue.glue_dirs()[0]
    ids: dict[str, glue.Item] = {}
    for f in sorted(builtin.glob("*.py")):
        for it in glue.load_file(f):
            ids[it.id] = it
    assert "clock" in ids
    assert ids["clock"].plain
    assert ids["clock"].interval == 1
    ctx = glue.Context()
    assert ids["clock"].refresh is not None
    assert "text" in ids["clock"].refresh(ctx)  # type: ignore[operator]


def test_broken_glue_is_isolated(tmp_path: Path) -> None:
    bad = tmp_path / "bad.py"
    bad.write_text("raise RuntimeError('boom')\n")
    assert glue.load_file(bad) == []


def test_example_glue_loads() -> None:
    example = Path(__file__).parent.parent / "docs" / "examples" / "hello.py"
    assert [i.id for i in glue.load_file(example)] == ["hello"]


def test_run_script_captures_stdout() -> None:
    out = glue.run_script("calendar_agenda")
    assert "next_label" in json.loads(out)


def test_command_timeout_reports_failure_without_note_contents() -> None:
    draft = "private draft passed as an argument"
    with pytest.raises(RuntimeError, match="timed out") as error:
        glue.run([sys.executable, "-c", "import time; time.sleep(5)", draft], timeout=0.05)
    assert draft not in str(error.value)


def test_agenda_bar_leads_with_the_free_time(monkeypatch: pytest.MonkeyPatch) -> None:
    # #58: a break says how long nothing is scheduled before the next meeting.
    monkeypatch.setenv("TALOS_BAR_AGENDA_CMD", "")
    spec = importlib.util.spec_from_file_location("agenda_text", glue.glue_dirs()[0] / "agenda.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    bar_text = cast("Callable[[Mapping[str, object]], str]", module.bar_text)
    hm = cast("Callable[[float], str]", module._hm)
    nxt = {"start": 1_792_000_000.0, "title": "Client"}
    when = hm(1_792_000_000.0)
    free = "Nothing scheduled for 1 hour"
    assert bar_text({"free_label": free, "next": nxt, "countdown": "in 1h 00m"}) == (
        f"{free}  │  Next {when} · in 1h 00m"
    )
    rest = "Nothing scheduled for the rest of the day"
    assert bar_text({"free_label": rest, "next": None}) == rest
    live = {"live": True, "free_label": "", "next": nxt, "next_hour_label": ""}
    assert bar_text(live) == "In progress"
    assert bar_text({"next": nxt, "countdown": "in 5 min"}) == f"Next {when} · in 5 min"
    assert bar_text({}) == "—"
