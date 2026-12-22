# BurnLog

A dialog with your local AI token and cost history: how much each project used, split by agent and model.

![BurnLog](preview.png)

## What you see

A centered dialog, 860 px wide and 70% of the window high, on `popover` with 18 px padding. On top, a row of five tabs in 12 px text (Current project, Open projects, All projects, Models, History), the picked one on `selected`; at the right end, in `dim`, "Collecting…", then "Up to date" or "Not updated", after the machine's name when the space is on another one. Under it, a second row in the same style picks the period (All time, This month, Today). Below, a monospace table in 20 px rows: headings in `accent`, values in `foreground`. History, also shown under Current project, has a row per month, day or hour, with a 12 px high bar in `accent` for its tokens, up to 320 px wide. Errors are one line in `blocked` above the table.

## How it behaves

- Opening shows the stored numbers at once, collects new usage in the background, then shows them again.
- "Current project" is the project of the terminal that was focused when the dialog opened.
- All tabs report on the machine of the space that was focused when the dialog opened.
- Left and Right, or a click, switch tabs; P, or a click, switches the period. The first line of the report gives the exact dates, in the machine's time zone. Esc closes; the key that opened it closes it too.
- Agent statuses don't change it. Nothing moves.

## Built from

- `mods/burnlog/main.js`, a `View` with `mod.json` overlay `dialog`; no props.
- `herdr`: `focused`, `spaces`, `exec`, `appHome`, `theme`, `settings`, `checking`, `closeOverlay`.
- It runs `python3 mods/burnlog/burnlog.py` with `collect`, `current`, `projects`, `models` or `history`. That script reads `~/.claude/projects`, `~/.codex/sessions`, `~/.pi/agent/sessions` and `~/.gemini/antigravity-cli`, runs `git` and `hc ls --json`, and writes `~/.local/state/burnlog/burnlog.sqlite3`. No network.

## Watch out

- The Tab key never reaches a mod's `on_key_down`, and it takes the keyboard out of the dialog; the arrows and Esc then do nothing until you click the dialog.
- Read `focused()` in `init`, not later.
- A first collection over months of transcripts can take longer than `exec`'s 30 seconds, so it has a 10 minute timeout.
- `hc ls` starts a core when none runs, so the script calls it only from the dialog or inside a Herdr terminal.
- For a space on another machine the script runs there, from `~/.config/herdr-app/mods/burnlog/burnlog.py`; install the mod there too. Collecting from agents that run on Windows itself is untested.
- Don't bind Ctrl+Alt+letter: on Windows that is AltGr, and it types a character on many keyboards.

## Done when

- `herdr-app check mods/burnlog` passes.
- Ctrl+Shift+M opens the dialog, and it ends on "Up to date".
- Right goes through all five tabs, and "Open projects" lists only projects with a terminal in Herdr.
- Collecting twice changes nothing the second time.
