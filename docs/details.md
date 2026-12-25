# BurnLog details

## Compatibility

- Python 3.10 or newer (standard library only) and Git
- The Herdr app with herdr-core 0.1.18 or newer; older cores report the folder a terminal started in, so "Open projects" can be off
- The agents run on Linux or macOS. The app itself may run elsewhere, Windows included, with those machines added to it over SSH

Tested on Linux with Herdr 0.1.21 and herdr-core 0.1.23, and from the Windows app 0.1.21 with agents on a Linux machine. Verified source formats are Codex CLI 0.153.4–0.157.1, Claude Code 2.1.220–2.1.282, Pi session format 3, the Antigravity CLI transcripts of December 2026, and the OpenCode 2.6.7 database. OpenCode 1 keeps its sessions in another format, which BurnLog doesn't read; OpenCode 2 converts them.

## Agents on another machine

The dialog reports on the machine of the space it was opened from. For a space on another machine it runs the script there, so copy the mod to `~/.config/herdr-app/mods/burnlog` on that machine too. The app doesn't have to be installed there. Each machine keeps its own history.

## Daily collection

Opening the dialog collects new usage. The first collection reads every session file and can take a minute; later ones read only what changed. To collect without opening it, add the timer (systemd) on the machine where the agents run, from the folder you cloned into:

```sh
mkdir -p ~/.config/systemd/user
cp burnlog/contrib/burnlog.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now burnlog.timer
```

## Command line

The same reports work from a shell, in the cloned folder:

```sh
./burnlog collect
./burnlog current --daily
./burnlog projects --monthly
./burnlog models --all-projects
./burnlog history --monthly
./burnlog why --monthly
./burnlog export --last-month > burnlog.csv
./burnlog project my-repository
```

`--daily` and `--monthly` are the current day and month, and `--last-month` the one before, in the machine's time zone; the default is `--all-time`. Every report starts with the dates it covers. `history` shows a month by days, a day by hours, and all time by months.

`report` prints what the dialog shows, as JSON.

In a Herdr terminal, `projects` and `models` list only projects open in Herdr; `--all-projects` lists every Git project (plain folders show only while open).

## The dialog

The buttons at the top left pick whose usage you see: the project of the terminal you opened BurnLog from, the projects open in Herdr, or everything. "All projects" also lists plain folders, and usage without a project as "No project", so the rows add up to the total.

![The costliest sessions of a project](sessions.png)

The columns show the cost per month, day or hour, or the tokens when nothing has a price; point at one for its exact numbers. Projects and models are sorted by cost. In a project, Sessions lists the ten costliest; [open one](#a-session) to see its timeline.

| Key | |
| --- | --- |
| `Left`, `Right` | switch between projects or sessions, models, skills and why |
| `Up`, `Down`, `Enter` | pick and open a project or a session |
| `Backspace` | back to the list |
| `1`, `2`, `3` | this project, open projects, all projects |
| `P` | next period |
| `C` | copy the [monthly table](#monthly-table) |
| `R` | in a session, copy the command that continues it |
| `Esc` | close |

## A session

The columns split the session's calls, in order, into at most 40 equal parts, so an expensive part stands out however long the pauses were. A red one has a call that found its cache expired.

The Timeline lists the stretches of work between pauses of more than 5 minutes: how long the pause before was, how long the agents then worked, how large the chat was at the end, and how much of the cost was [the cache having expired](#why-it-costs-that-much). A single step longer than 5 minutes, such as a long test run, looks like a pause too. Models, Skills and Why are those of the session.

All of it, like the rest, covers the chosen period; pick All time for the whole session.

![A session: its cost, with the calls that found an expired cache in red, and the stretches of work between pauses](session.png)

The title is the one the agent gave the session, or you did. BurnLog reads it from the agent's own files each time and doesn't store it, so a session whose transcript is gone is an "Untitled session" and has no command to continue it. In the list such a session shows its branch, if it had one.

## Reading the numbers

- A `?` means the source didn't record that value.
- TOTAL is the total the source recorded; for Claude Code, Antigravity and OpenCode, which record none, it is input, output and cache added up.
- The columns don't always add up to TOTAL, because sources count cached input differently.
- A forked Pi or OpenCode session or a resumed Claude Code session starts with a copy of the earlier messages. Those calls count once, for the session that made them.

## Costs

Costs are API prices. A subscription is billed differently.

| Agent | Cost |
| --- | --- |
| Pi | recorded by Pi for each call |
| Claude Code | `≈`, estimated from Anthropic's list prices of 2026-12-22 |
| Codex, Antigravity | `≈`, estimated from the list prices on [models.dev](https://models.dev) of 2026-12-25 |
| OpenCode | recorded by OpenCode; `≈` from the same list prices where it recorded none |

Models that aren't in these lists show `?`. OpenCode also records $0 for a model without a price, for a free one and for some subscriptions; BurnLog shows the list price then, or `?`.

A `+` after a cost means that some of the usage has no price, so the real figure is higher.

The Claude estimate covers cache reads and writes, web searches, long Haiku 5.5 prompts and fast mode. Usage collected by an older BurnLog whose transcript is gone is priced as if every cache write were a 5-minute one, so it can be a little low. Claude Code also makes a few calls that it doesn't write to the transcript; its own session cost includes them, BurnLog's doesn't. The prices are in `CLAUDE_PRICES` and `OTHER_PRICES` in `burnlog.py`. OpenAI's higher prices for prompts over 272k tokens are included.

## Hours

- **HOURS**, **Hours**: how long agents worked on the project. When several work at once, the time counts once.
- **AGENT HOURS**, **All agents**: the time of every agent and subagent added up. More than HOURS means they worked in parallel.

This is the agents' time, not yours, and an estimate: the time between two calls counts if it is at most 5 minutes. A longer break doesn't count, and neither does a single step that takes longer, such as a long test run. For Claude Code the result is close to the turn times it records itself.

Subagents of one session count separately only if its transcript still existed when this was first collected.

## Why it costs that much

The Why view, also part of every project's page, splits the known costs in two ways.

**Spent on** adds up to the whole cost. An agent sends the whole chat with every request; most of it is read from the provider's cache at a low price, and whatever is new is stored there at a higher one.

**Of that** picks out three causes, for every agent. They overlap, so they don't add up:

- Rereading chats beyond 100k tokens: what reading the part of a chat over its first 100k tokens from the cache cost. Shorter chats would have saved up to this much.
- Subagents: their whole cost.
- Cache expired in a pause: the chat was continued after its cache had expired, so most of it had to be sent or stored again. The amount is what that cost over reading it from the cache. A pause is longer than 5 minutes, or than an hour where the agent recorded a one-hour cache.

| Agent | A subagent is |
| --- | --- |
| Claude Code, Codex, Antigravity, OpenCode | what the agent itself records as one |
| Pi | a session that an extension started from another one, without copying its messages as a fork does |

A cause needs prices by kind of token, so usage of which only the total is known is left out of the first and the third.

Subagents and pauses are known only for sessions whose transcript still existed when a BurnLog with this view first collected them. When some of the cost is from older sessions, the view says how much is known, and the shares of these two are of that part.

## Skills

The Skills view, also part of a project's page on the command line, lists how often each skill was loaded and what the work with it cost: the usage from loading it to your next message. It is not what the skill's own text costs.

| Agent | A skill counts as used when |
| --- | --- |
| Claude Code | Claude loads it or you type it as a command. Claude Code itself records which usage belongs to it, subagents included |
| Pi | Pi reads its `SKILL.md`, or you type `/skill:name` |
| Codex | Codex prints its `SKILL.md` in a shell |
| Antigravity | it reads the `SKILL.md` |
| OpenCode | it loads the skill, or you name it in a message |

The top skill in the dialog's summary is the one used most often. With more than ten skills, the view starts with the ten used most, and their share is that of all uses. The full list is sorted by cost, and its share is that of the whole cost.

- When several skills are loaded together, the usage is put down to the last one. The others show `?` as their cost if they were never used alone.
- Several reads of one skill before your next message count once. Reading a `SKILL.md` in order to edit it counts as a use too.
- Older Claude Code versions don't mark a skill typed as a command, so its uses can be too low or `?`. Skills you name yourself in Codex may be missing for the same reason.
- A plugin's skill is listed without the plugin's name, because only Claude Code records that. Skills of the same name from different plugins share a row.
- Skills are known only for sessions whose transcript still existed when a BurnLog with this view first collected them.

## Monthly table

`export` writes one row per month and project: tokens, cost in dollars, the tokens that have no price, and hours. Usage without a project is in the row `(no project)`, so the rows add up to everything.

It writes CSV with commas and decimal points. `--decimal-comma` writes `12,34` and semicolons, which Excel expects in many languages; `--tabs` separates with tabs. In the dialog, "Copy monthly table" or `C` puts the tab-separated table of the chosen period on the clipboard, with the decimal sign your computer uses.

## Storage and privacy

History is stored in `$XDG_STATE_HOME/burnlog/burnlog.sqlite3` (normally `~/.local/state/burnlog/burnlog.sqlite3`) and kept until you delete it. Collecting again updates records instead of duplicating them. Usage whose folder is missing or unknown isn't assigned to a project.

BurnLog reads the local session files of Codex, Claude Code, Pi and Antigravity, the database of OpenCode, and Antigravity's list of conversations for their folders. It stores:

- session and record IDs, timestamps, agent, model and skill names, branch names, source versions
- token counts, and recorded or estimated costs
- what identifies the repository, local checkout paths, and the paths of the session files it has read

It does **not** store prompts, responses, session titles, tool output, credentials or raw transcript lines. It doesn't change the session files, contact GitHub, send telemetry, or use the network while collecting.

## Coming from herdr-burnlog

BurnLog is the successor of [herdr-burnlog](https://github.com/naturalmoods/herdr-burnlog), the plugin for the older `herdr` terminal program. Copy the old history once, before the first start. The format is the same:

```sh
mkdir -p ~/.local/state/burnlog
sqlite3 ~/.local/state/herdr/plugins/herdr-burnlog/burnlog.sqlite3 ".backup $HOME/.local/state/burnlog/burnlog.sqlite3"
```
