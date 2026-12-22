# BurnLog

Local token and cost history for your coding agents, by project and model, as a dialog in the [Herdr app](https://github.com/herdrdev/herdr-app). It reads the session files Codex, Claude Code and Pi already write, and keeps its own SQLite copy after those files are gone.

![BurnLog](preview.png)

This is the successor of [herdr-burnlog](https://github.com/naturalmoods/herdr-burnlog), the plugin for the older `herdr` terminal program.

## Requirements

- Python 3.10 or newer (standard library only) and Git
- The Herdr app with herdr-core 0.1.18 or newer; older cores report the folder a terminal started in, so "Open projects" can be off
- The agents run on Linux or macOS. The app itself may run elsewhere, Windows included, with those machines added to it over SSH

Tested on Linux with Herdr 0.1.21 and herdr-core 0.1.23, and from the Windows app 0.1.21 with agents on a Linux machine. Verified source formats are Codex CLI 0.153.4–0.157.1, Claude Code 2.1.220–2.1.282, and Pi session format 3.

## Install

```sh
git clone https://github.com/naturalmoods/burnlog
cp -r burnlog/mods/burnlog ~/.config/herdr-app/mods/
```

Then add the key from [keys.json](keys.json) to the `global` section of `~/.config/herdr-app/keys.json`:

```json
"ctrl-shift-m": "mod.open:burnlog"
```

### Agents on another machine

The dialog reports on the machine of the space it was opened from. For a space on another machine it runs the script there, so copy the mod to `~/.config/herdr-app/mods/burnlog` on that machine too. The app doesn't have to be installed there. Each machine keeps its own history.

### Daily collection

Opening the dialog collects new usage. Claude Code deletes transcripts after 30 days by default, so if you may go longer without opening it, add the timer (systemd):

```sh
mkdir -p ~/.config/systemd/user
cp burnlog/contrib/burnlog.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now burnlog.timer
```

### Coming from herdr-burnlog

Copy the old history once, before the first start. The format is the same:

```sh
mkdir -p ~/.local/state/burnlog
sqlite3 ~/.local/state/herdr/plugins/herdr-burnlog/burnlog.sqlite3 ".backup $HOME/.local/state/burnlog/burnlog.sqlite3"
```

## Use

`Ctrl+Shift+M` opens the dialog on the focused terminal's project. Left and Right switch between the current project, open projects, all projects and models; `P` or a click switches between all time, this month and today; Esc closes it.

The same reports work from a shell:

```sh
./burnlog collect
./burnlog current --daily
./burnlog projects --monthly
./burnlog models --all-projects
./burnlog project my-repository
```

`--daily` and `--monthly` are the current UTC day and month; the default is `--all-time`. Every report starts with the dates it covers. In a Herdr terminal, `projects` and `models` list only projects open in Herdr; `--all-projects` lists every Git project (plain folders show only while open).

History is stored in `$XDG_STATE_HOME/burnlog/burnlog.sqlite3` (normally `~/.local/state/burnlog/burnlog.sqlite3`).

A `?` total means at least one contributing source record lacks that value. Token categories are reported separately; they are not added together because source semantics differ.

## Privacy and retention

BurnLog reads local Codex, Claude Code, and Pi JSONL session files. It stores session/evidence IDs, timestamps, agent/model names, token and source-recorded cost fields, source versions, repository identity evidence, and local checkout paths. It does **not** store prompts, responses, tool output, credentials, or raw transcript lines. It does not modify source sessions, contact GitHub, send telemetry, or make network requests during collection.

The SQLite history is retained indefinitely until the user deletes it. Collection is idempotent, so rescans and restarts update stable evidence rather than duplicating it. Missing or untrusted source cwd remains unattributed.

Treat the database as private: local paths and repository remotes can still reveal sensitive project names. Herdr mods run unsandboxed as the current user; read the code before installing.

## Limitations

- Usage is collected when you open the dialog, by the daily timer, or by `burnlog.py collect`. There is no daemon.
- Costs are shown only when recorded by the source; BurnLog never estimates prices. A total cost is `?` if any of its records lacks a cost (e.g. Claude Code or Codex usage). Token totals add up whatever the sources recorded.
- Only this machine's session files are read. Work done on another computer is not included; there is no sync or database merge. To include it, copy that machine's session folders (`~/.claude/projects`, `~/.pi/agent/sessions`, `~/.codex/sessions`) here and run `burnlog.py collect --claude PATH --pi PATH --codex PATH`. Sessions whose checkout path does not exist here stay unattributed.
- History starts at the oldest session file still on disk when BurnLog first ran. Claude Code deletes transcripts after 30 days by default (`cleanupPeriodDays`), so older Claude usage cannot be recovered; from then on BurnLog keeps its own copy.
- CACHE is usually most of TOTAL: agents resend the whole conversation on every call, and each resend counts as cache reads. INPUT counts only new, uncached tokens. Cache reads are billed at a fraction of the input price.
- Claude Code records no total or cost; BurnLog sums its input, output and cache tokens (they do not overlap) and shows `?` for cost.
- The `models` view hides Claude Code `<synthetic>` rows (placeholders for interrupts and API errors) and rows where the source recorded no token data.
- JSON/CSV export and OpenCode collection are not implemented.
- A session stays with the project it was first seen in, even if its folder later becomes part of another repository.
- Spaces on other machines are not covered.

## Checks

```sh
python3 -m unittest discover -s tests -v
herdr-app check mods/burnlog
```

## License

[MIT](LICENSE)
