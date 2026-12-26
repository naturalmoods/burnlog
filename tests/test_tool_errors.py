import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "contrib"))
from tool_errors import cause, count, report  # noqa: E402

AT = "2026-12-01T00:00:00Z"


def claude(n, failed, text, at=AT):
    return [{"type": "assistant", "timestamp": at, "message": {"role": "assistant", "model": "opus", "content": [
                {"type": "tool_use", "id": f"t{n}", "name": "Bash"}]}},
            {"type": "user", "timestamp": at, "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": f"t{n}", "is_error": failed, "content": text}]}}]


def pi(n, failed, text):
    return [{"type": "message", "timestamp": AT, "message": {"role": "assistant", "provider": "mistral", "model": "flash",
                "content": [{"type": "toolCall", "id": f"c{n}", "name": "bash"}]}},
            {"type": "message", "timestamp": AT, "message": {"role": "toolResult", "toolCallId": f"c{n}",
                "isError": failed, "content": [{"type": "text", "text": text}]}}]


class ToolErrorsTest(unittest.TestCase):
    def test_causes(self):
        for text, expected in {
            "Exit code 127\n/bin/bash: line 1: fd: command not found": "missing",
            "rg: Permission denied (os error 13)": "permission",
            "Command timed out after 120 seconds": "timeout",
            "Error: listen EADDRINUSE: address already in use :::3000": "port",
            "Command exited with code 137": "resources",
            "The user doesn't want to proceed with this tool use.": "declined",
            "Exit code 1\n3 tests failed": "other",
        }.items():
            self.assertEqual(expected, cause(text), text)

    def test_counts_each_call_once_per_model(self):
        rows = [*claude(1, True, "Exit code 127\nbash: fd: command not found"), *claude(2, False, "command not found"),
                *claude(3, True, "Exit code 1"), *claude(4, True, "Command timed out", at="2026-01-01T00:00:00Z")]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            lines = "".join(json.dumps(row) + "\n" for row in rows)
            (root / "a.jsonl").write_text(lines + '{"cut off')
            (root / "resumed.jsonl").write_text(lines)
            (root / "pi.jsonl").write_text("".join(json.dumps(r) + "\n" for r in pi(1, True, "zsh: command not found: jq")))
            models, commands = count([root, root / "missing"], "2026-11-01")
        self.assertEqual({"claude: opus": {"calls": 3, "missing": 1, "other": 1},
                          "pi: mistral/flash": {"calls": 1, "missing": 1}}, {k: dict(v) for k, v in models.items()})
        self.assertEqual({"fd": 1, "jq": 1}, dict(commands))
        self.assertRegex(report(models, commands), r"claude: opus +3 +33\.3 ")
        self.assertIn("No tool calls", report({}, commands))


if __name__ == "__main__":
    unittest.main()
