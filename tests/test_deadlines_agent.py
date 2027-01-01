"""Start with AI: what is launched, and what is refused."""

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import cast
from zoneinfo import ZoneInfo

import pytest

from talos_bar.deadlines import agent, cli
from talos_bar.deadlines.model import RuleError, listing
from talos_bar.deadlines.store import Store

PT = ZoneInfo("America/Los_Angeles")
NOW = datetime(2027, 1, 4, 19, 0, tzinfo=PT)
PROMPT = 'Read NOTES.md; then "$(touch pwned)"\nand ask me'


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    bin_dir = tmp_path / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    for name in ("kitty", "helper"):
        exe = bin_dir / name
        exe.write_text("#!/bin/sh\n")
        exe.chmod(0o755)
    (tmp_path / "work").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("TALOS_BAR_AGENT_CMD", "helper --fast")
    return tmp_path


def make(home: Path, directory: str) -> tuple[Store, str]:
    store = Store(home / "obligations", tz=PT)
    ob = store.add("Review", due=NOW + timedelta(hours=4), now=NOW)
    store.set_agent(ob.uid, directory, PROMPT, NOW)
    return store, ob.uid


def test_start_opens_a_terminal_with_the_prompt_as_one_argument(home: Path) -> None:
    store, uid = make(home, "~/work")
    seen: list[agent.Launch] = []
    store.start_agent(uid, NOW, seen.append)
    work = (home / "work").resolve()
    tools = home / ".local" / "bin"
    assert seen[0].argv == (
        str(tools / "kitty"), "--directory", str(work), str(tools / "helper"), "--fast", PROMPT,
    )  # fmt: skip
    ob = store.get(uid)
    assert ob.is_open
    assert ob.log[-1].endswith("agent started")


def test_the_session_outlives_the_bar_under_systemd(home: Path) -> None:
    runner = home / ".local" / "bin" / "systemd-run"
    runner.write_text("#!/bin/sh\n")
    runner.chmod(0o755)
    store, uid = make(home, "~/work")
    argv = agent.plan(store.get(uid)).argv
    assert argv[0] == str(runner)
    assert argv[argv.index("--") + 1].endswith("kitty")
    assert argv[-1] == PROMPT


@pytest.mark.parametrize(("directory", "message"), [("~/gone", "clone it first"), ("/", "inside")])
def test_a_bad_folder_is_refused_and_not_logged(home: Path, directory: str, message: str) -> None:
    store, uid = make(home, directory)
    seen: list[agent.Launch] = []
    with pytest.raises(RuleError, match=message):
        store.start_agent(uid, NOW, seen.append)
    assert seen == []
    assert store.get(uid).log == []


def test_only_obligations_with_a_prompt_offer_it(home: Path) -> None:
    store, uid = make(home, "~/work")
    plain = store.add("Plain", due=NOW + timedelta(hours=5), now=NOW)
    offered = {i["uid"]: i["agent"] for i in listing(store.load(), NOW, PT)["items"]}
    assert offered == {uid: True, plain.uid: False}
    with pytest.raises(RuleError, match="no agent prompt"):
        store.start_agent(plain.uid, NOW)


def test_cli_sets_the_agent(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store, _ = make(home, "~/work")
    monkeypatch.setenv("DEADLINES_REPO", str(store.root))
    uid = store.add("Second", due=NOW + timedelta(hours=6), now=NOW).uid
    assert cli.main(["agent", uid, "--dir", "~/work", "--prompt", "go"]) == 0
    assert cli.main(["list"]) == 0
    data = cast("dict[str, list[dict[str, object]]]", json.loads(capsys.readouterr().out))
    assert [i["agent"] for i in data["items"] if i["uid"] == uid] == [True]
