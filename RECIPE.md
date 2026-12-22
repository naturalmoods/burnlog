# BurnLog

A dialog with your local AI token and cost history: how much each project used, split by agent and model.

![BurnLog](preview.png)

## What you see

A centered dialog, 860 px wide and 70% of the window high, on `popover` with 18 px padding. On top, a row of four tabs in 12 px text (Current project, Open projects, All projects, Models), the picked one on `selected`; at the right end, in `dim`, "Collecting…", then "Up to date" or "Not updated". Below, a monospace table in 20 px rows: headings in `accent`, values in `foreground`. Errors are one line in `blocked` above the table.

## How it behaves

- Opening shows the stored numbers at once, collects new usage in the background, then shows them again.
- "Current project" is the project of the terminal that was focused when the dialog opened.
- Left and Right, or a click, switch tabs. Esc closes; the key that opened it closes it too.
- Agent statuses don't change it. Nothing moves.

## Built from

- `mods/burnlog/main.js`, a `View` with `mod.json` overlay `dialog`; no props.
- `herdr`: `focused`, `spaces`, `exec`, `appHome`, `theme`, `settings`, `checking`, `closeOverlay`.
- It runs `python3 mods/burnlog/burnlog.py` with `collect`, `current`, `projects` or `models`. That script reads `~/.claude/projects`, `~/.codex/sessions` and `~/.pi/agent/sessions`, runs `git` and `hc ls --json`, and writes `~/.local/state/burnlog/burnlog.sqlite3`. No network.

## Watch out

- The Tab key never reaches a mod's `on_key_down`, and it takes the keyboard out of the dialog; the arrows and Esc then do nothing until you click the dialog.
- Read `focused()` in `init`, not later.
- A first collection over months of transcripts can take longer than `exec`'s 30 seconds, so it has a 10 minute timeout.
- `hc ls` starts a core when none runs, so the script calls it only from the dialog or inside a Herdr terminal.
- Spaces on other machines show a message instead of a report. Windows is untested.

## Done when

- `herdr-app check mods/burnlog` passes.
- Ctrl+Alt+B opens the dialog, and it ends on "Up to date".
- Right goes through all four tabs, and "Open projects" lists only projects with a terminal in Herdr.
- Collecting twice changes nothing the second time.
