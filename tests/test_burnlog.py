import csv
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "mods/burnlog/burnlog.py"
sys.path.insert(0, str(SCRIPT.parent))

from burnlog import (
    IdentityConflict,
    RecordConflict,
    Store,
    collect_antigravity,
    collect_claude,
    collect_codex,
    collect_opencode,
    collect_pi,
    _claude_cost,
    _period_bounds,
    _select_project,
    default_database_path,
    normalize_remote,
)


def git(path, *args):
    subprocess.run(
        ["git", "-C", str(path), *args],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def init_repo(path):
    path.mkdir(parents=True)
    git(path, "init", "-q")
    git(path, "config", "user.email", "test@example.invalid")
    git(path, "config", "user.name", "BurnLog Test")
    (path / "file.txt").write_text("test\n", encoding="utf-8")
    git(path, "add", "file.txt")
    git(path, "commit", "-qm", "initial")


class BurnLogTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.database = self.root / "state" / "burnlog.sqlite3"

    def tearDown(self):
        self.temp.cleanup()

    def fixture(self, name):
        source = Path(__file__).parent / "fixtures" / name
        target = self.root / name
        target.write_text(
            source.read_text(encoding="utf-8").replace("/workspace/example", str(self.repo)),
            encoding="utf-8",
        )
        return target

    def test_reclone_and_restart_keep_identity_and_history(self):
        source = self.root / "source"
        origin = self.root / "origin.git"
        first = self.root / "first"
        second = self.root / "second"
        init_repo(source)
        subprocess.run(["git", "clone", "-q", "--bare", str(source), str(origin)], check=True)
        subprocess.run(["git", "clone", "-q", str(origin), str(first)], check=True)

        with Store(self.database) as store:
            project = store.resolve_project(first)
            self.assertTrue(store.add_record(project, "test", "record-1", {"tokens": 3}))

        subprocess.run(["git", "clone", "-q", str(origin), str(second)], check=True)
        with Store(self.database) as store:
            self.assertEqual(project, store.resolve_project(second))
            self.assertEqual([{"source": "test", "external_id": "record-1", "payload": {"tokens": 3}}], store.records(project))

    def test_worktrees_share_project(self):
        main = self.root / "main"
        worktree = self.root / "worktree"
        init_repo(main)
        git(main, "worktree", "add", "-qb", "other", str(worktree))
        with Store(self.database) as store:
            self.assertEqual(store.resolve_project(main), store.resolve_project(worktree))

    def test_unrelated_same_basename_stay_separate(self):
        first = self.root / "one" / "project"
        second = self.root / "two" / "project"
        init_repo(first)
        init_repo(second)
        with Store(self.database) as store:
            self.assertNotEqual(store.resolve_project(first), store.resolve_project(second))

    def test_duplicate_collection_is_idempotent(self):
        repo = self.root / "repo"
        init_repo(repo)
        with Store(self.database) as store:
            project = store.resolve_project(repo)
            self.assertTrue(store.add_record(project, "pi", "message-1", {"input": 2}))
            self.assertFalse(store.add_record(project, "pi", "message-1", {"input": 2}))
            with self.assertRaises(RecordConflict):
                store.add_record(project, "pi", "message-1", {"input": 4})
            self.assertEqual(1, len(store.records(project)))

    def test_reconciliation_moves_provisional_history(self):
        provisional_repo = self.root / "provisional"
        authoritative_repo = self.root / "authoritative"
        init_repo(provisional_repo)
        init_repo(authoritative_repo)
        with Store(self.database) as store:
            provisional = store.resolve_project(provisional_repo)
            store.add_record(provisional, "codex", "turn-1", {"output": 5})
            store.save_session("codex", "session-1", provisional, str(provisional_repo), None,
                               None, None, [], [])
            authoritative = store.resolve_project(authoritative_repo, github_id=12345)
            self.assertNotEqual(provisional, authoritative)
            self.assertEqual(authoritative, store.reconcile(provisional, 12345))
            self.assertEqual(1, len(store.records(authoritative)))
            self.assertEqual(authoritative, store.sessions()[0]["project_id"])
            self.assertEqual(authoritative, store.resolve_project(provisional_repo, github_id=12345))

    def test_conflicting_authoritative_ids_never_merge(self):
        repo = self.root / "repo"
        init_repo(repo)
        with Store(self.database) as store:
            project = store.resolve_project(repo, github_id=111)
            with self.assertRaises(IdentityConflict):
                store.reconcile(project, 222)
            with self.assertRaises(IdentityConflict):
                store.resolve_project(repo, github_id=222)

    def test_remote_normalization(self):
        for remote in ('https://github.com/Owner/Repo.git',
                       'ssh://git@github.com/owner/repo.git',
                       'git@github.com:owner/repo.git'):
            self.assertEqual('github.com/owner/repo', normalize_remote(remote))
        local = self.root / 'repo.git'
        self.assertEqual(normalize_remote(str(local)), normalize_remote(local.as_uri()))
        self.assertNotEqual(normalize_remote(str(local)), normalize_remote(str(self.root / 'repo')))

    def test_fork_with_known_upstream_stays_separate(self):
        upstream, fork = self.root / 'upstream', self.root / 'fork'
        init_repo(upstream)
        init_repo(fork)
        git(upstream, 'remote', 'add', 'origin', 'https://github.com/org/repo.git')
        git(fork, 'remote', 'add', 'origin', 'git@github.com:fork/repo.git')
        git(fork, 'remote', 'add', 'upstream', 'https://github.com/org/repo.git')
        with Store(self.database) as store:
            self.assertNotEqual(store.resolve_project(upstream), store.resolve_project(fork))

    def test_changed_remote_does_not_reuse_history(self):
        repo = self.root / 'repo'
        init_repo(repo)
        git(repo, 'remote', 'add', 'origin', 'https://github.com/one/repo.git')
        with Store(self.database) as store:
            project = store.resolve_project(repo)
            store.add_record(project, 'test', '1', {'input': 3})
            git(repo, 'remote', 'set-url', 'origin', 'https://github.com/two/repo.git')
            with self.assertRaises(IdentityConflict):
                store.resolve_project(repo)
            self.assertEqual(1, len(store.records(project)))

    def test_collectors_are_idempotent_across_rescan_and_restart(self):
        self.repo = self.root / "repo"
        init_repo(self.repo)
        codex = self.fixture("codex.jsonl")
        claude = self.fixture("claude.jsonl")
        pi = self.fixture("pi.jsonl")

        with Store(self.database) as store:
            self.assertEqual(2, collect_codex(store, codex)["usage_changed"])
            self.assertEqual(2, collect_claude(store, claude)["usage_changed"])
            self.assertEqual(4, collect_pi(store, pi)["usage_changed"])
            self.assertEqual(0, collect_codex(store, codex)["usage_changed"])
            self.assertEqual(0, collect_claude(store, claude)["usage_changed"])
            self.assertEqual(0, collect_pi(store, pi)["usage_changed"])
            self.assertEqual(3, len(store.sessions()))

        with Store(self.database) as store:
            codex_usage = store.usage("codex", "codex-session-example")
            self.assertEqual(2, len(codex_usage))  # token_count mirrors are deliberately ignored
            self.assertEqual((100, 60, 10, 120), (
                codex_usage[0]["input_tokens"], codex_usage[0]["cache_read_tokens"],
                codex_usage[0]["cache_write_tokens"], codex_usage[0]["total_tokens"],
            ))
            self.assertEqual("unavailable", codex_usage[0]["cost_provenance"])
            self.assertEqual(2, len(store.models("codex", "codex-session-example")))

            claude_usage = store.usage("claude", "claude-session-example")
            self.assertEqual(2, len(claude_usage))
            self.assertEqual(7, claude_usage[0]["output_tokens"])
            self.assertEqual(3 + 7 + 4 + 5, claude_usage[0]["total_tokens"])
            self.assertEqual(2, len(store.models("claude", "claude-session-example")))

            pi_usage = store.usage("pi", "pi-session-example")
            self.assertEqual(4, len(pi_usage))
            self.assertEqual("recorded", pi_usage[0]["cost_provenance"])
            unknown = next(row for row in pi_usage if row["evidence_id"] == "compaction:compact-example-unknown")
            self.assertIsNone(unknown["input_tokens"])
            self.assertIsNone(unknown["cost_total"])
            self.assertEqual("unavailable", unknown["cost_provenance"])
            self.assertEqual(["pi-model-a", "pi-model-b"], [
                row["model"] for row in store.models("pi", "pi-session-example")
            ])

    def test_claude_stream_growth_updates_one_message(self):
        self.repo = self.root / "repo"
        init_repo(self.repo)
        lines = (Path(__file__).parent / "fixtures" / "claude.jsonl").read_text().splitlines()
        path = self.root / "growing.jsonl"
        path.write_text(lines[0].replace("/workspace/example", str(self.repo)) + "\n")
        with Store(self.database) as store:
            self.assertEqual(1, collect_claude(store, path)["usage_changed"])
            self.assertEqual(2, store.usage("claude", "claude-session-example")[0]["output_tokens"])
            with path.open("a", encoding="utf-8") as target:
                target.write(lines[1].replace("/workspace/example", str(self.repo)) + "\n")
            self.assertEqual(1, collect_claude(store, path)["usage_changed"])
            usage = store.usage("claude", "claude-session-example")
            self.assertEqual(1, len(usage))
            self.assertEqual(7, usage[0]["output_tokens"])

    def test_partial_final_record_is_collected_after_completion(self):
        self.repo = self.root / "repo"
        init_repo(self.repo)
        path = self.root / "partial.jsonl"
        header = {"type": "session", "version": 3, "id": "partial-session",
                  "timestamp": "2026-01-04T00:00:00Z", "cwd": str(self.repo)}
        message = {"type": "message", "id": "partial-message", "timestamp": "2026-01-04T00:00:01Z",
                   "message": {"role": "assistant", "provider": "example", "model": "example-model",
                               "usage": {"input": 1, "output": 2, "cacheRead": 3, "cacheWrite": 4,
                                         "totalTokens": 10}}}
        import json
        encoded = json.dumps(message)
        path.write_text(json.dumps(header) + "\n" + encoded[:20], encoding="utf-8")
        with Store(self.database) as store:
            first = collect_pi(store, path)
            self.assertEqual(1, first["incomplete"])
            self.assertEqual([], store.usage("pi", "partial-session"))
            with path.open("a", encoding="utf-8") as target:
                target.write(encoded[20:] + "\n")
            self.assertEqual(1, collect_pi(store, path)["usage_changed"])
            self.assertEqual(1, len(store.usage("pi", "partial-session")))

    def test_untrusted_source_cwd_stays_unattributed(self):
        path = self.root / "unknown.jsonl"
        fixture = (Path(__file__).parent / "fixtures" / "codex.jsonl").read_text()
        path.write_text(fixture.replace("/workspace/example", "relative/project"), encoding="utf-8")
        with Store(self.database) as store:
            result = collect_codex(store, path)
            self.assertEqual(1, result["unattributed"])
            self.assertIsNone(store.sessions()[0]["project_id"])

    def test_cli_persists_and_reports_projects_models_and_current(self):
        self.repo = self.root / "repo"
        init_repo(self.repo)
        script = SCRIPT
        env = os.environ | {"XDG_STATE_HOME": str(self.root / "state")}
        collect = subprocess.run(
            ["python3", str(script), "collect", "--codex", str(self.fixture("codex.jsonl")),
             "--claude", str(self.fixture("claude.jsonl")), "--pi", str(self.fixture("pi.jsonl"))],
            env=env, text=True, capture_output=True, check=True,
        )
        self.assertEqual(8, sum(item["usage_changed"] for item in json.loads(collect.stdout).values()))

        projects = subprocess.run(
            ["python3", str(script), "projects", "--all-time", "--all-projects"], env=env,
            text=True, capture_output=True, check=True,
        ).stdout
        models = subprocess.run(
            ["python3", str(script), "models", "--all-time", "--all-projects"], env=env,
            text=True, capture_output=True, check=True,
        ).stdout
        current = subprocess.run(
            ["python3", str(script), "current", "--all-time"], cwd=self.repo, env=env,
            text=True, capture_output=True, check=True,
        ).stdout
        self.assertIn("repo", projects)
        with Store(self.root / "state" / "burnlog" / "burnlog.sqlite3") as store:
            project_id = store.sessions()[0]["project_id"]
        self.assertNotIn(project_id, projects)
        selected = subprocess.check_output(
            ["python3", str(script), "project", project_id], env=env, text=True)
        self.assertIn("pi-model-b", selected)
        self.assertIn("codex-model-a", models)
        self.assertIn("pi-model-b", models)
        self.assertIn("AGENT   MODEL", current)
        self.assertIn("codex-model-a", current)
        self.assertIn("?", current)  # unavailable mixed-source total/cost stays visible
        self.assertIn("120", current)  # Codex total does not add its overlapping cached input
        self.assertRegex(current, r"^Period: all time, 2\d{3}-\d\d-\d\d( to 2\d{3}-\d\d-\d\d)?\n")
        month = subprocess.check_output(
            ["python3", str(script), "current", "--monthly"], cwd=self.repo, env=env, text=True)
        self.assertRegex(month, r"^Period: this month, \d{4}-\d\d-01 to \d{4}-\d\d-(28|29|30|31)\n")
        today = subprocess.check_output(
            ["python3", str(script), "models", "--daily", "--all-projects"], env=env, text=True)
        self.assertRegex(today, r"^Period: today, \d{4}-\d\d-\d\d\n")
        self.assertRegex(current, r"MONTH +TOTAL +COST\n2\d{3}-\d\d .*█")

    def test_project_selector_rejects_ambiguous_names(self):
        first = self.root / "one" / "same"
        second = self.root / "two" / "same"
        init_repo(first)
        init_repo(second)
        with Store(self.database) as store:
            store.resolve_project(first)
            store.resolve_project(second)
            with self.assertRaisesRegex(ValueError, "ambiguous"):
                _select_project(store, "same")

    def test_period_boundaries_are_local_calendar_boundaries(self):
        self.addCleanup(time.tzset)  # runs last, when the environment is back
        environment = mock.patch.dict(os.environ, {"TZ": "Europe/Budapest"})
        environment.start()
        self.addCleanup(environment.stop)
        time.tzset()
        now = datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc)  # already 2027 in Budapest
        self.assertEqual(("2027-01-01T00:00:00+01:00", "2027-01-02T00:00:00+01:00"), _period_bounds("daily", now))
        self.assertEqual(("2027-01-01T00:00:00+01:00", "2027-02-01T00:00:00+01:00"), _period_bounds("monthly", now))
        self.assertEqual(("2026-12-01T00:00:00+01:00", "2027-01-01T00:00:00+01:00"), _period_bounds("last-month", now))
        # Summer time starts on March 28, 2027: that month and that day have two offsets.
        march = datetime(2027, 3, 28, 12, tzinfo=timezone.utc)
        self.assertEqual(("2027-03-28T00:00:00+01:00", "2027-03-29T00:00:00+02:00"), _period_bounds("daily", march))
        self.assertEqual(("2027-03-01T00:00:00+01:00", "2027-04-01T00:00:00+02:00"), _period_bounds("monthly", march))

    def test_forked_session_counts_copied_calls_once(self):
        self.repo = self.root / "repo"
        init_repo(self.repo)
        parent = self.fixture("pi.jsonl")
        fork = self.root / "a-fork.jsonl"  # read before its parent
        lines = parent.read_text().splitlines()
        header = json.loads(lines[0]) | {"id": "fork", "timestamp": "2026-01-04T00:00:00Z"}
        own = json.loads(lines[-1]) | {"id": "own", "timestamp": "2026-01-04T00:00:01Z"}
        fork.write_text("\n".join([json.dumps(header), *lines[1:], json.dumps(own)]) + "\n")
        with Store(self.database) as store:
            for _ in range(2):
                collect_pi(store, [fork, parent])
                self.assertEqual(4, len(store.usage("pi", "pi-session-example")))
                self.assertEqual(["message:own"], [row["evidence_id"] for row in store.usage("pi", "fork")])
            # An older version stored the copies too; reading the unchanged calls again removes them.
            with store.db:
                store.db.execute("""INSERT INTO usage_records (agent, session_id, evidence_id, timestamp, cost_provenance)
                    SELECT agent, 'fork', evidence_id, timestamp, cost_provenance FROM usage_records
                    WHERE session_id='pi-session-example'""")
                store.db.execute("DELETE FROM read_files")
            self.assertEqual(0, collect_pi(store, [fork, parent])["usage_changed"])
            self.assertEqual(1, len(store.usage("pi", "fork")))

    def test_unchanged_files_are_not_read_again(self):
        self.repo = self.root / "repo"
        init_repo(self.repo)
        path = self.fixture("pi.jsonl")
        with Store(self.database) as store:
            collect_pi(store, path)
            with mock.patch("burnlog._read_jsonl", side_effect=AssertionError("read again")):
                self.assertEqual(1, collect_pi(store, path)["files"])
            with path.open("a", encoding="utf-8") as target:
                target.write(json.dumps({"type": "message", "id": "later", "timestamp": "2026-01-03T01:00:00Z",
                                         "message": {"role": "assistant", "usage": {"totalTokens": 1}}}) + "\n")
            self.assertEqual(1, collect_pi(store, path)["usage_changed"])

    def test_claude_cost_matches_what_claude_code_recorded(self):
        # From a cost-state record of Claude Code: 1.9492144 USD.
        self.assertAlmostEqual(1.9492144, _claude_cost(
            "claude-opus-5-5", 760, 14952, 2776232, 136486,
            {"cache_creation": {"ephemeral_1h_input_tokens": 136486}})["total"])
        self.assertAlmostEqual(0.0125, _claude_cost("claude-haiku-4-5-20251001", 0, 0, 0, 10000)["total"])
        self.assertAlmostEqual(0.055, _claude_cost("claude-haiku-5-5", 110000, 0, 0, 0)["total"])  # long prompt
        self.assertIsNone(_claude_cost("claude-model-a", 1, 1, 1, 1))

    def test_stored_claude_usage_is_priced_without_its_transcript(self):
        with Store(self.database) as store:
            store.save_session("claude", "old", None, None, None, None, None, [{
                "evidence_id": "message:old", "model": "claude-opus-5", "input_tokens": 0, "output_tokens": 1000000,
                "cache_read_tokens": 0, "cache_write_tokens": 0, "total_tokens": 1000000,
                "cost_provenance": "unavailable"}], [])
            collect_claude(store, [])
            row = store.usage("claude", "old")[0]
            self.assertEqual((25.0, "estimated"), (row["cost_total"], row["cost_provenance"]))

    def claude_session(self, name, calls, **fields):
        """calls: (minute, cache read, 1-hour cache write)"""
        path = self.root / f"{name}.jsonl"
        path.write_text("\n".join(json.dumps({
            "type": "assistant", "sessionId": "chat", "cwd": str(self.repo), "gitBranch": "feature/x",
            "timestamp": f"2026-10-{1 + minute // 1440:02}T{minute // 60 % 24:02}:{minute % 60:02}:00Z",
            "message": {"id": f"{name}-{minute}", "model": "claude-opus-5-6", "usage": {
                "input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": read,
                "cache_creation_input_tokens": write, "cache_creation": {"ephemeral_1h_input_tokens": write}}},
        } | fields) for minute, read, write in calls) + "\n")
        return path

    def report(self, *args):
        return subprocess.run(
            ["python3", str(SCRIPT), *args], env=os.environ | {"XDG_STATE_HOME": str(self.root / "xdg"), "TZ": "UTC"},
            text=True, capture_output=True, check=True, cwd=self.repo).stdout

    def test_why_shows_long_chats_subagents_and_expired_caches(self):
        self.repo = self.root / "repo"
        init_repo(self.repo)
        main = self.claude_session("main", [
            (720, 0, 200000),      # the first call stores the chat
            (770, 200000, 0),      # 50 minutes: still cached
            (840, 0, 200000),      # 70 minutes: stored again
            (910, 0, 20000)])      # 70 minutes, but the chat was compacted
        agent = self.claude_session("agent", [(845, 0, 50000)], agentId="a1", isSidechain=True)
        with Store(self.root / "xdg/burnlog/burnlog.sqlite3") as store:
            collect_claude(store, [main, agent])
            self.assertEqual("feature/x", store.sessions()[0]["branch"])
        why = self.report("why")
        # 470k written at $8 and 200k read at $0.20 per million
        self.assertRegex(why, r"Storing the chat in the cache +≈\$3\.76 +99%")
        self.assertRegex(why, r"beyond 100k tokens +≈\$0\.02")  # 100k of 200k * 0.20
        self.assertRegex(why, r"Subagents +≈\$0\.40")
        self.assertRegex(why, r"in a pause \(1x\) +≈\$1\.56")  # 200k * (8 - 0.20)
        self.assertNotIn("known", why)
        self.assertNotIn("Not broken down", why)
        project = self.report("current")
        self.assertRegex(project, r"2026-10-01 15:10 +claude +claude-opus-5-6 +feature/x +670\.0k +≈\$3\.80")
        self.assertIn("SPENT ON", project)

    def test_hours_skip_breaks_and_agent_hours_add_up_every_agent(self):
        self.repo = self.root / "repo"
        init_repo(self.repo)
        # An hour of work, a six-minute break and another hour; two subagents work along for half an hour each.
        main = self.claude_session("main", [(m, 1, 0) for m in (*range(0, 61, 5), *range(66, 127, 5))])
        agents = [self.claude_session(name, [(m, 1, 0) for m in range(0, 31, 3)], agentId=name) for name in ("a", "b")]
        # One call four minutes after the main agent's last: nothing shows that anyone worked in between.
        agents.append(self.claude_session("c", [(130, 1, 0)], agentId="c"))
        with Store(self.root / "xdg/burnlog/burnlog.sqlite3") as store:
            collect_claude(store, [main, *agents])
        page = self.report("current")
        self.assertRegex(page, r"COST +HOURS +AGENT HOURS\nrepo .* 2\.0 +3\.0\n")
        self.assertRegex(page, r"2026-10-01 02:10 .* 2\.0\n")
        self.assertRegex(self.report("projects", "--all-projects"), r"repo .* 2\.0 +3\.0\n")
        row = next(csv.DictReader(self.report("export").splitlines()))
        self.assertEqual(("2.0", "3.0"), (row["hours"], row["agent_hours"]))

    def test_export_has_one_row_per_month_and_project(self):
        self.repo = self.root / "my,repo"
        init_repo(self.repo)
        with Store(self.root / "xdg/burnlog/burnlog.sqlite3") as store:
            collect_claude(store, self.claude_session("main", [(0, 0, 1000000), (30 * 1440, 0, 500000)]))
            store.save_session("codex", "lost", None, None, None, None, None, [{
                "evidence_id": "x", "timestamp": "2026-11-02T00:00:00Z", "total_tokens": 7,
                "cost_provenance": "unavailable"}], [])
        rows = list(csv.DictReader(self.report("export").splitlines()))
        self.assertEqual([("2026-10", "my,repo", "1500000", "12.00", "0"), ("2026-11", "(no project)", "7", "", "7")],
                         [(r["month"], r["project"], r["total_tokens"], r["cost_usd"], r["tokens_without_price"]) for r in rows])
        self.assertEqual(str(self.repo.resolve()), rows[0]["repository"])
        self.assertEqual(("0.0", "0.0"), (rows[0]["hours"], rows[0]["agent_hours"]))
        self.assertIn(";12,00;0;0,0;0,0", self.report("export", "--decimal-comma"))
        self.assertIn("\t12.00\t0", self.report("export", "--tabs"))

    def test_dialog_report_adds_up_and_fills_empty_months(self):
        self.repo = self.root / "repo"
        init_repo(self.repo)
        with Store(self.root / "xdg/burnlog/burnlog.sqlite3") as store:
            collect_claude(store, self.claude_session("main", [(0, 0, 1000000)]))
            store.save_session("codex", "lost", None, None, None, None, None, [{
                "evidence_id": "x", "timestamp": "2026-12-02T00:00:00Z", "model": "m", "total_tokens": 7,
                "cost_provenance": "unavailable"}], [])
        everything = json.loads(self.report("report", "--all"))
        total = everything["total"]
        self.assertEqual(("≈$8.00", True, "7"), (total["cost"], total["partial"], total["unpriced_tokens"]))
        self.assertEqual("1 Oct to 2 Dec 2026", everything["dates"])
        self.assertEqual([("Oct", 1, "1.0M"), ("Nov", 0, ""), ("Dec", 0, "7")],
                         [(c["label"], c["size"], c["tokens"]) for c in everything["columns"]])
        self.assertEqual([("repo", 1), ("No project", 0)], [(p["name"], p["share"]) for p in everything["projects"]])
        self.assertIsNone(everything["projects"][1]["id"])
        self.assertEqual(["claude-opus-5-6", "m"], [m["name"] for m in everything["models"]])
        project = json.loads(self.report("report", "--project", everything["projects"][0]["id"]))
        self.assertEqual("repo", project["name"])
        self.assertEqual([("feature/x", "1 Oct, 00:00", "≈$8.00")], [(s["name"], s["last_used"], s["cost"]) for s in project["sessions"]])
        self.assertEqual(project, json.loads(self.report("report", "--current")))
        self.assertIsNone(json.loads(self.report("report", "--all", "--daily"))["total"])

    def test_a_session_opens_as_a_timeline_with_its_title(self):
        self.repo = self.root / "my repo"
        init_repo(self.repo)
        # Two calls, 70 minutes until the cache has expired, one more, and a subagent that works on without a pause.
        main = self.claude_session("chat", [(0, 0, 200000), (4, 200000, 0), (74, 0, 200000)])
        agent = self.claude_session("agent", [(78, 0, 50000)], agentId="a1")
        with main.open("a") as file:
            file.write('{"type":"ai-title","aiTitle":"Old","sessionId":"chat"}\n{"type":"ai-title","aiTitle":"Fix the door","sessionId":"chat"}\n')
        with Store(self.root / "xdg/burnlog/burnlog.sqlite3") as store:
            collect_claude(store, [main, agent])
            self.assertNotIn("Fix the door", "\n".join(store.db.iterdump()))
        report = json.loads(self.report("report", "--session", "claude:chat"))
        self.assertEqual(("Fix the door", False), (report["name"], report["project"]))
        self.assertEqual({"agent": "claude", "branch": "feature/x",
                          "resume": f"cd '{self.repo.resolve()}' && claude --resume chat"}, report["session"])
        self.assertEqual([("1 Oct, 00:00", "", "4 min", "2", "200.0k", "≈$1.64", ""),
                          ("1 Oct, 01:14", "1.2 h", "4 min", "2", "200.0k", "≈$2.00", "≈$1.56")],
                         [tuple(s[k] for k in ("name", "pause", "worked", "calls", "chat", "cost", "expired")) for s in report["stretches"]])
        self.assertEqual(("call", 4, 1), (report["by"], len(report["columns"]), max(c["size"] for c in report["columns"])))
        listed = json.loads(self.report("report", "--current"))["sessions"][0]
        self.assertEqual(("claude:chat", "Fix the door"), (listed["id"], listed["name"]))
        main.unlink()  # Claude Code deletes it after a month
        report = json.loads(self.report("report", "--session", "claude:chat"))
        self.assertEqual(("Untitled session", "", 2), (report["name"], report["session"]["resume"], len(report["stretches"])))
        with self.assertRaises(subprocess.CalledProcessError):
            self.report("report", "--session", "nothing")

    def test_skills_count_uses_and_the_cost_of_their_work(self):
        self.repo = self.root / "repo"
        init_repo(self.repo)
        path = self.claude_session("main", [(0, 0, 1000000)])
        worked = self.claude_session("skill", [(1, 0, 500000)], attributionSkill="plugin:seo").read_text()
        at = "2026-10-01T00:00:30Z"
        call = lambda n, skill: {"type": "tool_use", "id": f"t{n}", "name": "Skill", "input": {"skill": skill}}
        extra = [
            {"type": "assistant", "sessionId": "chat", "timestamp": at, "message": {"id": "calls", "content": [
                call(1, "plugin:dataviz"), call(2, "seo"), call(3, "missing")]}},
            {"type": "user", "timestamp": at, "message": {"content": [
                {"type": "tool_result", "tool_use_id": "t3", "is_error": True}]}},
            {"type": "user", "uuid": "u1", "timestamp": at, "sourceToolUseID": "t2", "invokedSkill": {"name": "seo"}},
            {"type": "user", "uuid": "u2", "timestamp": at, "invokedSkill": {"name": "seo"}, "message": {"content": "typed"}}]
        path.write_text(path.read_text() + "".join(json.dumps(row) + "\n" for row in extra) + worked)
        copy = self.root / "resumed.jsonl"
        copy.write_text(path.read_text().replace('"chat"', '"resumed"'))
        with Store(self.root / "xdg/burnlog/burnlog.sqlite3") as store:
            collect_claude(store, [path, copy])
        report = json.loads(self.report("report", "--current"))
        self.assertEqual([("seo", "2", "≈$4.00", 1 / 3), ("dataviz", "1", "?", 0)],
                         [(s["name"], s["uses"], s["cost"], s["share"])
                          for s in report["skills"]])
        self.assertEqual([("seo", "2", 2 / 3), ("dataviz", "1", 1 / 3)],
                         [(s["name"], s["uses"], s["share"]) for s in report["top_skills"]])
        self.assertRegex(self.report("current"), r"SKILL +USES +TOTAL +COST\nseo +2 +500\.0k +≈\$4\.00\ndataviz +1 +\? +\?\n")
        self.assertEqual([], json.loads(self.report("report", "--current", "--daily")).get("skills", []))

    def test_skills_of_the_other_agents_are_the_skill_files_they_read(self):
        self.repo = self.root / "repo"
        init_repo(self.repo)
        at = "2026-10-01T00:00:00Z"

        def write(path, rows):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("".join(json.dumps({"timestamp": at} | row) + "\n" for row in rows))
            return path

        def skills(agent):
            usage = store.db.execute("SELECT skill FROM usage_records WHERE agent=? ORDER BY evidence_id", (agent,))
            uses = store.db.execute("SELECT skill FROM skill_uses WHERE agent=? ORDER BY rowid", (agent,))
            return [row[0] for row in uses], [row[0] for row in usage]

        message = lambda n, role, **more: {"type": "message", "id": f"m{n}", "message": {"role": role, **more}}
        read = lambda n, path, name="read": {"type": "toolCall", "id": f"c{n}", "name": name, "arguments": {"path": path}}
        pi = write(self.root / "pi.jsonl", [
            {"type": "session", "id": "s", "version": 3, "cwd": str(self.repo)},
            message(1, "user", content="go"),
            message(2, "assistant", content=[read(1, "/x/seo/SKILL.md"), read(2, "/x/gone/SKILL.md"),
                                             read(3, "/x/edited/SKILL.md", "edit")]),
            message(3, "toolResult", toolCallId="c1", isError=False),
            message(4, "toolResult", toolCallId="c2", isError=True),
            message(5, "toolResult", toolCallId="c3", isError=False),
            message(6, "assistant", content=[read(4, "/x/seo/SKILL.md")]),
            message(7, "toolResult", toolCallId="c4", isError=False, nestedCalls={"calls": [
                {"id": "n1", "name": "read", "status": "ok", "arguments": {"path": "/x/herdr/SKILL.md"}}]}),
            message(8, "assistant"),
            message(90, "user", content=[{"type": "text", "text": '<skill name="typed" location="/x">'}]),
            message(91, "assistant")])
        command = lambda n, text, code=0: {"type": "event_msg", "payload": {"type": "item_completed", "item": {
            "type": "CommandExecution", "id": f"e{n}", "command": ["bash", "-lc", text], "exit_code": code}}}
        used = lambda n: {"type": "token_usage_record", "payload": {"response_id": f"r{n}", "usage": {"total_tokens": 1}}}
        started = {"type": "event_msg", "payload": {"type": "task_started"}}
        codex = write(self.root / "codex.jsonl", [
            {"type": "session_meta", "payload": {"id": "s", "cwd": str(self.repo)}}, started, used(1),
            command(1, "pwd; cat a/one/SKILL.md 2>/dev/null; sed -n '1,9p' a/two/SKILL.md"), used(2),
            command(2, "rg x b/no/SKILL.md; cat > b/no/SKILL.md; git diff b/no/SKILL.md"), command(3, "cat b/no/SKILL.md", 1),
            started, used(3), command(4, "cat a/three/SKILL.md"), used(4)])
        step = lambda n, *calls: {"type": "PLANNER_RESPONSE", "step_index": n, "created_at": at, "tool_calls": [
            {"name": name, "args": {"Path": f'"/x/{skill}/SKILL.md"'}} for name, skill in calls]}
        antigravity = write(self.root / "agy/brain/talk/.system_generated/logs/transcript.jsonl", [
            {"type": "USER_INPUT"}, step(1, ("read_file", "seo"), ("write_file", "no")), {"type": "GENERIC", "status": "DONE"},
            step(2, ("read_file", "no")), {"type": "GENERIC", "status": "ERROR"}, {"type": "USER_INPUT"}, step(3)])
        with Store(self.database) as store:
            collect_pi(store, pi)
            collect_codex(store, codex)
            collect_antigravity(store, antigravity)
            self.assertEqual((["seo", "herdr", "typed"], [None, "seo", "herdr", "typed"]), skills("pi"))
            self.assertEqual((["one", "two", "three"], [None, "two", None, "three"]), skills("codex"))
            self.assertEqual((["seo"], [None, "seo", None]), skills("antigravity"))

    def test_database_of_the_first_release_is_upgraded(self):
        self.repo = self.root / "repo"
        init_repo(self.repo)
        with Store(self.database) as store:
            collect_claude(store, self.claude_session("main", [(0, 0, 1000)]))
            with store.db:  # as an older version left it, priced with the exact cache writes
                store.db.execute("UPDATE usage_records SET cost_input=NULL, cost_output=NULL, cost_cache_write=NULL")
                for table, column in (("usage_records", "thread"), ("usage_records", "cache_write_1h_tokens"),
                                      ("usage_records", "skill"), ("sessions", "branch")):
                    store.db.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
        with Store(self.database) as store:
            collect_claude(store, [])  # the transcript is gone
            row = store.usage("claude", "chat")[0]
            self.assertAlmostEqual(0.008, row["cost_total"])
            self.assertAlmostEqual(0.008, row["cost_cache_write"])

    def test_antigravity_conversations_are_collected(self):
        self.repo = self.root / "my repo"
        init_repo(self.repo)
        root = self.root / "antigravity-cli"
        log = root / "brain/conversation-1/.system_generated/logs/transcript.jsonl"
        log.parent.mkdir(parents=True)
        step = {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-01-05T00:00:00Z",
                "model": "gemini-model", "input_tokens": 10, "cache_read_tokens": 50, "output_tokens": 3}
        log.write_text("\n".join(map(json.dumps, [{"step_index": 0, "type": "USER_INPUT"}, step])) + "\n")
        with Store(self.database) as store:
            self.assertEqual(1, collect_antigravity(store, log)["unattributed"])
            db = sqlite3.connect(root / "conversation_summaries.db")
            db.execute("CREATE TABLE conversation_summaries (conversation_id TEXT, workspace_uris TEXT, parent_conversation_id TEXT)")
            db.execute("INSERT INTO conversation_summaries VALUES (?, ?, 'parent')",
                       ("conversation-1", json.dumps([self.repo.as_uri()])))
            db.commit()
            db.close()
            result = collect_antigravity(store, log)
            self.assertEqual((0, 1), (result["unattributed"], result["usage_changed"]))  # now known as a subagent
            self.assertIsNotNone(store.sessions()[0]["project_id"])
            self.assertEqual("conversation-1", store.usage("antigravity", "conversation-1")[0]["thread"])
            self.assertEqual(63, store.usage("antigravity", "conversation-1")[0]["total_tokens"])

    def test_opencode_sessions_are_collected(self):
        self.repo = self.root / "repo"
        init_repo(self.repo)
        path = self.root / "opencode.db"
        db = sqlite3.connect(path)
        db.executescript("""
            CREATE TABLE session_v2 (id TEXT, parent_id TEXT, fork_session_id TEXT, directory TEXT, version TEXT, time_created INTEGER);
            CREATE TABLE session_message (id TEXT, session_id TEXT, type TEXT, seq INTEGER, time_created INTEGER, time_updated INTEGER, data TEXT);
            CREATE TABLE session_part (message_id TEXT, session_id TEXT, ordinal INTEGER, type TEXT, data TEXT);""")
        start = 1790000000000

        def session(name, minute, parent=None, fork=None):
            db.execute("INSERT INTO session_v2 VALUES (?, ?, ?, ?, '2.6.7', ?)",
                       (name, parent, fork, str(self.repo), start + minute * 60000))

        def message(name, session, seq, minute, model=None, cost=0, **data):
            if model:
                data |= {"model": {"id": model, "providerID": "p"}, "cost": cost, "content": data.get("content", []),
                         "tokens": {"input": 400000, "output": 30000, "reasoning": 20000, "cache": {"read": 600000, "write": 0}}}
            at = start + minute * 60000
            db.execute("INSERT INTO session_message VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (name, session, "assistant" if model else "user", seq, at, at, json.dumps(data)))

        def skill(name):
            return {"type": "tool", "id": f"call-{name}", "name": "skill",
                    "state": {"status": "completed", "input": {"id": name}, "metadata": {"name": name}}}

        session("root", 0)
        message("m1", "root", 1, 0, text="secret prompt")
        message("m2", "root", 2, 1, "gpt-6.1-sol", 2.72)
        db.execute("INSERT INTO session_part VALUES ('m2', 'root', 0, 'tool', ?)", (json.dumps(skill("demo")),))
        message("m3", "root", 3, 2, "unlisted", 1.5, content=[skill("inline")])
        message("m4", "root", 4, 3, "unlisted")
        session("child", 2, parent="root")
        message("c1", "child", 1, 2, "vendor/gemini-4-neon")
        session("fork", 10, fork="root")
        message("f2", "fork", 2, 1, "gpt-6.1-sol", 2.72)
        message("f3", "fork", 3, 11, "gpt-6.1-sol", 2.72)
        db.commit()
        with Store(self.root / "xdg/burnlog/burnlog.sqlite3") as store:
            self.assertEqual({"files": 1, "sessions": 3, "usage_changed": 5, "incomplete": 0, "unattributed": 0}, collect_opencode(store, path))
            self.assertEqual(0, collect_opencode(store, path)["sessions"])
            message("m5", "root", 5, 4, "gpt-6.1-sol", 2.72)
            db.commit()
            self.assertEqual(1, collect_opencode(store, path)["usage_changed"])
            self.assertEqual(["fork", "root"], sorted(s["session_id"] for s in store.sessions()))
            usage = {row["evidence_id"][8:]: row for row in store.usage("opencode", "root")}
            first = usage["m2"]
            self.assertEqual((50000, 1050000, "recorded", ""), (
                first["output_tokens"], first["total_tokens"], first["cost_provenance"], first["thread"]))
            # The recorded total, split like the list price of a prompt over 272k tokens: 1.6 + 0.75 + 0.12
            self.assertAlmostEqual(2.72, first["cost_total"])
            self.assertAlmostEqual(2.72 * 1.6 / 2.47, first["cost_input"])
            self.assertEqual((1.5, None), (usage["m3"]["cost_total"], usage["m3"]["cost_input"]))
            self.assertEqual((None, "unavailable"), (usage["m4"]["cost_total"], usage["m4"]["cost_provenance"]))
            self.assertEqual((None, "demo", "inline"), tuple(usage[m]["skill"] for m in ("m2", "m3", "m4")))
            self.assertEqual(("child", "estimated"), (usage["c1"]["thread"], usage["c1"]["cost_provenance"]))
            self.assertAlmostEqual(0.4 * 3 + 0.05 * 15 + 0.6 * 0.15, usage["c1"]["cost_total"])
            self.assertEqual(["message:f3"], [row["evidence_id"] for row in store.usage("opencode", "fork")])
            self.assertNotIn("secret prompt", "\n".join(store.db.iterdump()))
            old = self.root / "old.db"
            sqlite3.connect(old).close()
            self.assertEqual(1, collect_opencode(store, old)["incomplete"])
        db.close()
        self.assertRegex(self.report("why"), r"Subagents +≈\$2\.04")

    def test_causes_are_found_for_every_agent(self):
        self.repo = self.root / "repo"
        init_repo(self.repo)
        # Codex counts the cached 200k as input too; after ten minutes everything is sent again.
        rows = [{"type": "session_meta", "payload": {"id": "sub", "session_id": "root", "cwd": str(self.repo)}},
                {"type": "turn_context", "payload": {"turn_id": "t", "model": "gpt-6.1-sol"}}]
        rows += [{"type": "token_usage_record", "timestamp": f"2026-10-01T00:{minute}:00Z", "payload": {
            "turn_id": "t", "response_id": f"r{minute}", "usage": {
                "input_tokens": 200000, "cached_input_tokens": cached, "output_tokens": 0, "total_tokens": 200000}}}
            for minute, cached in ((10, 200000), (20, 0))]
        codex = self.root / "codex.jsonl"
        codex.write_text("\n".join(map(json.dumps, rows)) + "\n")
        # A model without a list price: its own recorded prices tell what the cache would have cost.
        header = {"type": "session", "id": "child", "timestamp": "2026-10-01T00:00:00Z", "cwd": str(self.repo), "parentSession": "x"}
        rows = [header] + [{"type": "message", "id": f"m{minute}", "timestamp": f"2026-10-01T00:{minute}:00Z", "message": {
            "role": "assistant", "model": "other", "usage": {"input": given, "output": 0, "cacheRead": read, "cacheWrite": 0,
                "totalTokens": given + read, "cost": {"input": given * 1e-5, "output": 0, "cacheRead": read * 1e-6,
                                                       "cacheWrite": 0, "total": given * 1e-5 + read * 1e-6}}}}
            for minute, given, read in ((10, 0, 100000), (20, 100000, 0))]
        pi, fork = self.root / "pi.jsonl", self.root / "fork.jsonl"
        pi.write_text("\n".join(map(json.dumps, rows)) + "\n")
        fork.write_text("\n".join(map(json.dumps, [header | {"id": "fork", "timestamp": "2026-10-01T00:30:00Z"}, *rows[1:],
                                              rows[2] | {"id": "own", "timestamp": "2026-10-01T00:31:00Z"}])) + "\n")
        with Store(self.root / "xdg/burnlog/burnlog.sqlite3") as store:
            collect_codex(store, codex)
            self.assertEqual("sub", store.usage("codex", "root")[0]["thread"])
            why = self.report("why")
            # 100k * 0.10 reread; 200k * (2 - 0.10) sent again
            self.assertRegex(why, r"beyond 100k tokens +≈\$0\.01")
            self.assertRegex(why, r"Subagents +≈\$0\.42 +100%")
            self.assertRegex(why, r"in a pause \(1x\) +≈\$0\.38")
            collect_pi(store, pi)
            self.assertEqual({"child"}, {row["thread"] for row in store.usage("pi", "child")})
            self.assertRegex(self.report("why"), r"in a pause \(2x\) +≈\$1\.28")  # and 100k * (10 - 1)
            collect_pi(store, fork)
            usage = store.db.execute("SELECT session_id, thread FROM usage_records WHERE agent='pi'").fetchall()
            self.assertIn(("fork", ""), [tuple(row) for row in usage])

    def test_open_projects_follow_local_herdr_terminals(self):
        opened, closed, remote = (self.root / name for name in ("opened", "closed", "remote"))
        for repo in (opened, closed, remote):
            init_repo(repo)
        state = self.root / "state"
        with Store(state / "burnlog" / "burnlog.sqlite3") as store:
            for repo in (opened, closed, remote):
                store.resolve_project(repo)
        fake = self.root / "bin" / "hc"
        fake.parent.mkdir()
        listing = json.dumps({"terminals": [
            {"address": "t1", "cwd": str(opened)},
            {"address": "box/t2", "cwd": str(remote)},
            {"address": "t3", "cwd": str(self.root / "deleted")},
        ]})
        fake.write_text(f"#!/bin/sh\n[ \"$1\" = ls ] && echo '{listing}'\n")
        fake.chmod(0o755)
        env = {k: v for k, v in os.environ.items() if k != "HC_TERMINAL_ID"}
        env |= {"XDG_STATE_HOME": str(state), "PATH": f"{fake.parent}:{env['PATH']}"}

        def report(*args, **extra):
            return subprocess.run(["python3", str(SCRIPT), "projects", *args], env=env | extra,
                                  text=True, capture_output=True, check=True).stdout
        for output in (report("--open-projects"), report(HC_TERMINAL_ID="t1")):
            self.assertIn("opened", output)
            self.assertNotIn("closed", output)
            self.assertNotIn("remote", output)
        self.assertIn("closed", report())  # outside Herdr: everything
        self.assertIn("closed", report("--all-projects", HC_TERMINAL_ID="t1"))
        fake.write_text("#!/bin/sh\nexit 1\n")
        self.assertIn("closed", report("--open-projects"))

    def test_session_keeps_its_project_when_its_folder_joins_another_repository(self):
        folder = self.root / "parent" / "skills"
        folder.mkdir(parents=True)
        path = self.root / "pi.jsonl"
        path.write_text((Path(__file__).parent / "fixtures" / "pi.jsonl").read_text().replace(
            "/workspace/example", str(folder)), encoding="utf-8")
        with Store(self.database) as store:
            collect_pi(store, path)
            before = store.sessions()[0]["project_id"]
            git(self.root / "parent", "init", "-q")
            os.utime(path, (1, 1))  # a changed file is read again
            self.assertEqual(1, collect_pi(store, path)["sessions"])
            self.assertEqual(before, store.sessions()[0]["project_id"])

    def test_state_path_ignores_other_herdr_plugins(self):
        env = {"HERDR_PLUGIN_STATE_DIR": str(self.root / "other"), "XDG_STATE_HOME": str(self.root / "xdg")}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(self.root / "xdg" / "burnlog" / "burnlog.sqlite3", default_database_path())


if __name__ == "__main__":
    unittest.main()
