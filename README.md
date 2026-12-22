# BurnLog

See how many tokens your coding agents use, by project and model, in the [Herdr app](https://github.com/herdrdev/herdr-app). Works with Claude Code, Codex and Pi. Everything stays on your machine.

![BurnLog](preview.png)

## Install

You need Python 3.10 or newer and Git.

```sh
git clone https://github.com/naturalmoods/burnlog
cp -r burnlog/mods/burnlog ~/.config/herdr-app/mods/
```

Add this line to the `global` section of `~/.config/herdr-app/keys.json`:

```json
"ctrl-shift-m": "mod.open:burnlog",
```

If your agents run on another machine, copy the mod to the same folder there too.

## Use

- `Ctrl+Shift+M` opens BurnLog and collects new usage.
- `Left` and `Right` switch views, `P` switches between all time, this month and today, `Esc` closes. Clicking works too.
- A `?` cost means the agent didn't record prices. Of the three, only Pi does.

Claude Code deletes its transcripts after 30 days by default, so open BurnLog regularly or set up [daily collection](docs/details.md#daily-collection).

More in [the details](docs/details.md): command line, other machines, privacy, and moving from herdr-burnlog.
