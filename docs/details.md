# BurnLog details

## Compatibility

- Python 3.10 or newer (standard library only) and Git
- The Herdr app with herdr-core 0.1.18 or newer; older cores report the folder a terminal started in, so "Open projects" can be off
- The agents run on Linux or macOS. The app itself may run elsewhere, Windows included, with those machines added to it over SSH

Tested on Linux with Herdr 0.1.21 and herdr-core 0.1.23, and from the Windows app 0.1.21 with agents on a Linux machine. Verified source formats are Codex CLI 0.153.4–0.157.1, Claude Code 2.1.220–2.1.282, Pi session format 3, and the Antigravity CLI transcripts of December 2026.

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
./burnlog project my-repository
```

`--daily` and `--monthly` are the current day and month in the machine's time zone; the default is `--all-time`. Every report starts with the dates it covers. `history` shows a month by days, a day by hours, and all time by months.

In a Herdr terminal, `projects` and `models` list only projects open in Herdr; `--all-projects` lists every Git project (plain folders show only while open).

## Reading the numbers

- A `?` means the source didn't record that value.
- TOTAL is the total the source recorded; for Claude Code and Antigravity, which record none, it is input, output and cache added up.
- The columns don't always add up to TOTAL, because sources count cached input differently.
- A forked Pi session or a resumed Claude Code session starts with a copy of the earlier messages. Those calls count once, for the session that made them.

## Costs

Costs are API prices. A subscription is billed differently.

| Agent | Cost |
| --- | --- |
| Pi | recorded by Pi for each call |
| Claude Code | `≈`, estimated from Anthropic's list prices of 2026-12-22 |
| Codex, Antigravity | `?`, no price in their files |

A `+` after a cost means that some of the usage has no price, so the real figure is higher.

The Claude estimate covers cache reads and writes, web searches, long Haiku 5.5 prompts and fast mode. Usage collected by an older BurnLog whose transcript is gone is priced as if every cache write were a 5-minute one, so it can be a little low. Claude Code also makes a few calls that it doesn't write to the transcript; its own session cost includes them, BurnLog's doesn't. The prices are in `CLAUDE_PRICES` in `burnlog.py`; a model that isn't there shows `?`.

## Storage and privacy

History is stored in `$XDG_STATE_HOME/burnlog/burnlog.sqlite3` (normally `~/.local/state/burnlog/burnlog.sqlite3`) and kept until you delete it. Collecting again updates records instead of duplicating them. Usage whose folder is missing or unknown isn't assigned to a project.

BurnLog reads the local session files of Codex, Claude Code, Pi and Antigravity, and Antigravity's list of conversations for their folders. It stores:

- session and record IDs, timestamps, agent and model names, source versions
- token counts, and recorded or estimated costs
- what identifies the repository, local checkout paths, and the paths of the session files it has read

It does **not** store prompts, responses, tool output, credentials or raw transcript lines. It doesn't change the session files, contact GitHub, send telemetry, or use the network while collecting.

## Coming from herdr-burnlog

BurnLog is the successor of [herdr-burnlog](https://github.com/naturalmoods/herdr-burnlog), the plugin for the older `herdr` terminal program. Copy the old history once, before the first start. The format is the same:

```sh
mkdir -p ~/.local/state/burnlog
sqlite3 ~/.local/state/herdr/plugins/herdr-burnlog/burnlog.sqlite3 ".backup $HOME/.local/state/burnlog/burnlog.sqlite3"
```
