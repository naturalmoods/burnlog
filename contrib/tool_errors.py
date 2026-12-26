#!/usr/bin/env python3
"""Count the failed tool calls of each model in local Claude Code and Pi sessions. Read-only.

  python3 contrib/tool_errors.py            the last 30 days
  python3 contrib/tool_errors.py --days 7

A probe, not a BurnLog feature: it shows whether models differ enough in errors to be worth a view.
A failing test or a search without a match is normal work, so only errors that the machine caused
are compared: a missing command, no permission, a timeout, a busy port, no memory or disk space.
It prints model names, counts and names of missing commands. It stores and sends nothing.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

# The first match wins. Claude Code writes "Exit code 127", Pi "Command exited with code 127".
MACHINE = {
    "missing": r"command not found|executable file not found|exit(?:ed with)? code 127\b",
    "permission": r"permission denied|operation not permitted|\bEACCES\b|\bEPERM\b|read-only file system"
                  r"|sudo: a (?:password|terminal) is required",
    "timeout": r"command timed out|timed out after|\bETIMEDOUT\b|exit(?:ed with)? code 124\b",
    "port": r"address already in use|\bEADDRINUSE\b",
    "resources": r"no space left on device|cannot allocate memory|too many open files|\bENOSPC\b|\bEMFILE\b"
                 r"|exit(?:ed with)? code 137\b",
}
DECLINED = r"the user doesn't want to|user rejected|requested permissions to"
# "bash: line 1: fd: command not found" and "zsh: command not found: fd"
COMMAND = re.compile(r"command not found: ([\w.+-]+)|([\w.+-]+): command not found(?!: )")


def text_of(content) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(block.get("text") or "" for block in content or [] if isinstance(block, dict))


def cause(text: str) -> str:
    if re.search(DECLINED, text, re.I):
        return "declined"
    return next((name for name, pattern in MACHINE.items() if re.search(pattern, text, re.I)), "other")


def rows_of(path: Path):
    with path.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:  # the last line of a running session can be cut off
                continue
            if isinstance(row, dict):
                yield row


def results_of(path: Path):
    """(call ID, model, timestamp, failed, text) of every tool result in a session file of either agent."""
    models = {}
    for row in rows_of(path):
        message = row.get("message")
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        blocks = [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []
        at = row.get("timestamp") or ""
        for block in blocks:
            if block.get("type") == "tool_use":
                models[block.get("id")] = f"claude: {message.get('model')}"
            elif block.get("type") == "toolCall":
                models[block.get("id")] = f"pi: {message.get('provider')}/{message.get('model')}"
            elif block.get("type") == "tool_result" and block.get("tool_use_id") in models:
                call = block["tool_use_id"]
                yield call, models[call], at, bool(block.get("is_error")), text_of(block.get("content"))
        if message.get("role") == "toolResult" and message.get("toolCallId") in models:
            call = message["toolCallId"]
            yield call, models[call], at, bool(message.get("isError")), text_of(content)


def count(roots, since: str) -> tuple[dict[str, Counter], Counter]:
    models, commands, seen = defaultdict(Counter), Counter(), set()
    for path in sorted(path for root in roots if root.is_dir() for path in root.rglob("*.jsonl")):
        for call, model, at, failed, text in results_of(path):
            if at < since or (model, call) in seen:  # resumed and forked sessions repeat earlier calls
                continue
            seen.add((model, call))
            models[model]["calls"] += 1
            if failed:
                models[model][name := cause(text)] += 1
                if name == "missing":
                    commands.update({a or b for a, b in COMMAND.findall(text)})
    return models, commands


def report(models: dict[str, Counter], commands: Counter) -> str:
    if not models:
        return "No tool calls found in this period."
    head = ["MODEL", "CALLS", "MACHINE/100", *(name.upper() for name in MACHINE), "DECLINED", "OTHER"]
    table = [head]
    for model, found in sorted(models.items(), key=lambda item: -item[1]["calls"]):
        machine = sum(found[name] for name in MACHINE)
        table.append([model, found["calls"], f"{100 * machine / found['calls']:.1f}",
                      *(found[name] for name in MACHINE), found["declined"], found["other"]])
    widths = [max(len(str(row[i])) for row in table) for i in range(len(head))]
    lines = ["  ".join(str(cell).ljust(width) if i == 0 else str(cell).rjust(width)
                       for i, (cell, width) in enumerate(zip(row, widths))) for row in table]
    if commands:
        lines += ["", "Missing commands: " + ", ".join(f"{name} ({n})" for name, n in commands.most_common(15))]
    return "\n".join(lines + [
        "", "MACHINE/100: errors caused by the machine per 100 tool calls. Do not compare models with few calls,",
        "or models that did different work. OTHER is mostly normal work, such as failing tests."])


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--claude", type=Path, default=Path.home() / ".claude/projects", metavar="PATH")
    parser.add_argument("--pi", type=Path, default=Path.home() / ".pi/agent/sessions", metavar="PATH")
    args = parser.parse_args(argv)
    since = (datetime.now(timezone.utc) - timedelta(days=args.days)).strftime("%Y-%m-%dT%H:%M:%S")
    print(report(*count([args.claude, args.pi], since)))


if __name__ == "__main__":
    main()
