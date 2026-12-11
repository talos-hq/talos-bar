"""Pure-Markdown board parser, surgical transforms, and git-backed gamification stats."""

from __future__ import annotations

import datetime as dt
import os
import subprocess
from pathlib import Path

from talos_bar.tasks_board import (
    add_entry,
    add_section,
    compute_game_stats,
    convert_bullet_to_task,
    delete_line,
    edit_line_text,
    parse_board,
    render_inline_markdown,
    toggle_line,
)

SAMPLE = (
    "# Top Items\n"
    "\n"
    "  * rumble feature is now done\n"
    "  - [ ] branded email server — **investigate**\n"
    "    * SPF / DKIM / DMARC\n"
    "  - [x] ship click-to-focus\n"
    "\n"
    "## colocation\n"
    "  - [ ] **Server colocation** [STATE.md](file:///tmp/STATE.md)\n"
    "    * **hermes** 2026-12-10: claimed (session `abc`)\n"
    "    [ ] bare checkbox child\n"
)


def test_parse_board_groups_sections_and_counts() -> None:
    board = parse_board(SAMPLE)
    sections = board["sections"]
    assert [s["title"] for s in sections] == ["Top Items", "colocation"]
    assert sections[1]["breadcrumb"] == "Top Items"
    assert sections[0]["openCount"] == 1
    assert sections[0]["doneCount"] == 1
    assert sections[0]["noteCount"] == 2
    assert sections[1]["openCount"] == 2
    assert sections[1]["items"][0]["claimedBy"] == ["hermes"]
    assert len(sections[1]["items"][0]["notes"]) == 1
    # Subtasks give a small bonus XP (15 vs 10).
    assert sections[0]["items"][1]["xp"] == 15
    assert sections[0]["items"][3]["xp"] == 10


def test_inline_markdown_renders_safely() -> None:
    html = render_inline_markdown("Check **bold**, `code`, [doc](file:///a/b) and <script>x</script>")
    assert "<b>bold</b>" in html
    assert "code" in html
    assert 'href="file:///a/b"' in html
    assert "&lt;script&gt;" in html
    assert "<script>" not in html


def test_toggle_line_preserves_indent_and_bulletless_style() -> None:
    # Standard checkbox line (index 3: "  - [ ] branded email server...")
    updated, now_done, xp = toggle_line(SAMPLE, 3)
    assert now_done is True
    assert xp == 15  # has child bullet
    assert "  - [x] branded email server — **investigate**\n" in updated

    # Toggle back off
    reverted, now_done2, xp2 = toggle_line(updated, 3)
    assert now_done2 is False
    assert xp2 == -15
    assert reverted == SAMPLE

    # Bulletless checkbox (index 10: "    [ ] bare checkbox child")
    updated_bare, bare_done, _ = toggle_line(SAMPLE, 10)
    assert bare_done is True
    assert "    [x] bare checkbox child\n" in updated_bare


def test_convert_edit_add_and_delete_keep_pure_markdown() -> None:
    # Convert plain bullet on line 2 to checkbox
    as_task = convert_bullet_to_task(SAMPLE, 2)
    assert "  * [ ] rumble feature is now done\n" in as_task
    # Convert back to plain bullet
    assert convert_bullet_to_task(as_task, 2) == SAMPLE

    # Edit text on line 3 without altering prefix
    edited = edit_line_text(SAMPLE, 3, "updated server plan")
    assert "  - [ ] updated server plan\n" in edited

    # Add new task into Top Items (heading line 0)
    added = add_entry(SAMPLE, "write tests", kind="task", section_line=0)
    assert "  - [ ] write tests\n" in added
    assert "## colocation\n" in added
    assert added.index("write tests") < added.index("## colocation")

    # Add new note into colocation (heading line 7)
    added_note = add_entry(SAMPLE, "call Datacate", kind="note", section_line=7)
    assert "  * call Datacate\n" in added_note
    assert added_note.index("call Datacate") > added_note.index("## colocation")

    # Add new section
    with_section = add_section(SAMPLE, "Weekend")
    assert with_section.endswith("# Weekend\n\n")

    # Delete line 2
    deleted = delete_line(SAMPLE, 2)
    assert "rumble feature" not in deleted
    assert "branded email server" in deleted


def test_compute_game_stats_from_git_history_and_markdown(tmp_path: Path) -> None:
    repo = tmp_path / "tasks"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)

    f = repo / "TASKS.md"

    def commit(content: str, day: str) -> None:
        f.write_text(content)
        subprocess.run(["git", "-C", str(repo), "add", "TASKS.md"], check=True)
        env = {
            **os.environ,
            "GIT_AUTHOR_DATE": f"{day}T12:00:00Z",
            "GIT_COMMITTER_DATE": f"{day}T12:00:00Z",
        }
        subprocess.run(
            ["git", "-C", str(repo), "commit", "-qm", "Edit tasks"],
            check=True,
            env=env,
        )

    commit("# Top\n\n- [ ] one\n- [ ] two\n- [ ] three\n", "2026-12-09")
    commit("# Top\n\n- [x] one\n- [ ] two\n- [ ] three\n", "2026-12-10")
    commit("# Top\n\n- [x] one\n- [x] two\n- [ ] three\n", "2026-12-11")

    stats = compute_game_stats(f.read_text(), repo=repo, today=dt.date(2026, 12, 11))
    assert stats["doneToday"] == 1
    assert stats["streakDays"] == 3
    assert stats["streakActiveToday"] is True
    assert stats["openCount"] == 1
    assert stats["doneCount"] == 2
    assert stats["level"] >= 1
    assert 0.0 <= stats["levelProgress"] <= 1.0
    assert stats["totalXp"] > 0
