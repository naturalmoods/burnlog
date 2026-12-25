# BurnLog

**What did this project cost, how many hours went into it, and why so much?** BurnLog answers that for Claude Code, Codex, Pi, Antigravity and OpenCode, in a dialog in the [Herdr app](https://github.com/herdrdev/herdr-app).

![An itemized bill for your agents: what drove the cost, every session opened, hours you can bill, and a history that stays on your machine](preview.png)

## What makes it different

Most usage mods for Herdr show how much of your plan is left. BurnLog shows where the work went:

- **Why it cost that much.** How much went on rereading the chat, storing it and answering, and how much long chats, subagents and expired caches added, whichever agent you use.
- **What happened in a costly session.** Its cost from start to end, every pause, and what each expired cache cost. Copy a command to continue it.
- **Which skills you really use.** The top 10 per project and over all of them, with how often each was used and what the work with it cost.
- **Hours, not just tokens.** How long agents worked on each project, and how long with every subagent added up.
- **Projects, not folders.** Worktrees and new clones of a repository count as the same project.
- **A history that stays.** Claude Code deletes its transcripts after 30 days by default. BurnLog keeps the numbers, never your prompts.
- **A table for your invoice.** `C` copies cost and hours by month and project, ready to paste into a spreadsheet.
- **Nothing leaves your machine.** No login, no network, no packages to install.

![Projects by cost and hours](docs/projects.png)

![The ten skills used most, with their cost](docs/skills.png)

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
- Pick this project, the open ones or all of them, and a period. Below the total, switch between projects or sessions, models, skills, and why it cost that much.
- Click a project to open it, and a session in it to see its timeline. Everything works from the keyboard too; the keys are at the bottom of the dialog.
- Costs are what the usage would cost at API prices, not what your subscription charges. `≈` marks BurnLog's own estimate. Models without a known price show `?`, or `+` in a total ([more](docs/details.md#costs)).

To keep the history complete, open BurnLog regularly or set up [daily collection](docs/details.md#daily-collection).

More in [the details](docs/details.md): command line, other machines, privacy, and moving from herdr-burnlog.
