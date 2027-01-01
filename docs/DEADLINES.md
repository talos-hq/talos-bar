# Due: sticky obligations

Tax and compliance deadlines were put into Google Calendar as events, and an
event is a time slot: once it passes it scrolls into history and nothing
reminds anyone again. The Due chip holds them as **obligations** instead. An
obligation stays until it is done, moved to a new date with a reason, or
cancelled with a reason, and it gets louder as its time approaches and passes
(talos-bar#64).

## Store

An obligation is an iCalendar `VTODO` (RFC 5545): `DUE`, optional `DTSTART`
(when work should begin), `STATUS` (`NEEDS-ACTION`, `COMPLETED`, `CANCELLED`)
and `VALARM`s for other clients. One file per obligation, in a git repository:

    $DEADLINES_REPO/todos/<uid>.ics        # default ~/dev/obligations

This is the vdir layout vdirsyncer and todoman use, and KOrganizer reads it
through Akonadi's iCal-directory resource. There is no database: git is the
audit trail. Every change is written to a temporary file and renamed into
place under a lock (`.git/talos-deadlines.lock`), then committed on its own.
Unknown properties and sub-components are kept byte for byte.

Talos state lives in the VTODO: `X-TALOS-SNOOZES`, `X-TALOS-SNOOZED-UNTIL`,
`X-TALOS-RESCHEDULES`, one `X-TALOS-LOG` line per action (with its reason),
`X-TALOS-SOURCE` for imported rows. `DESCRIPTION` holds the done criteria.
`RELATED-TO` names the previous milestone in a chain.

`X-TALOS-AGENT-DIR` and `X-TALOS-AGENT-PROMPT` hand the work to an AI agent
(see "Start with AI").

The chip is enabled only when `$DEADLINES_REPO` is a git repository.

## Rules

- **Done**: optional note or proof link.
- **Snooze**: 1 h, tonight 6:15 PM, or tomorrow 6:15 PM; at most 3 per
  obligation, after which only Reschedule or Cancel remain. A snooze quiets
  reminders; it does not hide that the item is late.
- **Reschedule**: a new date **and** a reason. The `DTSTART` window moves with
  `DUE`, and the snooze count resets. If the new date leaves less than 2 days
  before a successor (`RELATED-TO` this one), the result warns.
- **Cancel**: a reason.

There is no dismiss.

## Stages

Measured to the obligation's start (`DTSTART`, else `DUE`):

| Stage | When | Chip | Reminders (`talos-deadlines notify`) |
|---|---|---|---|
| later | > 7 d | count | — |
| week | ≤ 7 d | count + yellow dot | T-7d, T-1d |
| soon | ≤ 72 h | amber | each morning after 9:00 |
| urgent | ≤ 2 h | amber, pulsing | T-60m, T-15m |
| due | start reached (or last 15 min before `DUE`) | red, pulsing; popup opens once | critical |
| overdue | past `DUE` | solid red, "N late"; popup reopens every 30 min | critical, every 30 min |

The popup also opens at login and after a resume. A live meeting (the agenda
item's cache) holds the bar's nag until it ends; the timer's desktop
notifications do not check meetings.

## Popup

Overdue first, then by start. Each row shows the title, start, countdown,
done criteria (click to expand), snooze count and a "moved ×N" badge (amber
at 2, red at 3). The header shows the on-time streak and this week's score:
+10 per obligation done on time, +3 late, −2 per reschedule.

## Start with AI

An obligation with an agent folder and prompt shows a **Start with AI** button.
It opens a terminal (kitty, else konsole) in that folder and runs
`$TALOS_BAR_AGENT_CMD` (default `claude`) with the prompt as its last argument.
The obligation stays open until it is marked done; the start is logged.

Nothing starts without a click. The prompt is passed as one argument, never as
shell text. The command comes only from the environment, and the folder must
exist inside the home directory. Keep private details out of the prompt: point
it at files in the folder instead.

## CLI

    talos-deadlines list                       # JSON: items, counts, worst, stats, recent, synced
    talos-deadlines add --title T --due WHEN [--start WHEN] [--criteria TEXT] [--related-to UID]
    talos-deadlines done UID [--note TEXT]
    talos-deadlines snooze UID {1h,tonight,tomorrow}
    talos-deadlines reschedule UID --to WHEN --reason TEXT
    talos-deadlines cancel UID --reason TEXT
    talos-deadlines agent UID --dir FOLDER --prompt TEXT
    talos-deadlines start UID                  # what Start with AI does
    talos-deadlines import-md FILE [--tz America/Los_Angeles]
    talos-deadlines notify                     # run every 5 min from a timer
    talos-deadlines sync                       # git pull --rebase, then push

`WHEN` is local time: `YYYY-MM-DD`, `YYYY-MM-DDTHH:MM` or `"YYYY-MM-DD HH:MM"`.
Exit status 2 means a rule refused the action; the reason is on stderr.

`notify` remembers what it sent in `$XDG_STATE_HOME/talos-deadlines/notified.json`
(default `~/.local/state/talos-deadlines/`). On a first run it sends only the
tightest threshold already crossed. A reschedule re-arms the ladder. It sends
through `notify-send`, else the freedesktop Notifications D-Bus call, so it
works while the bar is not running.

## Importing a timeline

`import-md` reads every Markdown table whose header has a Date column, finding
the Time Window, Phase/Track and Milestone columns by name (the shape of
`talos-hq/tax-compliance/06_TALOS_TAX_TIMELINE.md`). Each row becomes one
obligation: the window gives `DTSTART` and `DUE`, the milestone's first clause
the title, the whole cell the done criteria, and consecutive rows are chained
with `RELATED-TO`.

The UID comes from the file name, the phase and the milestone text, **not the
date**, so moving a row's date in the Markdown updates its obligation instead
of adding a second one. Importing again is a no-op when nothing changed, and
never reopens a completed or cancelled obligation.
