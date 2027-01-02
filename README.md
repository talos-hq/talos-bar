<div align="center">

<a href="https://talosbot.ai"><img src="https://raw.githubusercontent.com/talos-hq/.github/main/profile/assets/banner-talos-bar.jpg" alt="talos-bar — Built to Endure" width="100%"></a>

**A cross-platform desktop bar in PySide6 + QML that agents extend with plain Python.**

<a href="https://talosbot.ai"><img src="https://img.shields.io/badge/talosbot.ai-C89B63?style=for-the-badge&labelColor=0B0D10" alt="talosbot.ai"></a>
<img src="https://img.shields.io/badge/status-design%20phase-6B6F75?style=for-the-badge&labelColor=0B0D10" alt="Status: design phase">

</div>

```sh
git clone https://github.com/talos-hq/talos-bar && cd talos-bar
uv sync && uv run talos-bar     # NixOS: nix run .#talos-bar
```

# talos-bar

A cross-platform desktop bar (Linux, Windows, macOS) for the Talos HQ setup.
It replaces the KDE Plasma top panel defined in `~/dev/nixos`, so the same
bar follows us onto any machine.

- UI: PySide6 (Qt 6, LGPLv3) + QML, GPU-rendered by Qt Quick
- Logic: plain Python, so agents can iterate without a compile step
- Glue: drop a Python file in `glue/` to add bar items, timers and click
  handlers, with hot reload. This is the main way agents extend the bar.
- Platform docking: one small module per OS (layer-shell, AppBar, NSPanel)

Status: design phase. See:

- [docs/DESIGN.md](docs/DESIGN.md) — architecture and decisions
- [docs/MIGRATION.md](docs/MIGRATION.md) — moving the NixOS panel widgets here

## Editing tasks and notes

The Tasks popup edits `TASKS.md` as plain text. Hover previews do not take the
keyboard; click the Tasks tab or inside its editor to start typing. Further
editor clicks keep it open. Edits save locally after 1.5 seconds without typing
and when the popup closes; the separate tasks-sync timer pushes commits.

A failed save keeps the draft while the bar is running, including after closing
and reopening the popup. Use **Retry save** to try again, or **Discard draft and
reload** to replace the draft with the current file. If another process changes
the file, saving stops with a conflict instead of overwriting that change.
Review or copy your draft before discarding it. Drafts are not a substitute for
a successful save and do not survive restarting the bar.

## Agents and TASKS.md

Agents (Hermes, Claude, clud) use `talos-tasks` to read and update the same file.
It prints JSON and addresses each item by a content id that stays the same across
ticks, notes and edits to other parts of the file. An agent only flips one
checkbox or adds and removes its own note lines, for example:

```markdown
- [ ] ship the bar
  * **hermes** 2026-11-17: claimed (session `abc`)
```

Each write takes the tasks lock, which the editor's save also takes, and replaces
the file atomically. It is committed locally with `Agent:` and `Session:` trailers.
When an agent writes while the editor holds a draft, the next save merges the two
and stops only if both changed the same line. The tab shows a `⚙N` badge for open
items an agent has claimed.

The rules and every command are in
[docs/agents/tasks-md/SKILL.md](docs/agents/tasks-md/SKILL.md). Hermes loads it as
a skill:

```sh
ln -s "$PWD/docs/agents/tasks-md" ~/.hermes/skills/productivity/tasks-md
```

## Development

```sh
uv sync
uv run talos-bar            # run the bar
uv run ruff check . && uv run ruff format --check .
uv run pyrighter --baselinemode lock  # strict mode
uv run pytest
```

Glue lives in `src/talos_bar/glue/builtin/` and `~/.config/talos-bar/glue/`;
`docs/examples/hello.py` is a minimal example.
Edit a glue file while the bar runs and it reloads.

### NixOS

The PyPI PySide6 wheel does not run on NixOS. Use the flake, which builds
against nixpkgs' Qt and layer-shell-qt:

```sh
nix run .#talos-bar                         # packaged build
nix develop -c python -m talos_bar          # dev loop: edit src/, rerun
TALOS_BAR_ALIGN=center nix run .#talos-bar  # left | center | right (default)
TALOS_BAR_SCREEN=HDMI-A-1 nix run .#talos-bar  # pin to an output by name (default: primary)
```

On Wayland the bar is a layer-shell surface on the primary screen: it stays
above windows and reserves its height. It defaults to the top right; see
[Sharing the edge](docs/DESIGN.md#sharing-the-edge) for how it avoids other panels. The wrapper clears the session's
`QT_PLUGIN_PATH`/`QML2_IMPORT_PATH`, because Plasma exports paths for its own
Qt version and loading them aborts QtQuick.

### Other desktops

`desktops/run OUT_DIR [DESKTOP...]` starts the bar in real desktop sessions in
Docker (Plasma, Sway, labwc, Hyprland, XFCE, MATE, GNOME, and the Windows build under
Wine) next to another top panel, and writes screenshots and logs to `OUT_DIR`.

## CI

CI is local: see [ci/README.md](ci/README.md). `flock ~/.local/state/ci-gate.lock ./ci.py run` runs the
Linux checks in Docker, one lane per crate plus Python, and the pre-push hook posts the `local-gate`
status once they pass. `bosn run --task ci` runs every lane without the gate.
Windows and macOS have no automated coverage while `platforms.yml` is disabled.
