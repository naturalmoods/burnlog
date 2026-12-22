# BurnLog

See what your coding agents cost, how long they worked and why it cost that much, project by project, in the [Herdr app](https://github.com/herdrdev/herdr-app). Works with Claude Code, Codex, Pi and Antigravity. Everything stays on your machine.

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
- `Left` and `Right` switch views, `P` switches the period, `Esc` closes. Clicking works too.
- Click a project to see what its cost went to and which sessions cost the most.
- `C` copies a table by month and project, ready to paste into a spreadsheet.
- Costs are what the usage would cost at API prices, not what your subscription charges. `≈` marks BurnLog's own estimate, `?` or `+` usage without a price ([more](docs/details.md#costs)).

Claude Code deletes its transcripts after 30 days by default, so open BurnLog regularly or set up [daily collection](docs/details.md#daily-collection).

More in [the details](docs/details.md): command line, other machines, privacy, and moving from herdr-burnlog.
