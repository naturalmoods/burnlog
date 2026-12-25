# BurnLog

What each project cost, how many hours your agents worked on it, which skills they used, and why it cost that much: long chats, subagents, expired caches. One dialog over the whole history of Claude Code, Codex, Pi, Antigravity and OpenCode, kept after the transcripts are gone, with a monthly table for your invoice. It reads local files only: no login, no network.

![BurnLog](preview.png)

## What you see

A centered dialog, 860 px wide and 76% of the window high, on `popover` with 16 px padding and 12.5 px text. From top to bottom:

1. Two groups of buttons on `background`, the picked one on `selected`: This project, Open projects, All projects at the left; Today, This month, Last month, All time at the right.
2. The summary. At the left the project's name, or how many projects there are; the cost in 34 px; a note in `muted` that these are API prices; hours, tokens with the share that was cached, and the skill used most often. At the right the cost over time as columns in `accent`, at most 24 px wide and 96 px high, on a `border` line, with some months, days or hours labelled under it and the amount above the highest one. Pointing at a column shows its name, cost and tokens. In a session the columns are equal numbers of calls, in `blocked` where the cache had expired.
3. Tabs with an `accent` underline: Projects (Sessions in a project, Timeline in a session), Models, Skills, Why.
4. The picked table in 28 px rows, sorted by cost, headings in `muted`, numbers in the terminal font and aligned right, with a "+" hanging outside. Projects, models, skills and causes have an 8 px bar in `accent`. Rows that open have a "›". Only the rows scroll. With more than ten skills, Skills starts with "Top 10 by uses", then "All skills by cost", and both scroll together.
5. In 11 px, the keys at the left; at the right "Collecting new usage…", then "Up to date" or "Not updated", after the machine's name when the space is on another one; and "Copy monthly table (C)".

Below 460 px of height, the summary shrinks to one line with the name and the cost. Errors are a line in `blocked` under the buttons.

## How it behaves

- Opening shows the stored numbers at once, collects new usage in the background, then shows them again.
- One call brings all four tables, so switching between them is instant. A new period or project dims the old numbers until its own arrive; what was already shown comes back at once.
- In a list of projects, a click opens a project; so do Up, Down and Enter, with the picked row on `selected` and scrolled into view. "‹ Back" or Backspace returns to the list.
- In a project, a click or Enter opens a session: its stretches of work, the pauses between them, the chat's size and the cost of expired caches. "Copy resume command" or R copies the command that continues it. Back returns to the project.
- "Copy monthly table" or C copies the period's usage by month and project, tab-separated, with the decimal sign of the computer the app runs on.
- "This project" is the project of the terminal that was focused when the dialog opened. Without one it is off, and the dialog starts on All projects.
- Everything reports on the machine of the space that was focused when the dialog opened.
- Left and Right switch the tabs, P the period, 1, 2 and 3 the projects; clicking works too. Dates are in the machine's time zone. A period without usage says so and offers all time. Esc closes; the key that opened it closes it too.
- Agent statuses don't change it. Nothing moves.

## Built from

- `mods/burnlog/main.js`, a `View` with `mod.json` overlay `dialog`; no props.
- `herdr`: `focused`, `spaces`, `exec`, `appHome`, `theme`, `settings`, `checking`, `closeOverlay`.
- It runs `python3 mods/burnlog/burnlog.py` with `collect`, `report` (JSON) or `export`. To copy, it also runs `reg query` (Windows) or `locale` for the decimal sign. That script reads `~/.claude/projects`, `~/.codex/sessions`, `~/.pi/agent/sessions`, `~/.gemini/antigravity-cli` and `~/.local/share/opencode/opencode.db`, runs `git` and `hc ls --json`, and writes `~/.local/state/burnlog/burnlog.sqlite3`. No network.

## Watch out

- The Tab key never reaches a mod's `on_key_down`, and it takes the keyboard out of the dialog; the arrows and Esc then do nothing until you click the dialog.
- Read `focused()` in `init`, not later.
- A mod may write files only under `~/.config/herdr-app`, so the table goes to the clipboard. Esc always closes the whole dialog, so it can't mean "back".
- A first collection over months of transcripts can take longer than `exec`'s 30 seconds, so it has a 10 minute timeout.
- `hc ls` starts a core when none runs, so the script calls it only from the dialog or inside a Herdr terminal.
- For a space on another machine the script runs there, from `~/.config/herdr-app/mods/burnlog/burnlog.py`; install the mod there too. Collecting from agents that run on Windows itself is untested.
- Don't bind Ctrl+Alt+letter: on Windows that is AltGr, and it types a character on many keyboards.

## Done when

- `herdr-app check mods/burnlog` passes.
- Ctrl+Shift+M opens the dialog, and it ends on "Up to date".
- Right goes through the four tabs, and "Open projects" lists only projects with a terminal in Herdr.
- Collecting twice changes nothing the second time.
