# BurnLog details

## Compatibility

- Python 3.10 or newer (standard library only) and Git
- The Herdr app with herdr-core 0.1.18 or newer; older cores report the folder a terminal started in, so "Open projects" can be off
- The agents run on Linux or macOS. The app itself may run elsewhere, Windows included, with those machines added to it over SSH

Tested on Linux with Herdr 0.1.21 and herdr-core 0.1.23, and from the Windows app 0.1.21 with agents on a Linux machine. Verified source formats are Codex CLI 0.153.4–0.157.1, Claude Code 2.1.220–2.1.282, and Pi session format 3.

## Agents on another machine

The dialog reports on the machine of the space it was opened from. For a space on another machine it runs the script there, so copy the mod to `~/.config/herdr-app/mods/burnlog` on that machine too. The app doesn't have to be installed there. Each machine keeps its own history.

## Daily collection

Opening the dialog collects new usage. To collect without opening it, add the timer (systemd) on the machine where the agents run, from the folder you cloned into:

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
./burnlog project my-repository
```

`--daily` and `--monthly` are the current UTC day and month; the default is `--all-time`. Every report starts with the dates it covers.

In a Herdr terminal, `projects` and `models` list only projects open in Herdr; `--all-projects` lists every Git project (plain folders show only while open).

## Reading the numbers

- A `?` means the source didn't record that value. A cost is shown only if every record behind it has one.
- TOTAL is the total the source recorded; for Claude Code, which records none, it is input, output and cache added up.
- The columns don't always add up to TOTAL, because sources count cached input differently.

## Storage and privacy

History is stored in `$XDG_STATE_HOME/burnlog/burnlog.sqlite3` (normally `~/.local/state/burnlog/burnlog.sqlite3`) and kept until you delete it. Collecting again updates records instead of duplicating them. Usage whose folder is missing or unknown isn't assigned to a project.

BurnLog reads the local session files of Codex, Claude Code and Pi. It stores:

- session and record IDs, timestamps, agent and model names, source versions
- token counts and the costs the source recorded
- what identifies the repository, and local checkout paths

It does **not** store prompts, responses, tool output, credentials or raw transcript lines. It doesn't change the session files, contact GitHub, send telemetry, or use the network while collecting.

## Coming from herdr-burnlog

BurnLog is the successor of [herdr-burnlog](https://github.com/naturalmoods/herdr-burnlog), the plugin for the older `herdr` terminal program. Copy the old history once, before the first start. The format is the same:

```sh
mkdir -p ~/.local/state/burnlog
sqlite3 ~/.local/state/herdr/plugins/herdr-burnlog/burnlog.sqlite3 ".backup $HOME/.local/state/burnlog/burnlog.sqlite3"
```
