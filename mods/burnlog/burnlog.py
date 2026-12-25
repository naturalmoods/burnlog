"""Minimal project identity, usage adapters, and durable SQLite storage for BurnLog."""

from __future__ import annotations

import argparse
import csv
import json
import mmap
import os
import re
import shlex
import sqlite3
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote, urlsplit


class IdentityConflict(ValueError):
    """Raised when evidence would combine distinct authoritative repositories."""


class RecordConflict(ValueError):
    """Raised when an immutable record key is reused with different data."""


def default_database_path() -> Path:
    base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    return base.expanduser() / "burnlog" / "burnlog.sqlite3"


def normalize_remote(remote: str, base: Path | None = None) -> str:
    """Normalize common Git URL forms without contacting the remote."""
    remote = remote.strip()
    scp = re.fullmatch(r"(?:[^@/]+@)?([^:/]+):(.+)", remote)
    if scp and "://" not in remote and not re.match(r"^[A-Za-z]:[\\/]", remote):
        host, path = scp.groups()
        value = f"{host.lower()}/{path.lstrip('/')}"
    elif "://" in remote:
        parsed = urlsplit(remote)
        if parsed.scheme == "file":
            value = "file:" + str(Path(unquote(parsed.path)).resolve())
        else:
            host = (parsed.hostname or "").lower()
            if parsed.port:
                host += f":{parsed.port}"
            value = f"{host}/{unquote(parsed.path).lstrip('/')}"
    else:
        path = Path(remote).expanduser()
        if not path.is_absolute() and base:
            path = base / path
        value = "file:" + str(path.resolve())
    value = value.rstrip("/")
    if not value.startswith("file:") and value.endswith(".git"):
        value = value[:-4]
    if value.lower().startswith("github.com/"):
        value = value.lower()
    return value


def _git(path: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(path), *args],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
    except (FileNotFoundError, subprocess.CalledProcessError):
        return None
    return result.stdout.strip() or None


def _repository_evidence(path: Path) -> dict:
    path = path.expanduser().resolve()
    if path.is_file():
        path = path.parent
    root_text = _git(path, "rev-parse", "--show-toplevel")
    if not root_text:
        return {"location": str(path), "root": None, "common": None, "remotes": [], "marker": None}

    root = Path(root_text).resolve()
    common_text = _git(path, "rev-parse", "--git-common-dir")
    common = None
    if common_text:
        candidate = Path(common_text)
        common = str((candidate if candidate.is_absolute() else path / candidate).resolve())

    remotes = []
    config = _git(path, "config", "--get-regexp", r"^remote\..*\.url$") or ""
    for line in config.splitlines():
        key, separator, url = line.partition(" ")
        if separator:
            name = key[len("remote.") : -len(".url")]
            remotes.append((name, normalize_remote(url, root)))
    remotes.sort(key=lambda item: (item[0] != "origin", item[0], item[1]))

    marker = None
    for marker_path in (Path(common) / "burnlog-project-id" if common else None, root / ".burnlog-project-id"):
        if marker_path and marker_path.is_file():
            value = marker_path.read_text(encoding="utf-8").strip()
            if value and len(value) <= 256:
                marker = value
                break

    return {
        "location": str(root),
        "root": str(root),
        "common": common,
        "remotes": remotes,
        "marker": marker,
    }


class Store:
    def __init__(self, path: str | os.PathLike | None = None):
        self.path = Path(path) if path else default_database_path()
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(self.path)
        os.chmod(self.path, 0o600)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.source_projects: dict[str, tuple[str | None, str | None]] = {}
        self._create()

    def _create(self) -> None:
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                github_id TEXT UNIQUE,
                identity_kind TEXT NOT NULL,
                identity_value TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS aliases (
                kind TEXT NOT NULL,
                value TEXT NOT NULL,
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                PRIMARY KEY (kind, value)
            );
            CREATE TABLE IF NOT EXISTS locations (
                path TEXT PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                last_seen TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS records (
                id INTEGER PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                source TEXT NOT NULL,
                external_id TEXT NOT NULL,
                payload TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (source, external_id)
            );
            CREATE TABLE IF NOT EXISTS sessions (
                agent TEXT NOT NULL,
                session_id TEXT NOT NULL,
                project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
                cwd TEXT,
                source_version TEXT,
                started_at TEXT,
                updated_at TEXT,
                PRIMARY KEY (agent, session_id)
            );
            CREATE TABLE IF NOT EXISTS usage_records (
                agent TEXT NOT NULL,
                session_id TEXT NOT NULL,
                evidence_id TEXT NOT NULL,
                provider TEXT,
                model TEXT,
                timestamp TEXT,
                input_tokens INTEGER,
                output_tokens INTEGER,
                cache_read_tokens INTEGER,
                cache_write_tokens INTEGER,
                total_tokens INTEGER,
                cost_input REAL,
                cost_output REAL,
                cost_cache_read REAL,
                cost_cache_write REAL,
                cost_total REAL,
                cost_provenance TEXT NOT NULL CHECK(cost_provenance IN ('recorded','estimated','unavailable')),
                PRIMARY KEY (agent, session_id, evidence_id),
                FOREIGN KEY (agent, session_id) REFERENCES sessions(agent, session_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS usage_evidence ON usage_records(agent, evidence_id);
            CREATE TABLE IF NOT EXISTS read_files (
                path TEXT PRIMARY KEY,
                stamp TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS model_events (
                agent TEXT NOT NULL,
                session_id TEXT NOT NULL,
                evidence_id TEXT NOT NULL,
                provider TEXT,
                model TEXT NOT NULL,
                timestamp TEXT,
                PRIMARY KEY (agent, session_id, evidence_id),
                FOREIGN KEY (agent, session_id) REFERENCES sessions(agent, session_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS skill_uses (
                agent TEXT NOT NULL,
                evidence_id TEXT NOT NULL,
                session_id TEXT NOT NULL,
                skill TEXT NOT NULL,
                timestamp TEXT,
                PRIMARY KEY (agent, evidence_id),  -- without the session: a resumed one copies the uses
                FOREIGN KEY (agent, session_id) REFERENCES sessions(agent, session_id) ON DELETE CASCADE
            );
            """
        )

        # Columns newer than the first release. A NULL thread means it isn't known.
        for table, column in (("usage_records", "thread TEXT"), ("usage_records", "cache_write_1h_tokens INTEGER"),
                              ("usage_records", "skill TEXT"), ("sessions", "branch TEXT")):
            if column.split()[0] not in {row["name"] for row in self.db.execute(f"PRAGMA table_info({table})")}:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column}")

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *_args) -> None:
        self.close()

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def _new_project(self, kind: str, value: str, github_id: str | None = None) -> str:
        project_id = str(uuid.uuid4())
        self.db.execute(
            "INSERT INTO projects VALUES (?, ?, ?, ?, ?)",
            (project_id, github_id, kind, value, self._now()),
        )
        return project_id

    def _alias_project(self, kind: str, value: str) -> str | None:
        row = self.db.execute(
            "SELECT project_id FROM aliases WHERE kind = ? AND value = ?", (kind, value)
        ).fetchone()
        return row[0] if row else None

    def _bind_alias(self, project_id: str, kind: str, value: str) -> None:
        existing = self._alias_project(kind, value)
        if existing and existing != project_id:
            raise IdentityConflict(f"{kind} alias already belongs to another project")
        self.db.execute(
            "INSERT OR IGNORE INTO aliases(kind, value, project_id) VALUES (?, ?, ?)",
            (kind, value, project_id),
        )

    def _github_id(self, project_id: str) -> str | None:
        row = self.db.execute("SELECT github_id FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not row:
            raise KeyError(project_id)
        return row[0]

    def _merge(self, source_id: str, target_id: str) -> None:
        if source_id == target_id:
            return
        source_github = self._github_id(source_id)
        target_github = self._github_id(target_id)
        if source_github and target_github and source_github != target_github:
            raise IdentityConflict("cannot merge projects with different GitHub repository IDs")
        self.db.execute("UPDATE aliases SET project_id = ? WHERE project_id = ?", (target_id, source_id))
        self.db.execute("UPDATE locations SET project_id = ? WHERE project_id = ?", (target_id, source_id))
        self.db.execute("UPDATE records SET project_id = ? WHERE project_id = ?", (target_id, source_id))
        self.db.execute("UPDATE sessions SET project_id = ? WHERE project_id = ?", (target_id, source_id))
        if source_github and not target_github:
            self.db.execute("UPDATE projects SET github_id = ? WHERE id = ?", (source_github, target_id))
        self.db.execute("DELETE FROM projects WHERE id = ?", (source_id,))

    def reconcile(self, project_id: str, github_id: str | int) -> str:
        """Attach verified GitHub identity, merging only provisional history."""
        github_id = str(github_id).strip()
        if not github_id:
            raise ValueError("github_id must be a non-empty verified repository ID")
        with self.db:
            current = self._github_id(project_id)
            if current and current != github_id:
                raise IdentityConflict("project already has a different GitHub repository ID")
            row = self.db.execute("SELECT id FROM projects WHERE github_id = ?", (github_id,)).fetchone()
            target = row[0] if row else project_id
            if target != project_id:
                self._merge(project_id, target)
            else:
                self.db.execute("UPDATE projects SET github_id = ? WHERE id = ?", (github_id, target))
            self._bind_alias(target, "github-id", github_id)
            return target

    def resolve_project(self, path: str | os.PathLike, github_id: str | int | None = None) -> str:
        """Resolve a path using only local Git evidence and optional verified GitHub ID."""
        evidence = _repository_evidence(Path(path))
        remote_values = [value for _name, value in evidence["remotes"][:1]]
        ordered_aliases = [("git-remote", value) for value in remote_values]
        if evidence["marker"]:
            ordered_aliases.append(("local-marker", evidence["marker"]))
        if evidence["common"]:
            ordered_aliases.append(("git-common-dir", evidence["common"]))
        ordered_aliases.append(("git-root" if evidence["root"] else "cwd", evidence["location"]))

        with self.db:
            known = []
            for kind, value in ordered_aliases:
                project = self._alias_project(kind, value)
                if project and project not in known:
                    known.append(project)
            location_row = self.db.execute(
                "SELECT project_id FROM locations WHERE path = ?", (evidence["location"],)
            ).fetchone()
            if location_row and location_row[0] not in known:
                known.append(location_row[0])

            # A reused checkout path is not evidence that a new remote is the old repo.
            if github_id is None and remote_values:
                for candidate in known:
                    stored_remotes = {
                        row[0] for row in self.db.execute(
                            "SELECT value FROM aliases WHERE kind = 'git-remote' AND project_id = ?",
                            (candidate,),
                        )
                    }
                    if stored_remotes and remote_values[0] not in stored_remotes:
                        raise IdentityConflict("changed primary remote requires verified reconciliation")

            if github_id is not None:
                github_id = str(github_id).strip()
                if not github_id:
                    raise ValueError("github_id must be a non-empty verified repository ID")
                row = self.db.execute("SELECT id FROM projects WHERE github_id = ?", (github_id,)).fetchone()
                project_id = row[0] if row else (known[0] if known else None)
                if project_id is None:
                    project_id = self._new_project("github-id", github_id, github_id)
                for candidate in known:
                    candidate_github = self._github_id(candidate)
                    if candidate_github and candidate_github != github_id:
                        raise IdentityConflict("local evidence conflicts with the supplied GitHub repository ID")
                if not self._github_id(project_id):
                    self.db.execute("UPDATE projects SET github_id = ? WHERE id = ?", (github_id, project_id))
                for candidate in known:
                    self._merge(candidate, project_id)
                self._bind_alias(project_id, "github-id", github_id)
            else:
                authoritative = {self._github_id(candidate) for candidate in known if self._github_id(candidate)}
                if len(authoritative) > 1 or len(known) > 1:
                    raise IdentityConflict("repository evidence points to different stored projects")
                project_id = known[0] if known else None
                if project_id is None:
                    if remote_values:
                        kind, value = "git-remote", remote_values[0]
                    elif evidence["marker"]:
                        kind, value = "local-marker", evidence["marker"]
                    else:
                        kind, value = ("git-root" if evidence["root"] else "cwd", evidence["location"])
                    project_id = self._new_project(kind, value)

            # Bind only the primary remote: secondary remotes may be unrelated upstream forks.
            if remote_values:
                self._bind_alias(project_id, "git-remote", remote_values[0])
            if evidence["marker"]:
                self._bind_alias(project_id, "local-marker", evidence["marker"])
            if evidence["common"]:
                self._bind_alias(project_id, "git-common-dir", evidence["common"])
            if not remote_values and not evidence["marker"]:
                self._bind_alias(
                    project_id, "git-root" if evidence["root"] else "cwd", evidence["location"]
                )
            self.db.execute(
                """INSERT INTO locations(path, project_id, last_seen) VALUES (?, ?, ?)
                   ON CONFLICT(path) DO UPDATE SET project_id=excluded.project_id, last_seen=excluded.last_seen""",
                (evidence["location"], project_id, self._now()),
            )
            return project_id

    def add_record(self, project_id: str, source: str, external_id: str, payload: dict) -> bool:
        """Persist an immutable source record; return False for an exact duplicate."""
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        with self.db:
            row = self.db.execute(
                "SELECT project_id, payload FROM records WHERE source = ? AND external_id = ?",
                (source, external_id),
            ).fetchone()
            if row:
                if row[0] != project_id or row[1] != encoded:
                    raise RecordConflict("record key already exists with different project or payload")
                return False
            self.db.execute(
                "INSERT INTO records(project_id, source, external_id, payload, created_at) VALUES (?, ?, ?, ?, ?)",
                (project_id, source, external_id, encoded, self._now()),
            )
            return True

    def records(self, project_id: str) -> list[dict]:
        return [
            {"source": row[0], "external_id": row[1], "payload": json.loads(row[2])}
            for row in self.db.execute(
                "SELECT source, external_id, payload FROM records WHERE project_id = ? ORDER BY id",
                (project_id,),
            )
        ]

    def save_session(
        self,
        agent: str,
        session_id: str,
        project_id: str | None,
        cwd: str | None,
        source_version: str | None,
        started_at: str | None,
        updated_at: str | None,
        usage: list[dict],
        model_events: list[dict],
        branch: str | None = None,
        skill_uses: list[tuple] = (),
    ) -> int:
        """Upsert one parsed session and return the number of changed usage rows.

        A session keeps its first project: its folder may later join another repository.
        """
        with self.db:
            self.db.execute(
                """INSERT INTO sessions
                   (agent, session_id, project_id, cwd, source_version, started_at, updated_at, branch)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(agent, session_id) DO UPDATE SET
                     project_id=COALESCE(sessions.project_id, excluded.project_id),
                     cwd=COALESCE(excluded.cwd, sessions.cwd),
                     branch=COALESCE(excluded.branch, sessions.branch),
                     source_version=COALESCE(excluded.source_version, sessions.source_version),
                     started_at=COALESCE(sessions.started_at, excluded.started_at),
                     updated_at=MAX(COALESCE(sessions.updated_at, ''), COALESCE(excluded.updated_at, ''))""",
                (agent, session_id, project_id, cwd, source_version, started_at, updated_at, branch),
            )
            changed = 0
            columns = (
                "provider", "model", "timestamp", "input_tokens", "output_tokens",
                "cache_read_tokens", "cache_write_tokens", "total_tokens", "cost_input",
                "cost_output", "cost_cache_read", "cost_cache_write", "cost_total",
                "cost_provenance", "thread", "cache_write_1h_tokens", "skill",
            )
            assignments = ", ".join(f"{name}=excluded.{name}" for name in columns)
            differs = " OR ".join(f"usage_records.{name} IS NOT excluded.{name}" for name in columns)
            sql = f"""INSERT INTO usage_records
                (agent, session_id, evidence_id, {', '.join(columns)})
                VALUES ({', '.join('?' for _ in range(3 + len(columns)))})
                ON CONFLICT(agent, session_id, evidence_id) DO UPDATE SET {assignments}
                WHERE {differs}"""
            for item in usage:
                before = self.db.total_changes
                self.db.execute(
                    sql,
                    (agent, session_id, item["evidence_id"], *(item.get(name) for name in columns)),
                )
                changed += self.db.total_changes > before
            for event in model_events:
                self.db.execute(
                    """INSERT INTO model_events VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT(agent, session_id, evidence_id) DO UPDATE SET
                         provider=excluded.provider, model=excluded.model, timestamp=excluded.timestamp
                       WHERE model_events.provider IS NOT excluded.provider
                          OR model_events.model IS NOT excluded.model
                          OR model_events.timestamp IS NOT excluded.timestamp""",
                    (agent, session_id, event["evidence_id"], event.get("provider"),
                     event["model"], event.get("timestamp")),
                )
            self.db.executemany(
                "INSERT OR IGNORE INTO skill_uses(agent, session_id, evidence_id, skill, timestamp) VALUES (?, ?, ?, ?, ?)",
                [(agent, session_id, *use) for use in skill_uses])
            return changed

    def sessions(self) -> list[dict]:
        return [dict(row) for row in self.db.execute(
            "SELECT * FROM sessions ORDER BY agent, session_id"
        )]

    def usage(self, agent: str, session_id: str) -> list[dict]:
        return [dict(row) for row in self.db.execute(
            """SELECT evidence_id, provider, model, timestamp, input_tokens, output_tokens,
                      cache_read_tokens, cache_write_tokens, total_tokens, cost_input,
                      cost_output, cost_cache_read, cost_cache_write, cost_total, cost_provenance, thread, skill
               FROM usage_records WHERE agent=? AND session_id=? ORDER BY timestamp, evidence_id""",
            (agent, session_id),
        )]

    def models(self, agent: str, session_id: str) -> list[dict]:
        return [dict(row) for row in self.db.execute(
            """SELECT evidence_id, provider, model, timestamp FROM model_events
               WHERE agent=? AND session_id=? ORDER BY timestamp, evidence_id""",
            (agent, session_id),
        )]


def _jsonl_files(paths, default: Path) -> list[Path]:
    if paths is None:
        return sorted(default.glob("**/*.jsonl"))
    if isinstance(paths, (str, os.PathLike)):
        paths = [paths]
    files = []
    for value in paths:
        path = Path(value).expanduser()
        files.extend(sorted(path.glob("**/*.jsonl")) if path.is_dir() else [path])
    return files


def _read_jsonl(path: Path) -> tuple[list[dict], int]:
    records, incomplete = [], 0
    try:
        with path.open(encoding="utf-8", errors="replace") as source:
            for line in source:
                try:
                    value = json.loads(line)
                    if isinstance(value, dict):
                        records.append(value)
                except json.JSONDecodeError:
                    incomplete += 1
    except OSError:
        return [], 1
    return records, incomplete


# Raise it when a collector starts reading something new, so every file is read once more.
_READER = 4


def _unread(store: Store, path: Path) -> str | None:
    """The file's stamp, or None when this version already read it as it is now."""
    try:
        stat = path.stat()
    except OSError:
        return "missing"
    stamp = f"{_READER}:{stat.st_size}:{stat.st_mtime_ns}"
    known = store.db.execute("SELECT 1 FROM read_files WHERE path=? AND stamp=?", (str(path), stamp)).fetchone()
    return None if known else stamp


def _mark_read(store: Store, path: Path | str, stamp: str, project: str | None) -> None:
    if project is None:  # its folder may turn up later
        return
    with store.db:
        store.db.execute("INSERT OR REPLACE INTO read_files VALUES (?, ?)", (str(path), stamp))


def _source_project(store: Store, cwd) -> tuple[str | None, str | None]:
    """Resolve a session's folder, asking Git once per folder and run."""
    if not isinstance(cwd, str):
        return None, None
    if cwd not in store.source_projects:
        store.source_projects[cwd] = _resolve_source(store, cwd)
    return store.source_projects[cwd]


def _resolve_source(store: Store, cwd: str) -> tuple[str | None, str | None]:
    path = Path(cwd).expanduser()
    if not path.is_absolute() or not path.exists():
        return None, None
    try:
        return store.resolve_project(path), str(path.resolve())
    except IdentityConflict:
        return None, str(path.resolve())


# Another session of the same agent that started earlier and holds the same call. A forked or
# resumed session starts with a copy of its parent's messages; the call was paid for once.
_COPIED = """EXISTS (SELECT 1 FROM usage_records o JOIN sessions os ON os.agent=o.agent AND os.session_id=o.session_id
    WHERE o.agent=:agent AND o.evidence_id=:evidence AND o.timestamp=:timestamp AND o.session_id<>:session
      AND (COALESCE(os.started_at, ''), os.session_id) < (:started, :session))"""


def _without_copies(store: Store, agent: str, session_id: str, started_at: str | None, usage: list[dict]) -> list[dict]:
    return [item for item in usage if not store.db.execute(f"SELECT {_COPIED}", {
        "agent": agent, "session": session_id, "started": started_at or "",
        "evidence": item["evidence_id"], "timestamp": item["timestamp"]}).fetchone()[0]]


def _delete_copies(store: Store, agent: str) -> None:
    """Remove copies stored before their original was, or by a version that didn't look for them."""
    condition = (_COPIED.replace(":evidence", "usage_records.evidence_id")
                 .replace(":timestamp", "usage_records.timestamp").replace(":session", "usage_records.session_id")
                 .replace(":started", """(SELECT COALESCE(s.started_at, '') FROM sessions s
                     WHERE s.agent=usage_records.agent AND s.session_id=usage_records.session_id)"""))
    with store.db:
        store.db.execute(f"DELETE FROM usage_records WHERE agent=:agent AND {condition}", {"agent": agent})


# USD per million tokens: input, output, cache read. A cache write is 1.25 x input for 5 minutes and
# 2 x input for an hour. From https://platform.claude.com/docs/en/about-claude/pricing, 2026-12-22.
CLAUDE_PRICES = {
    "claude-fable-5-2": (8, 40, 0.20), "claude-fable-5-1": (10, 50, 0.25), "claude-fable-5": (10, 50, 1),
    "claude-opus-5-6": (4, 20, 0.20), "claude-opus-5-5": (4, 20, 0.20), "claude-opus-5": (5, 25, 0.50),
    "claude-opus-4-8": (5, 25, 0.50), "claude-opus-4-7": (5, 25, 0.50), "claude-opus-4-6": (5, 25, 0.50),
    "claude-opus-4-5": (5, 25, 0.50), "claude-opus-4-1": (15, 75, 1.50),
    "claude-sonnet-5-6": (2, 10, 0.10), "claude-sonnet-5-5": (2, 10, 0.10), "claude-sonnet-5": (2, 10, 0.20),
    "claude-sonnet-4-6": (3, 15, 0.30), "claude-sonnet-4-5": (3, 15, 0.30),
    "claude-haiku-5-5": (0.10, 0.50, 0.01), "claude-haiku-4-5": (1, 5, 0.10),
}


# The same for the models that Codex, Antigravity and OpenCode use, from https://models.dev, 2026-12-25.
# A cache write is 1.25 x input.
OTHER_PRICES = {
    "gpt-6.3-astra": (8, 40, 0.40), "gpt-6.2-astra": (8, 40, 0.40), "gpt-6-astra": (10, 50, 1),
    "gpt-6.2-sol": (2, 10, 0.10), "gpt-6.1-sol": (2, 10, 0.10), "gpt-6-sol": (2, 10, 0.20),
    "gpt-6.1-terra": (1, 5, 0.05), "gpt-6-luna": (0.10, 0.50, 0.01),
    "gpt-5.6": (5, 30, 0.50), "gpt-5.6-sol": (5, 30, 0.50), "gpt-5.6-terra": (2, 12, 0.20),
    "gpt-5.6-luna": (0.20, 1.20, 0.02), "gpt-5.5": (5, 30, 0.50), "gpt-5.4": (2.50, 15, 0.25),
    "gpt-5.4-mini": (0.75, 4.50, 0.075), "gpt-5.4-nano": (0.20, 1.25, 0.02),
    "gemini-4-carbon": (4, 20, 0.20), "gemini-4-argon": (4, 20, 0.20), "gemini-4-neon": (3, 15, 0.15),
    "gemini-4-hydrogen": (1.50, 7.50, 0.075), "gemini-helium": (1.50, 7.50, 0.075),
}


def _claude_prices(model: str | None) -> tuple | None:
    return CLAUDE_PRICES.get(re.sub(r"(-\d{8})?(\[1m\])?$", "", model or ""))


def _claude_cost(model, input_tokens, output_tokens, cache_read, cache_write, raw=None) -> dict | None:
    """API list price of one call, by kind of token. raw is the message's usage, when the transcript still exists."""
    prices = _claude_prices(model)
    if not prices or None in (input_tokens, output_tokens, cache_read, cache_write):
        return None
    raw = raw or {}
    base, output, read = prices
    # shortcut: without the transcript every cache write counts as a 5-minute one, so usage stored
    # before 2026-12 is priced a little low; its split is gone.
    hour = min(cache_write, _hour_writes(raw) or 0)
    factor = 1e-6
    if "haiku-5-5" in model and input_tokens + cache_read + cache_write > 100_000:
        factor *= 5
    if raw.get("speed") == "fast":
        factor *= 2
    if raw.get("inference_geo") == "us":
        factor *= 1.1
    cost = {"input": input_tokens * base * factor, "output": output_tokens * output * factor,
            "cacheRead": cache_read * read * factor,
            "cacheWrite": ((cache_write - hour) * 1.25 + hour * 2) * base * factor}
    searches = (raw.get("server_tool_use") or {}).get("web_search_requests") or 0
    return cost | {"total": sum(cost.values()) + searches * 0.01}


def _hour_writes(raw: dict) -> int | None:
    return (raw.get("cache_creation") or {}).get("ephemeral_1h_input_tokens")


def _other_prices(model: str | None) -> tuple | None:
    """Antigravity adds the effort to the name of the model."""
    return OTHER_PRICES.get(re.sub(r"-(minimal|low|medium|high|xhigh|max)$", "", model or ""))


def _list_cost(agent: str, model, input_tokens, output_tokens, cache_read, cache_write) -> dict | None:
    """API list price of one call of any agent, by kind of token."""
    model = (model or "").rsplit("/", 1)[-1]  # OpenCode keeps the vendor that some providers put in front
    if _claude_prices(model):
        return _claude_cost(model, input_tokens, output_tokens, cache_read, cache_write)
    prices = _other_prices(model)
    if not prices or None in (input_tokens, output_tokens, cache_read):
        return None
    cache_write = cache_write or 0
    if agent == "codex":  # its input includes the cached part
        input_tokens = max(0, input_tokens - cache_read - cache_write)
    base, output, read = (price * 1e-6 for price in prices)
    if model.startswith("gpt-") and input_tokens + cache_read + cache_write > 272_000:
        base, output, read = base * 2, output * 1.5, read * 2
    cost = {"input": input_tokens * base, "output": output_tokens * output,
            "cacheRead": cache_read * read, "cacheWrite": cache_write * base * 1.25}
    return cost | {"total": sum(cost.values())}


def _price_stored(store: Store, agent: str) -> None:
    """Price usage stored before BurnLog knew prices or their parts, whose transcript may be gone."""
    rows = store.db.execute(
        """SELECT rowid, cost_total, model, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens
           FROM usage_records WHERE agent=? AND cost_input IS NULL""", (agent,)).fetchall()
    costs = []
    for rowid, total, *call in rows:
        if cost := _list_cost(agent, *call):
            if total is not None:  # priced from its transcript, with the exact cache writes
                cost |= {"total": total, "cacheWrite": total - cost["input"] - cost["output"] - cost["cacheRead"]}
            costs.append((cost["input"], cost["output"], cost["cacheRead"], cost["cacheWrite"], cost["total"], rowid))
    with store.db:
        store.db.executemany(
            """UPDATE usage_records SET cost_input=?, cost_output=?, cost_cache_read=?, cost_cache_write=?,
               cost_total=?, cost_provenance='estimated' WHERE rowid=?""", costs)


def _usage(evidence_id: str, provider=None, model=None, timestamp=None, **values) -> dict:
    cost = values.pop("cost", None)
    recorded = isinstance(cost, dict) and any(
        name in cost for name in ("input", "output", "cacheRead", "cacheWrite", "total")
    )
    return {
        "evidence_id": evidence_id,
        "provider": provider,
        "model": model,
        "timestamp": timestamp,
        "input_tokens": values.get("input_tokens"),
        "output_tokens": values.get("output_tokens"),
        "cache_read_tokens": values.get("cache_read_tokens"),
        "cache_write_tokens": values.get("cache_write_tokens"),
        "total_tokens": values.get("total_tokens"),
        "cost_input": cost.get("input") if recorded else None,
        "cost_output": cost.get("output") if recorded else None,
        "cost_cache_read": cost.get("cacheRead") if recorded else None,
        "cost_cache_write": cost.get("cacheWrite") if recorded else None,
        "cost_total": cost.get("total") if recorded else None,
        "cost_provenance": "recorded" if recorded else "unavailable",
    }


def _skill_files(text) -> list[str]:
    """The skills whose SKILL.md a text names: a skill is called what its folder is."""
    return re.findall(r"([^/\\\s'\"]+)[/\\]SKILL\.md\b", text) if isinstance(text, str) else []


def _follow_skills(rows: list[dict], asked, loaded) -> tuple[list[tuple], dict[int, str | None]]:
    """Skill uses, and by id() of a row the skill at work there, by Claude Code's own rule: from loading it
    to the next message of the user. asked(row) tells such a message, loaded(row) lists (evidence, skill)."""
    uses, at_work, seen, skill = [], {}, set(), None
    for row in rows:
        if asked(row):
            seen, skill = set(), None
        at_work[id(row)] = skill
        for evidence, name in loaded(row):
            skill = name
            if name not in seen:  # a long file is read in parts
                seen.add(name)
                uses.append((f"{evidence}:{name}", name, row.get("timestamp") or row.get("created_at")))
    return uses, at_work


def _codex_skills(row: dict) -> list[tuple[str, str]]:
    """Codex has no tool for skills or files; it prints SKILL.md in a shell."""
    item = (row.get("payload") or {}).get("item")
    if not isinstance(item, dict) or item.get("type") != "CommandExecution" or item.get("exit_code") != 0:
        return []
    command = " ".join(map(str, item.get("command") or []))
    printed = re.findall(r"(?:^|[;&|\n(]|-l?c)\s*(?:cat|head|tail|nl|sed -n)\b([^;&|\n>]*)", command)
    return [(item.get("id"), name) for files in printed for name in _skill_files(files)]


def collect_codex(store: Store, paths=None) -> dict:
    """Collect locally verified Codex 0.153.4--0.157.1 JSONL records."""
    result = {"files": 0, "sessions": 0, "usage_changed": 0, "incomplete": 0, "unattributed": 0}
    for path in _jsonl_files(paths, Path.home() / ".codex/sessions"):
        result["files"] += 1
        if not (stamp := _unread(store, path)):
            continue
        rows, incomplete = _read_jsonl(path)
        result["incomplete"] += incomplete
        meta = next((r.get("payload") or {} for r in rows if r.get("type") == "session_meta"), None)
        if not meta or not (session_id := meta.get("session_id") or meta.get("id")):
            continue
        thread = str(meta["id"]) if meta.get("id") not in (None, session_id) else ""  # a subagent names its root session
        contexts = {}
        events = []
        for row in rows:
            if row.get("type") != "turn_context":
                continue
            payload = row.get("payload") or {}
            if payload.get("turn_id"):
                contexts[payload["turn_id"]] = payload
            if payload.get("model"):
                events.append({"evidence_id": f"turn:{payload.get('turn_id') or row.get('timestamp')}",
                               "provider": meta.get("model_provider"), "model": payload["model"],
                               "timestamp": row.get("timestamp")})
        skill_uses, at_work = _follow_skills(
            rows, lambda row: (row.get("payload") or {}).get("type") == "task_started", _codex_skills)
        usage = []
        for row in rows:
            if row.get("type") != "token_usage_record":
                continue
            payload = row.get("payload") or {}
            evidence = payload.get("response_id") or payload.get("turn_id")
            if not evidence:
                continue
            raw = payload.get("usage") or {}
            context = contexts.get(payload.get("turn_id"), {})
            cost = _list_cost("codex", context.get("model"), raw.get("input_tokens"), raw.get("output_tokens"),
                              raw.get("cached_input_tokens"), raw.get("cache_write_input_tokens"))
            usage.append(_usage(
                f"response:{evidence}", meta.get("model_provider"), context.get("model"),
                row.get("timestamp"), input_tokens=raw.get("input_tokens"),
                output_tokens=raw.get("output_tokens"),
                cache_read_tokens=raw.get("cached_input_tokens"),
                cache_write_tokens=raw.get("cache_write_input_tokens"),
                total_tokens=raw.get("total_tokens"), cost=cost,
            ) | {"cost_provenance": "estimated" if cost else "unavailable", "thread": thread, "skill": at_work[id(row)]})
        project, cwd = _source_project(store, meta.get("cwd"))
        result["unattributed"] += project is None
        result["usage_changed"] += store.save_session(
            "codex", str(session_id), project, cwd, meta.get("cli_version"), meta.get("timestamp"),
            max((r.get("timestamp") or "" for r in rows), default=None), usage, events,
            (meta.get("git") or {}).get("branch"), skill_uses,
        )
        result["sessions"] += 1
        _mark_read(store, path, stamp, project)
    _price_stored(store, "codex")
    return result


def _sum_known(*values):
    return sum(values) if all(isinstance(v, int) for v in values) else None


def _claude_skill_uses(rows: list[dict]) -> list[tuple]:
    """(evidence, skill, timestamp) of every skill that Claude loaded or the user typed as a command."""
    uses, failed = {}, set()
    for row in rows:
        content = (row.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and block.get("name") == "Skill":
                uses[block.get("id")] = ((block.get("input") or {}).get("skill"), row.get("timestamp"))
            elif block.get("type") == "tool_result" and block.get("is_error"):
                failed.add(block.get("tool_use_id"))
        if row.get("invokedSkill") and not row.get("sourceToolUseID"):  # typed; the others have a tool call
            uses[row.get("uuid")] = (row["invokedSkill"].get("name"), row.get("timestamp"))
    return [(evidence, *use) for evidence, use in uses.items() if evidence and use[0] and evidence not in failed]


def collect_claude(store: Store, paths=None) -> dict:
    """Collect locally verified Claude Code 2.1.220--2.1.282 JSONL records."""
    result = {"files": 0, "sessions": 0, "usage_changed": 0, "incomplete": 0, "unattributed": 0}
    for path in _jsonl_files(paths, Path.home() / ".claude/projects"):
        result["files"] += 1
        if not (stamp := _unread(store, path)):
            continue
        rows, incomplete = _read_jsonl(path)
        result["incomplete"] += incomplete
        assistants = [r for r in rows if r.get("type") == "assistant"]
        session_id = next((r.get("sessionId") for r in assistants if r.get("sessionId")), None)
        if not session_id:
            continue
        # Streaming entries repeat message IDs; the last entry is the completed snapshot.
        messages = {}
        for row in assistants:
            message = row.get("message") or {}
            evidence = message.get("id") or row.get("requestId") or row.get("uuid")
            if evidence:
                messages[evidence] = row
        usage, events, previous_model = [], [], None
        for evidence, row in messages.items():
            message = row.get("message") or {}
            raw = message.get("usage") or {}
            model = message.get("model")
            cost = _claude_cost(model, raw.get("input_tokens"), raw.get("output_tokens"),
                                raw.get("cache_read_input_tokens"), raw.get("cache_creation_input_tokens"), raw)
            usage.append(_usage(
                f"message:{evidence}", model=model, timestamp=row.get("timestamp"),
                input_tokens=raw.get("input_tokens"), output_tokens=raw.get("output_tokens"),
                cache_read_tokens=raw.get("cache_read_input_tokens"),
                cache_write_tokens=raw.get("cache_creation_input_tokens"),
                # Anthropic input_tokens excludes cache tokens, so the four parts add up.
                total_tokens=_sum_known(raw.get("input_tokens"), raw.get("output_tokens"),
                                        raw.get("cache_read_input_tokens"), raw.get("cache_creation_input_tokens")),
                cost=cost,
            ) | {"cost_provenance": "estimated" if cost else "unavailable",
                 "thread": row.get("agentId") or "", "cache_write_1h_tokens": _hour_writes(raw),
                 "skill": row.get("attributionSkill")})
            if model and model != previous_model:
                events.append({"evidence_id": f"message:{evidence}", "model": model,
                               "timestamp": row.get("timestamp")})
                previous_model = model
        first = assistants[0]
        project, cwd = _source_project(store, first.get("cwd"))
        result["unattributed"] += project is None
        started = min((r.get("timestamp") or "" for r in assistants), default=None)
        result["usage_changed"] += store.save_session(
            "claude", str(session_id), project, cwd, first.get("version"), started,
            max((r.get("timestamp") or "" for r in assistants), default=None),
            _without_copies(store, "claude", str(session_id), started, usage), events,
            next((r["gitBranch"] for r in reversed(assistants) if r.get("gitBranch") not in (None, "", "HEAD")), None),
            _claude_skill_uses(rows),
        )
        result["sessions"] += 1
        _mark_read(store, path, stamp, project)
    if result["sessions"]:
        _delete_copies(store, "claude")
    _price_stored(store, "claude")
    return result


def _pi_skills(row: dict, paths: dict[str, str]) -> list[tuple[str, str]]:
    """Skills that Pi read, directly or in code, or that the user typed as a command. Collects the paths of read calls."""
    message = row.get("message") or {}
    content = message.get("content")
    blocks = [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []
    if message.get("role") == "user":
        texts = [content] if isinstance(content, str) else [block.get("text") or "" for block in blocks]
        return [(row.get("id"), match[1]) for text in texts if (match := re.match(r'\s*<skill name="([^"]+)"', text))]
    for block in blocks:
        if block.get("type") == "toolCall" and block.get("name") == "read":
            paths[block.get("id")] = (block.get("arguments") or {}).get("path")
    if message.get("role") != "toolResult":
        return []
    reads = [] if message.get("isError") else [(message.get("toolCallId"), paths.get(message.get("toolCallId")))]
    reads += [(call.get("id"), (call.get("arguments") or {}).get("path"))
              for call in (message.get("nestedCalls") or {}).get("calls") or []
              if call.get("name") == "read" and call.get("status") == "ok"]
    return [(evidence, name) for evidence, path in reads for name in _skill_files(path)]


def collect_pi(store: Store, paths=None) -> dict:
    """Collect locally verified Pi session format version 3 JSONL records."""
    result = {"files": 0, "sessions": 0, "usage_changed": 0, "incomplete": 0, "unattributed": 0}
    for path in _jsonl_files(paths, Path.home() / ".pi/agent/sessions"):
        result["files"] += 1
        if not (stamp := _unread(store, path)):
            continue
        rows, incomplete = _read_jsonl(path)
        result["incomplete"] += incomplete
        header = next((r for r in rows if r.get("type") == "session"), None)
        if not header or not (session_id := header.get("id")):
            continue
        # Subagents of extensions: in a folder of their parent, or naming it without the copied messages of a fork.
        subagent = path.parent.name.startswith("run-") or header.get("parentSession") and not any(
            (row.get("timestamp") or "~") < (header.get("timestamp") or "") for row in rows)
        thread = str(session_id) if subagent else ""
        paths = {}
        skill_uses, at_work = _follow_skills(
            rows, lambda row: (row.get("message") or {}).get("role") == "user", lambda row: _pi_skills(row, paths))
        usage, events, active_provider, active_model = [], [], None, None
        for row in rows:
            if row.get("type") == "model_change":
                active_provider, active_model = row.get("provider"), row.get("modelId")
                if active_model and row.get("id"):
                    events.append({"evidence_id": f"change:{row['id']}", "provider": active_provider,
                                   "model": active_model, "timestamp": row.get("timestamp")})
            elif row.get("type") == "message" and (row.get("message") or {}).get("role") == "assistant":
                message = row["message"]
                active_provider = message.get("provider") or active_provider
                active_model = message.get("model") or active_model
                if not row.get("id"):
                    continue
                raw = message.get("usage") or {}
                usage.append(_usage(
                    f"message:{row['id']}", active_provider, active_model, row.get("timestamp"),
                    input_tokens=raw.get("input"), output_tokens=raw.get("output"),
                    cache_read_tokens=raw.get("cacheRead"), cache_write_tokens=raw.get("cacheWrite"),
                    total_tokens=raw.get("totalTokens"), cost=raw.get("cost"),
                ) | {"thread": thread, "cache_write_1h_tokens": raw.get("cacheWrite1h"), "skill": at_work[id(row)]})
            elif row.get("type") == "compaction" and row.get("id"):
                # Pi records compaction as a separate paid model call, not an assistant duplicate.
                raw = row.get("usage") or {}
                usage.append(_usage(
                    f"compaction:{row['id']}", active_provider, active_model, row.get("timestamp"),
                    input_tokens=raw.get("input"), output_tokens=raw.get("output"),
                    cache_read_tokens=raw.get("cacheRead"), cache_write_tokens=raw.get("cacheWrite"),
                    total_tokens=raw.get("totalTokens"), cost=raw.get("cost"),
                ) | {"thread": thread, "cache_write_1h_tokens": raw.get("cacheWrite1h"), "skill": at_work[id(row)]})
        project, cwd = _source_project(store, header.get("cwd"))
        result["unattributed"] += project is None
        result["usage_changed"] += store.save_session(
            "pi", str(session_id), project, cwd, str(header.get("version")) if header.get("version") is not None else None,
            header.get("timestamp"), max((r.get("timestamp") or "" for r in rows), default=None),
            _without_copies(store, "pi", str(session_id), header.get("timestamp"), usage), events,
            skill_uses=skill_uses,
        )
        result["sessions"] += 1
        _mark_read(store, path, stamp, project)
    if result["sessions"]:
        _delete_copies(store, "pi")
    return result


def _antigravity_summary(root: Path, conversation: str) -> tuple[str | None, str | None]:
    """The conversation's folder, and its thread: its own id for a subagent, None when that isn't known."""
    try:
        db = sqlite3.connect(f"{(root / 'conversation_summaries.db').as_uri()}?mode=ro", uri=True, timeout=1)
        db.row_factory = sqlite3.Row
        try:
            row = db.execute("SELECT * FROM conversation_summaries WHERE conversation_id=?", (conversation,)).fetchone()
        finally:
            db.close()
    except sqlite3.Error:
        row = None
    if row is None:
        return None, None  # filled in by a later collection
    thread = conversation if "parent_conversation_id" in row.keys() and row["parent_conversation_id"] else ""
    try:
        uri = urlsplit(json.loads(row["workspace_uris"])[0])
    except (ValueError, TypeError, IndexError, AttributeError):
        return None, thread
    return unquote(uri.path) if uri.scheme == "file" else None, thread


def collect_antigravity(store: Store, paths=None) -> dict:
    """Collect Antigravity CLI transcripts; one conversation is one session."""
    result = {"files": 0, "sessions": 0, "usage_changed": 0, "incomplete": 0, "unattributed": 0}
    files = (sorted((Path.home() / ".gemini/antigravity-cli/brain").glob("*/.system_generated/logs/transcript.jsonl"))
             if paths is None else _jsonl_files(paths, Path()))
    for path in files:
        result["files"] += 1
        if not (stamp := _unread(store, path)):
            continue
        rows, incomplete = _read_jsonl(path)
        result["incomplete"] += incomplete
        steps = [r for r in rows if r.get("type") == "PLANNER_RESPONSE" and r.get("step_index") is not None]
        if not steps or len(path.parents) < 5:
            continue
        conversation, usage, events, previous_model = path.parents[2].name, [], [], None
        failed = {id(row) for row, result in zip(rows, rows[1:]) if result.get("status") == "ERROR"}
        skill_uses, at_work = _follow_skills(
            rows, lambda row: row.get("type") == "USER_INPUT",
            lambda row: [] if id(row) in failed else [
                (f"{conversation}:{row.get('step_index')}", name) for call in row.get("tool_calls") or []
                if call.get("name") == "read_file" for name in _skill_files((call.get("args") or {}).get("Path"))])
        folder, thread = _antigravity_summary(path.parents[4], conversation)
        for row in steps:
            tokens = row.get("input_tokens"), row.get("output_tokens"), row.get("cache_read_tokens")
            evidence, model = f"step:{row['step_index']}", row.get("model")
            # input_tokens excludes the cached part, so the three add up.
            cost = _list_cost("antigravity", model, *tokens, None)
            usage.append(_usage(evidence, "google", model, row.get("created_at"), input_tokens=tokens[0], output_tokens=tokens[1],
                                cache_read_tokens=tokens[2], total_tokens=_sum_known(*tokens), cost=cost)
                         | {"cost_provenance": "estimated" if cost else "unavailable", "thread": thread,
                            "skill": at_work[id(row)]})
            if model and model != previous_model:
                events.append({"evidence_id": evidence, "model": model, "timestamp": row.get("created_at")})
                previous_model = model
        project, cwd = _source_project(store, folder)
        result["unattributed"] += project is None
        times = [r.get("created_at") or "" for r in steps]
        result["usage_changed"] += store.save_session(
            "antigravity", conversation, project, cwd, None, min(times), max(times), usage, events,
            skill_uses=skill_uses)
        result["sessions"] += 1
        _mark_read(store, path, stamp, project)
    _price_stored(store, "antigravity")
    return result


def _opencode_database() -> Path:
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share").expanduser() / "opencode"
    return data / (os.environ.get("OPENCODE_DB") or "opencode.db")


def _iso(milliseconds: int) -> str:
    return datetime.fromtimestamp(milliseconds / 1000, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _opencode_cost(recorded, *call) -> tuple[dict | None, str]:
    """OpenCode records only a total, and 0 when it knows no price or a subscription pays. List prices
    split the total into kinds of tokens, or stand in for a missing one."""
    listed = _list_cost("opencode", *call)
    if not recorded:
        return listed, "estimated" if listed else "unavailable"
    if listed and listed["total"]:
        return {kind: cost * recorded / listed["total"] for kind, cost in listed.items()} | {"total": recorded}, "recorded"
    return {"total": recorded}, "recorded"


def collect_opencode(store: Store, paths=None) -> dict:
    """Collect the locally verified OpenCode 2.6.7 database. A subagent's session counts to the one that started it."""
    result = {"files": 0, "sessions": 0, "usage_changed": 0, "incomplete": 0, "unattributed": 0}
    if isinstance(paths, (str, os.PathLike)):
        paths = [paths]
    for path in [_opencode_database()] if paths is None else [Path(value).expanduser() for value in paths]:
        if not path.is_file():
            continue
        result["files"] += 1
        db = None
        try:
            db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
            db.row_factory = sqlite3.Row
            _collect_opencode_sessions(store, path.resolve(), db, result)
        except sqlite3.Error:  # an OpenCode 1 database, or one in use; the next collection tries again
            result["incomplete"] += 1
        finally:
            if db:
                db.close()
    return result


def _collect_opencode_sessions(store: Store, path: Path, db: sqlite3.Connection, result: dict) -> None:
    sessions = {row["id"]: row for row in db.execute(
        "SELECT id, parent_id, fork_session_id, directory, version, time_created FROM session_v2")}
    # Newer versions keep what a message contains in a table of its own.
    split = db.execute("SELECT 1 FROM sqlite_master WHERE name='session_part'").fetchone()
    loaded_skill = """json_extract({0}, '$.type')='tool' AND json_extract({0}, '$.name')='skill'
        AND json_extract({0}, '$.state.status')='completed'"""
    skill_columns = """m.id, COALESCE(json_extract({0}, '$.state.metadata.name'), json_extract({0}, '$.state.input.id'))"""
    for session_id, count, changed in db.execute(
            "SELECT session_id, COUNT(*), MAX(time_updated) FROM session_message GROUP BY session_id").fetchall():
        session, stamp = sessions.get(session_id), f"{_READER}:{count}:{changed}"
        file = f"{path}#{session_id}"
        if not session or store.db.execute("SELECT 1 FROM read_files WHERE path=? AND stamp=?", (file, stamp)).fetchone():
            continue
        root = session
        while root["parent_id"] in sessions:
            root = sessions[root["parent_id"]]
        # A fork starts with a copy of the earlier messages, under new ids but with their old times.
        since = session["time_created"] if session["fork_session_id"] else 0
        tools = db.execute(
            f"""SELECT m.seq, {skill_columns.format('c.value')} FROM session_message m, json_each(m.data, '$.content') c
                WHERE m.session_id=? AND m.type='assistant' AND {loaded_skill.format('c.value')}""", (session_id,)).fetchall()
        if split:
            tools += db.execute(
                f"""SELECT m.seq, {skill_columns.format('p.data')} FROM session_part p JOIN session_message m ON m.id=p.message_id
                    WHERE p.session_id=? AND p.type='tool' AND {loaded_skill.format('p.data')}""", (session_id,)).fetchall()
        loaded = {}
        for seq, evidence, name in tools:
            loaded.setdefault(seq, []).append((evidence, name))
        rows = [dict(row) for row in db.execute(
            """SELECT id, seq, type, time_created, json_extract(data, '$.cost') AS cost,
                      json_extract(data, '$.model.providerID') AS provider, json_extract(data, '$.model.id') AS model,
                      json_extract(data, '$.tokens.input') AS input, json_extract(data, '$.tokens.output') AS output,
                      json_extract(data, '$.tokens.reasoning') AS reasoning, json_extract(data, '$.tokens.cache.read') AS read,
                      json_extract(data, '$.tokens.cache.write') AS written,
                      CASE type WHEN 'skill' THEN json_array(json_extract(data, '$.name')) WHEN 'user' THEN
                          (SELECT json_group_array(json_extract(value, '$.name')) FROM json_each(data, '$.skills')) END AS skills
               FROM session_message WHERE session_id=? AND time_created>=? ORDER BY seq""", (session_id, since))]
        for row in rows:
            row["timestamp"] = _iso(row["time_created"])
        skill_uses, at_work = _follow_skills(
            rows, lambda row: row["type"] == "user",
            lambda row: [(row["id"], name) for name in json.loads(row["skills"] or "[]")] + loaded.get(row["seq"], []))
        usage, events, previous_model = [], [], None
        for row in rows:
            if row["type"] not in ("assistant", "compaction") or row["input"] is None:
                continue
            tokens = row["input"], (row["output"] or 0) + (row["reasoning"] or 0), row["read"], row["written"]
            cost, provenance = _opencode_cost(row["cost"], row["model"], *tokens)
            evidence = f"message:{row['id']}"
            usage.append(_usage(evidence, row["provider"], row["model"], row["timestamp"], input_tokens=tokens[0],
                                output_tokens=tokens[1], cache_read_tokens=tokens[2], cache_write_tokens=tokens[3],
                                total_tokens=_sum_known(*tokens), cost=cost)
                         | {"cost_provenance": provenance, "thread": "" if root is session else session_id,
                            "skill": at_work[id(row)]})
            if row["model"] and row["model"] != previous_model:
                previous_model = row["model"]
                events.append({"evidence_id": evidence, "provider": row["provider"], "model": previous_model,
                               "timestamp": row["timestamp"]})
        if not usage:
            continue
        project, cwd = _source_project(store, root["directory"])
        result["unattributed"] += project is None
        result["usage_changed"] += store.save_session(
            "opencode", root["id"], project, cwd, root["version"], _iso(root["time_created"]), rows[-1]["timestamp"],
            usage, events, skill_uses=skill_uses)
        result["sessions"] += 1
        _mark_read(store, file, stamp, project)


def collect_all(store: Store, sources: dict[str, list[str] | None] | None = None) -> dict:
    """Run verified collectors. A sources mapping limits collection to named sources."""
    collectors = {"codex": collect_codex, "claude": collect_claude, "pi": collect_pi,
                  "antigravity": collect_antigravity, "opencode": collect_opencode}
    selected = collectors if sources is None else {name: collectors[name] for name in sources}
    return {name: collector(store, None if sources is None else sources[name])
            for name, collector in selected.items()}


def _period_bounds(period: str, now: datetime | None = None) -> tuple[str | None, str | None]:
    """Return the local calendar day or month with its UTC offsets; all-time has no bounds."""
    if period == "all-time":
        return None, None
    # Without a time zone until the end: the offset can differ between the two boundaries.
    start = (now or datetime.now(timezone.utc)).astimezone().replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
    if period in ("monthly", "last-month"):
        start = start.replace(day=1)
        if period == "last-month":
            start = (start - timedelta(days=1)).replace(day=1)
        end = (start + timedelta(days=32)).replace(day=1)
    else:
        end = start + timedelta(days=1)
    return start.astimezone().isoformat(), end.astimezone().isoformat()


def _project_name(store: Store, project_id: str) -> str:
    rows = store.db.execute(
        "SELECT kind, value FROM aliases WHERE project_id=? ORDER BY kind='git-remote' DESC, kind, value",
        (project_id,),
    ).fetchall()
    for kind, value in rows:
        if kind == "git-remote":
            return value.rstrip("/").rsplit("/", 1)[-1]
    for kind, value in rows:
        if kind == "git-root":  # local repository without a remote
            return Path(value).name
    row = store.db.execute(
        "SELECT path FROM locations WHERE project_id=? ORDER BY last_seen DESC LIMIT 1", (project_id,)
    ).fetchone()
    if row:
        # No git remote: a bare folder name ("om", "tests") is ambiguous, so show the ~-relative path.
        home = str(Path.home())
        return "~" + row[0][len(home):] if row[0] == home or row[0].startswith(home + "/") else row[0]
    row = store.db.execute("SELECT identity_value FROM projects WHERE id=?", (project_id,)).fetchone()
    return row[0] if row else project_id


def _projects(store: Store) -> list[dict]:
    return [{"id": row[0], "name": _project_name(store, row[0])}
            for row in store.db.execute("SELECT id FROM projects ORDER BY created_at, id")]


def _select_project(store: Store, selector: str) -> dict:
    projects = _projects(store)
    exact_id = [project for project in projects if project["id"] == selector]
    if exact_id:
        return exact_id[0]
    matches = [project for project in projects
               if selector.casefold() in (project["name"].casefold(), Path(project["name"]).name.casefold())]
    if not matches:
        raise ValueError(f"unknown project: {selector}")
    if len(matches) != 1:
        ids = ", ".join(project["id"] for project in matches)
        raise ValueError(f"ambiguous project name {selector!r}; use an exact project ID ({ids})")
    return matches[0]


def _where_period(period: str, alias: str = "u") -> tuple[str, list[str]]:
    start, end = _period_bounds(period)
    if start is None:
        return "", []
    return f" AND datetime({alias}.timestamp) >= datetime(?) AND datetime({alias}.timestamp) < datetime(?)", [start, end]


# unpriced counts calls that used tokens but have no price.
_COST_COLUMNS = """SUM(u.cost_total) AS cost_total, MAX(u.cost_provenance='estimated') AS estimated,
    COUNT(CASE WHEN u.cost_total IS NULL AND (u.total_tokens IS NULL OR u.total_tokens > 0)
               AND COALESCE(u.model, '') <> '<synthetic>' THEN 1 END) AS unpriced"""


def _totals(store: Store, project_id: str, period: str, group_models: bool = False) -> list[dict]:
    where, params = _where_period(period)
    groups = "u.agent, COALESCE(u.provider, ''), COALESCE(u.model, '(unknown)')" if group_models else "''"
    select_groups = ("u.agent AS agent, COALESCE(u.provider, '') AS provider, "
                     "COALESCE(u.model, '(unknown)') AS model, " if group_models else "")
    numeric = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "total_tokens")
    aggregates = ", ".join(
        # Sum what the sources recorded (NULL only if none did).
        f"SUM(u.{column}) AS {column}"
        for column in numeric
    )
    sql = f"""SELECT {select_groups}COUNT(*) AS records, {aggregates},
                     {_COST_COLUMNS}
              FROM sessions s  -- CROSS JOIN: SQLite would read every usage record for every project
              CROSS JOIN usage_records u ON s.agent=u.agent AND s.session_id=u.session_id
              WHERE s.project_id=?{where}
              GROUP BY {groups}
              ORDER BY {groups}"""
    return [dict(row) for row in store.db.execute(sql, (project_id, *params))]


def _open_project_ids(store: Store, inside_herdr: bool) -> set[str] | None:
    """Projects of local terminals open in Herdr, or None outside Herdr."""
    if not inside_herdr:  # hc would start a core just to answer
        return None
    try:
        out = subprocess.run(["hc", "ls", "--json"], capture_output=True, text=True, timeout=5, check=True).stdout
        terminals = json.loads(out)["terminals"]
        # "machine/t7" runs on another machine; its folder means nothing here.
        cwds = {t.get("cwd") for t in terminals if "/" not in t["address"]}
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return None
    projects = set()
    for cwd in cwds:
        project, _cwd = _source_project(store, cwd)
        if project:
            projects.add(project)
    return projects


def _human(value) -> str:
    if value is None:
        return "?"
    for limit, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if value >= limit:
            return f"{value / limit:.1f}{suffix}"
    return str(value)


def _cost_cell(row: dict) -> str:
    """"≈" marks list prices BurnLog applied, "+" that some usage has no price."""
    if row["cost_total"] is None:
        return "?"
    return f"{'≈' if row['estimated'] else ''}${row['cost_total']:,.2f}{'+' if row['unpriced'] else ''}"


def _usage_cells(row: dict) -> list:
    """TOTAL, INPUT, OUTPUT, CACHE, COST cells for one totals row (empty dict = no usage)."""
    if not row:
        return ["0", "0", "0", "0", "$0.00"]
    reads, writes = row.get("cache_read_tokens"), row.get("cache_write_tokens")
    cache = None if reads is None and writes is None else (reads or 0) + (writes or 0)
    return [_human(row.get("total_tokens")), _human(row.get("input_tokens")), _human(row.get("output_tokens")),
            _human(cache), _cost_cell(row)]


def _print_pretty(labels: list[str], label_styles: list[str], rows: list[tuple],
                  hours: list[tuple[float, float]] | None = None) -> None:
    """rows: (sort_total, label_cells, usage_row), colored on a terminal."""
    color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    paint = (lambda code, text: f"\033[{code}m{text}\033[0m") if color else (lambda _code, text: text)
    headers = [*labels, "TOTAL", "INPUT", "OUTPUT", "CACHE", "COST"]
    styles = [*label_styles, "1;33", "32", "35", "2", "1;32"]
    table = [[*cells, *_usage_cells(usage)] for _total, cells, usage in rows]
    if hours is not None:
        headers += ["HOURS", "AGENT HOURS"]
        styles += ["36", "2"]
        table = [[*cells, *(f"{value:.1f}" for value in pair)] for cells, pair in zip(table, hours)]
    widths = [max([len(h)] + [len(r[i]) for r in table]) for i, h in enumerate(headers)]
    left = len(labels)
    fit = lambda i, v, w: v.ljust(w) if i < left else v.rjust(w)
    print(paint("1", "  ".join(fit(i, h, w) for i, (h, w) in enumerate(zip(headers, widths)))))
    for r in table:
        print("  ".join(paint(st, fit(i, v, w)) for i, (v, w, st) in enumerate(zip(r, widths, styles))))


def _visible_projects(store: Store, show_all: bool, show_open: bool) -> tuple[list[dict], bool]:
    open_ids = None if show_all else _open_project_ids(store, show_open or bool(os.environ.get("HC_TERMINAL_ID")))
    projects = [p for p in _projects(store) if open_ids is None or p["id"] in open_ids]
    if show_all:  # the full list is for git projects; plain folders only show while open in Herdr
        git_ids = {row[0] for row in store.db.execute(
            "SELECT project_id FROM aliases WHERE kind IN ('git-remote', 'git-root', 'git-common-dir')")}
        projects = [p for p in projects if p["id"] in git_ids]
    return projects, open_ids is not None


def _footer(filtered: bool, empty: bool, show_open: bool) -> None:
    dim = (lambda t: f"\033[2m{t}\033[0m") if sys.stdout.isatty() and not os.environ.get("NO_COLOR") else str
    if empty:
        print(dim("No usage for open projects in this period." if filtered else "No usage in this period."))
    elif filtered and not show_open:
        print(dim("\nOpen Herdr projects only; use --all-projects for every project."))


def _dates(store: Store, period: str, projects: str | list[str] | None = None) -> tuple[str | None, str | None]:
    """First and last local day of the period; for all time, what the stored history really covers."""
    start, end = _period_bounds(period)
    if start is not None:
        return start[:10], (datetime.fromisoformat(end) - timedelta(days=1)).date().isoformat()
    where, params = _scope(period, projects)
    return tuple(store.db.execute(
        f"""SELECT date(MIN(datetime(u.timestamp)), 'localtime'), date(MAX(datetime(u.timestamp)), 'localtime')
            FROM usage_records u JOIN sessions s ON s.agent=u.agent AND s.session_id=u.session_id
            WHERE 1{where}""", params).fetchone())


def _print_period(store: Store, period: str, projects: list[dict] | None = None) -> None:
    first, last = _dates(store, period, None if projects is None else [project["id"] for project in projects])
    label = {"all-time": "all time", "monthly": "this month", "last-month": "last month", "daily": "today"}[period]
    dates = first if first == last else f"{first} to {last}"
    print(f"Period: {label}, {dates}\n" if first else f"Period: {label}\n")


def _print_table(headers: tuple, rows: list[tuple], left: int = 1) -> None:
    """Align the first columns left, the others right, and a last column without a header as it is."""
    widths = [max(map(len, column)) for column in zip(headers, *rows)]
    for row in (headers, *rows):
        print("  ".join(cell.ljust(width) if i < left or not headers[i] else cell.rjust(width)
                        for i, (cell, width) in enumerate(zip(row, widths))).rstrip())


def _bar(value: float, most: float) -> str:
    return "█" * max(1, round(40 * value / most))


_HISTORY_STEPS = {"all-time": ("MONTH", "%Y-%m"), "monthly": ("DAY", "%Y-%m-%d"),
                  "last-month": ("DAY", "%Y-%m-%d"), "daily": ("HOUR", "%H:00")}


def _history(store: Store, period: str, projects: str | list[str] | None = None) -> list[dict]:
    """Usage over time in local months, days or hours."""
    where, params = _scope(period, projects)
    return [dict(row) for row in store.db.execute(
        f"""SELECT strftime('{_HISTORY_STEPS[period][1]}', datetime(u.timestamp), 'localtime') AS step,
                   SUM(u.total_tokens) AS total_tokens, {_COST_COLUMNS}
            FROM usage_records u JOIN sessions s ON s.agent=u.agent AND s.session_id=u.session_id
            WHERE step IS NOT NULL{where} GROUP BY step HAVING SUM(u.total_tokens) > 0 ORDER BY step""", params)]


def _print_history(store: Store, period: str, project_id: str | None = None) -> None:
    """The history as a table, with a bar for the tokens."""
    rows = _history(store, period, project_id)
    if not rows:
        print("No usage in this period.")
        return
    most = max(row["total_tokens"] for row in rows)
    _print_table((_HISTORY_STEPS[period][0], "TOTAL", "COST", ""), [
        (row["step"], _human(row["total_tokens"]), _cost_cell(row), _bar(row["total_tokens"], most)) for row in rows])


def _scope(period: str, projects: str | list[str] | tuple[str, str] | None) -> tuple[str, list[str]]:
    """The period, and one project, several, one session as (agent, id), or (None) all usage."""
    where, params = _where_period(period)
    if isinstance(projects, tuple):
        return f"{where} AND s.agent=? AND s.session_id=?", [*params, *projects]
    if projects is None:
        return where, params
    ids = [projects] if isinstance(projects, str) else projects
    return f"{where} AND s.project_id IN ({','.join('?' * len(ids))})", [*params, *ids]


_PAUSE = 300  # seconds without a call that count as a break; matches Claude Code's own turn times


def _hours(store: Store, period: str, key: str,
           projects: str | list[str] | None = None) -> dict[str, tuple[float, float]]:
    """Per key (an SQL expression): hours in which any agent worked, and the hours of every agent
    and subagent added up. Time between two calls counts when it is shorter than a break."""
    where, params = _scope(period, projects)
    rows = store.db.execute(
        f"""SELECT key, start, at FROM (
              SELECT key, at, LAG(at) OVER (PARTITION BY key, agent, session_id, thread ORDER BY at) AS start
              FROM (SELECT {key} AS key, u.agent, u.session_id, COALESCE(u.thread, '') AS thread,
                           ROUND(julianday(u.timestamp) * 86400, 3) AS at
                    FROM usage_records u JOIN sessions s ON s.agent=u.agent AND s.session_id=u.session_id
                    WHERE u.total_tokens > 0 AND u.timestamp IS NOT NULL{where}))
            WHERE at - start <= {_PAUSE} ORDER BY key, start""", params)
    hours, last, covered = {}, None, 0.0
    for key, start, end in rows:
        if key != last:
            last, covered = key, 0.0
        project, agents = hours.get(key, (0.0, 0.0))
        hours[key] = project + max(0.0, end - max(start, covered)) / 3600, agents + (end - start) / 3600
        covered = max(covered, end)
    return hours


# The tokens a call sent. Only Codex counts the cached ones as input too.
_PROMPT = """(COALESCE(u.input_tokens, 0) + CASE u.agent WHEN 'codex' THEN 0
              ELSE COALESCE(u.cache_read_tokens, 0) + COALESCE(u.cache_write_tokens, 0) END)"""


def _expired_caches(store: Store, where: str, params: list[str]) -> dict[int, float]:
    """Calls (by rowid) that had to send the chat again after a pause, and what that cost over reading it
    from the cache."""
    rows = store.db.execute(
        f"""SELECT u.id, u.agent, u.model, u.prompt - u.cache_read_tokens AS sent,
                   COALESCE(u.cost_input, 0) + COALESCE(u.cost_cache_write, 0) AS cost FROM (
              SELECT *, LAG(model) OVER thread AS last_model, LAG(timestamp) OVER thread AS last_timestamp,
                     LAG(prompt) OVER thread AS last_prompt
              FROM (SELECT u.rowid AS id, u.*, {_PROMPT} AS prompt FROM usage_records u
                    WHERE thread IS NOT NULL AND model <> '<synthetic>')
              WINDOW thread AS (PARTITION BY agent, session_id, thread ORDER BY datetime(timestamp), id)) u
            JOIN sessions s ON s.agent=u.agent AND s.session_id=u.session_id
            WHERE u.model=u.last_model AND u.cost_cache_read IS NOT NULL
              AND u.prompt - u.cache_read_tokens > 0.5 * u.last_prompt AND u.cache_read_tokens < 0.5 * u.last_prompt
              AND (julianday(u.timestamp) - julianday(u.last_timestamp)) * 86400 >
                  CASE WHEN u.cache_write_1h_tokens > 0 THEN 3600 ELSE 300 END{where}""", params).fetchall()
    # Models without a list price here: what reading them from the cache cost elsewhere in the history.
    paid = {(row["agent"], row["model"]): row["price"] for row in store.db.execute(
        """SELECT agent, model, SUM(cost_cache_read) / SUM(cache_read_tokens) AS price FROM usage_records
           WHERE cost_cache_read > 0 GROUP BY agent, model""")} if rows else {}
    expired = {}
    for row in rows:
        prices = _claude_prices(row["model"]) or _other_prices(row["model"])
        price = prices[2] / 1e6 if prices else paid.get((row["agent"], row["model"]))
        if price is not None and row["cost"] > row["sent"] * price:
            expired[row["id"]] = row["cost"] - row["sent"] * price
    return expired


def _why(store: Store, period: str, projects: str | list[str] | None = None) -> dict | None:
    """What the known costs were spent on: parts that add up, causes that overlap, and what to know about them."""
    where, params = _scope(period, projects)
    source = f"""FROM usage_records u JOIN sessions s ON s.agent=u.agent AND s.session_id=u.session_id
                 WHERE u.cost_total IS NOT NULL{where}"""
    row = store.db.execute(
        f"""SELECT SUM(u.cost_total) AS total, MAX(u.cost_provenance='estimated') AS estimated,
                   SUM(u.cost_cache_read) AS read, SUM(u.cost_cache_write) AS written,
                   SUM(u.cost_output) AS output, SUM(u.cost_input) AS input,
                   SUM(CASE WHEN {_PROMPT} > 100000 AND u.cache_read_tokens > 0 THEN u.cost_cache_read
                       * MIN(u.cache_read_tokens, {_PROMPT} - 100000) / u.cache_read_tokens END) AS long,
                   SUM(CASE WHEN u.thread <> '' THEN u.cost_total END) AS subagents,
                   COALESCE(SUM(CASE WHEN u.thread IS NOT NULL THEN u.cost_total END), 0) AS known
            {source}""", params).fetchone()
    if (row["total"] or 0) < 0.005:
        return None
    pauses = _expired_caches(store, where, params)
    expired, expired_cost = len(pauses), sum(pauses.values())
    kinds = [("Reading the chat so far from the cache", row["read"]), ("Storing the chat in the cache", row["written"]),
             ("Answers and thinking", row["output"]), ("Input outside the cache", row["input"])]
    kinds.append(("Not broken down", row["total"] - sum(cost or 0 for _name, cost in kinds)))
    # Subagents and pauses have their share of the cost for which they are known.
    causes = [("Rereading chats beyond 100k tokens", row["long"]), ("Subagents", row["subagents"], row["known"]),
              (f"Cache expired in a pause ({expired}x)", expired_cost, row["known"])]
    shown = lambda parts: [(name, f"{'≈' if row['estimated'] else ''}${cost:,.2f}", cost / (whole[0] if whole else row["total"]))
                           for name, cost, *whole in parts if cost and cost >= 0.005]
    notes = []
    if expired_cost >= 0.005:
        notes.append("After a long pause, a new chat costs less than continuing a long one.")
    if row["known"] < 0.005:
        notes.append("Subagents and pauses aren't known for this period.")
    elif row["total"] - row["known"] >= 0.005:
        notes.append(f"Subagents and pauses are known for {row['known'] / row['total']:.0%} of the cost; "
                     "their shares are of that part.")
    return {"parts": shown(kinds), "causes": shown(causes), "notes": notes}


def _print_why(store: Store, period: str, project_id: str | None = None) -> bool:
    """Returns whether there was anything to show."""
    why = _why(store, period, project_id)
    if not why:
        return False
    for n, (header, parts) in enumerate((("SPENT ON", why["parts"]), ("OF THAT", why["causes"]))):
        if parts:
            print(end="\n" if n else "")
            _print_table((header, "COST", "SHARE", ""),
                         [(name, cost, f"{share:.0%}", _bar(share, 1)) for name, cost, share in parts])
    for note in why["notes"]:
        print(note)
    return True


def _sessions(store: Store, period: str, project_id: str) -> list[dict]:
    """The ten costliest sessions of a project."""
    where, params = _scope(period, project_id)
    rows = [dict(row) for row in store.db.execute(
        f"""SELECT s.agent, s.session_id, s.branch, SUM(u.total_tokens) AS total_tokens, {_COST_COLUMNS},
                   strftime('%Y-%m-%d %H:%M', MAX(datetime(u.timestamp)), 'localtime') AS last_used
            FROM usage_records u JOIN sessions s ON s.agent=u.agent AND s.session_id=u.session_id
            WHERE 1{where} GROUP BY s.agent, s.session_id HAVING SUM(u.total_tokens) > 0
            ORDER BY COALESCE(SUM(u.cost_total), 0) DESC, total_tokens DESC LIMIT 10""", params)]
    for row in rows:
        row["model"] = store.db.execute(
            """SELECT model FROM usage_records WHERE agent=? AND session_id=?
               GROUP BY model ORDER BY SUM(total_tokens) DESC LIMIT 1""", (row["agent"], row["session_id"])).fetchone()[0]
    hours = _hours(store, period, "u.agent || ' ' || u.session_id", project_id)
    for row in rows:
        row["hours"] = hours.get(f"{row['agent']} {row['session_id']}", (0, 0))[0]
    return rows


def _print_sessions(store: Store, period: str, project_id: str) -> None:
    clip = lambda text: text if len(text) <= 28 else text[:27] + "…"
    _print_table(("COSTLIEST SESSIONS", "AGENT", "MODEL", "BRANCH", "TOTAL", "COST", "HOURS"), [
        (row["last_used"], row["agent"], row["model"] or "?", clip(row["branch"] or "-"),
         _human(row["total_tokens"]), _cost_cell(row), f"{row['hours']:.1f}")
        for row in _sessions(store, period, project_id)], left=4)


def _export(store: Store, period: str, tabs: bool, decimal_comma: bool) -> None:
    """One CSV row per month and project."""
    where, params = _where_period(period)
    out = csv.writer(sys.stdout, delimiter="\t" if tabs else ";" if decimal_comma else ",", lineterminator="\n")
    out.writerow(("month", "project", "repository", "total_tokens", "input_tokens", "output_tokens",
                  "cache_read_tokens", "cache_write_tokens", "cost_usd", "tokens_without_price", "hours", "agent_hours"))
    number = lambda value, digits: f"{value:.{digits}f}".replace(".", "," if decimal_comma else ".")
    hours = _hours(store, period, "strftime('%Y-%m', datetime(u.timestamp), 'localtime') || COALESCE(s.project_id, '')")
    rows = store.db.execute(
        f"""SELECT strftime('%Y-%m', datetime(u.timestamp), 'localtime') AS month, s.project_id,
                   SUM(u.total_tokens), SUM(u.input_tokens), SUM(u.output_tokens), SUM(u.cache_read_tokens),
                   SUM(u.cache_write_tokens), SUM(u.cost_total),
                   SUM(CASE WHEN u.cost_total IS NULL THEN u.total_tokens ELSE 0 END)
            FROM usage_records u JOIN sessions s ON s.agent=u.agent AND s.session_id=u.session_id
            WHERE month IS NOT NULL{where} GROUP BY month, s.project_id HAVING SUM(u.total_tokens) > 0
            ORDER BY month, SUM(u.cost_total) DESC, SUM(u.total_tokens) DESC""", params).fetchall()
    for month, project_id, *tokens, cost, unpriced in rows:
        out.writerow((month, _project_name(store, project_id) if project_id else "(no project)",
                      _repository(store, project_id), *tokens,
                      "" if cost is None else number(cost, 2), unpriced,
                      *(number(value, 1) for value in hours.get(month + (project_id or ""), (0, 0)))))


def _repository(store: Store, project_id: str | None) -> str | None:
    row = store.db.execute(
        """SELECT value FROM (SELECT value, 0 AS rank, '' AS seen FROM aliases WHERE project_id=:id AND kind='git-remote'
                              UNION ALL SELECT path, 1, last_seen FROM locations WHERE project_id=:id)
           ORDER BY rank, seen DESC, value LIMIT 1""", {"id": project_id}).fetchone()
    return row and row[0]


def _print_projects(store: Store, period: str, show_all: bool, show_open: bool) -> None:
    projects, filtered = _visible_projects(store, show_all, show_open)
    _print_period(store, period, projects)
    rows = []
    for project in projects:
        totals = _totals(store, project["id"], period)
        usage = totals[0] if totals else {}
        rows.append((usage.get("total_tokens", 0), [project["name"]], usage, project["id"]))
    rows.sort(key=lambda item: -(item[0] or 0))
    hours = _hours(store, period, "s.project_id")
    _print_pretty(["PROJECT"], ["1;36"], [row[:3] for row in rows],
                  [hours.get(row[3], (0, 0)) for row in rows])
    _footer(filtered, not rows, show_open)


_TOKEN_KEYS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "total_tokens")


def _real_usage(row: dict) -> bool:
    """Skip Claude Code <synthetic> placeholders and rows whose source recorded no tokens."""
    return row["model"] != "<synthetic>" and any(row[key] for key in _TOKEN_KEYS)


def _print_models(store: Store, period: str, show_all: bool, show_open: bool) -> None:
    projects, filtered = _visible_projects(store, show_all, show_open)
    _print_period(store, period, projects)
    rows = [(row["total_tokens"], [project["name"], row["agent"], row["model"] or "?"], row)
            for project in projects for row in _totals(store, project["id"], period, True)
            if _real_usage(row)]
    rows.sort(key=lambda item: (item[1][0], -(item[0] or 0)))
    _print_pretty(["PROJECT", "AGENT", "MODEL"], ["1;36", "34", "37"], rows)
    _footer(filtered, not rows, show_open)


def _print_project(store: Store, project: dict, period: str) -> None:
    totals = _totals(store, project["id"], period)
    usage = totals[0] if totals else {}
    _print_period(store, period, [project])
    _print_pretty(["PROJECT"], ["1;36"], [(0, [project["name"]], usage)],
                  hours=[_hours(store, period, "s.project_id", project["id"]).get(project["id"], (0, 0))])
    models = [(row["total_tokens"], [row["agent"], row["model"] or "?"], row)
              for row in _totals(store, project["id"], period, True) if _real_usage(row)]
    if models:
        models.sort(key=lambda item: -(item[0] or 0))
        print()
        _print_pretty(["AGENT", "MODEL"], ["34", "37"], models)
        print()
        if _print_why(store, period, project["id"]):
            print()
        _print_sessions(store, period, project["id"])
        print()
        if skills := _skills(store, period, project["id"]):
            _print_table(("SKILL", "USES", "TOTAL", "COST"), [
                (row["key"], row["uses"], _human(row["total_tokens"]), _cost_cell(row)) for row in skills])
            print()
        _print_history(store, period, project["id"])


def _grouped(store: Store, period: str, key: str, projects: str | list[str] | None) -> list[dict]:
    """Usage per key (an SQL expression), costliest first."""
    where, params = _scope(period, projects)
    return [dict(row) for row in store.db.execute(
        f"""SELECT {key} AS key, u.agent, u.model, {', '.join(f'SUM(u.{column}) AS {column}' for column in _TOKEN_KEYS)},
                   SUM(CASE WHEN u.cost_total IS NULL THEN u.total_tokens END) AS unpriced_tokens, {_COST_COLUMNS}
            FROM usage_records u JOIN sessions s ON s.agent=u.agent AND s.session_id=u.session_id
            WHERE 1{where} GROUP BY 1 HAVING SUM(u.total_tokens) > 0
            ORDER BY COALESCE(SUM(u.cost_total), 0) DESC, SUM(u.total_tokens) DESC""", params)]


# Only Claude Code writes plugin:skill; without the plugin, the skill has one name for every agent.
_SKILL_NAME = "substr(u.skill, instr(u.skill, ':') + 1)"


def _skills(store: Store, period: str, projects: str | list[str] | None) -> list[dict]:
    """Skills with their uses and the usage put down to them, costliest first."""
    where, params = _scope(period, projects)
    uses = dict(store.db.execute(
        f"""SELECT {_SKILL_NAME}, COUNT(*) FROM skill_uses u JOIN sessions s ON s.agent=u.agent AND s.session_id=u.session_id
            WHERE 1{where} GROUP BY 1 ORDER BY 2 DESC, 1""", params).fetchall())
    rows = [row for row in _grouped(store, period, _SKILL_NAME, projects) if row["key"]]
    # Of skills loaded together, only the last one has the usage put down to it.
    rows += [{"key": skill, **dict.fromkeys(_TOKEN_KEYS), "cost_total": None, "unpriced": 0}
             for skill in uses if skill not in {row["key"] for row in rows}]
    return [{**row, "uses": str(uses.get(row["key"], "?"))} for row in rows]


def _day(iso: str, year: bool = True) -> str:
    day = datetime.fromisoformat(iso)
    return f"{day.day} {day:%b %Y}" if year else f"{day.day} {day:%b}"


def _columns(period: str, first: str, last: str, rows: list[dict]) -> list[dict]:
    """The history with its empty months, days or hours, and a label under some of them."""
    if period == "daily":
        steps = [(f"{hour:02}:00", f"{hour:02}:00", hour % 6 == 0) for hour in range(24)]
    elif period == "all-time":
        year, month, steps = int(first[:4]), int(first[5:7]), []
        while f"{year}-{month:02}" <= last[:7]:
            start = datetime(year, month, 1)
            steps.append((f"{start:%Y-%m}", f"{start:%b}", f"{start:%B %Y}"))
            year, month = year + month // 12, month % 12 + 1
        every = -(-len(steps) // 12)
        steps = [(step, label, n % every == 0, name) for n, (step, label, name) in enumerate(steps)]
    else:
        days = (datetime.fromisoformat(last) - datetime.fromisoformat(first)).days + 1
        dates = [datetime.fromisoformat(first) + timedelta(days=n) for n in range(days)]
        steps = [(f"{day:%Y-%m-%d}", str(day.day), day.day % 7 == 1, f"{day:%A}, {day.day} {day:%B}") for day in dates]
    usage = {row["step"]: row for row in rows}
    priced = any(row["cost_total"] for row in rows)
    size = lambda row: (row["cost_total"] or 0) if priced else row["total_tokens"]
    most = max(map(size, rows), default=0)
    columns = []
    for step, label, labelled, *name in steps:
        row = usage.get(step)
        columns.append({"label": label if labelled else "", "name": name[0] if name else label,
                        "size": size(row) / most if row and most else 0,
                        "cost": _cost_cell(row) if row else "", "tokens": _human(row["total_tokens"]) if row else ""})
    return columns


def _last_row(path: Path, kind: str) -> dict:
    """The last row of a type in a session file, without parsing the others."""
    try:
        with path.open("rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
            at = data.rfind(b'"type":"%s"' % kind.encode())
            if at < 0:
                return {}
            end = data.find(b"\n", at)
            return json.loads(data[data.rfind(b"\n", 0, at) + 1:end if end >= 0 else len(data)])
    except (OSError, ValueError):  # ValueError: empty, or not complete yet
        return {}


def _query_file(path: Path, sql: str, *params) -> sqlite3.Row | tuple | None:
    try:
        db = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=1)
        try:
            return db.execute(sql, params).fetchone()
        finally:
            db.close()
    except sqlite3.Error:
        return None


_RESUME = {"claude": "claude --resume", "codex": "codex resume", "pi": "pi --session",
           "antigravity": "agy --conversation", "opencode": "opencode --session"}


def _session_source(store: Store, agent: str, session_id: str) -> tuple[str | None, bool]:
    """The title the agent gave a session, read where the agent keeps it and never stored; and whether it still exists."""
    if agent == "opencode":
        row = _query_file(_opencode_database(), "SELECT title FROM session_v2 WHERE id=?", session_id)
        return row and row[0] or None, row is not None
    if agent == "antigravity":
        row = _query_file(Path.home() / ".gemini/antigravity-cli/conversation_summaries.db",
                          "SELECT title FROM conversation_summaries WHERE conversation_id=?", session_id)
        return row and row[0] or None, row is not None
    path = next((Path(path) for (path,) in store.db.execute("SELECT path FROM read_files WHERE substr(path, ?)=?",
                 (-len(session_id) - 6, f"{session_id}.jsonl"))), None)
    if not path or not path.exists():
        return None, False
    if agent == "claude":
        title = _last_row(path, "custom-title").get("customTitle") or _last_row(path, "ai-title").get("aiTitle")
    elif agent == "pi":
        title = _last_row(path, "session_info").get("name")
    else:
        names = _read_jsonl(Path.home() / ".codex/session_index.jsonl")[0]
        title = next((row.get("thread_name") for row in reversed(names) if row.get("id") == session_id), None)
    return title or None, True


def _moment(at: float, year: bool) -> str:
    day = datetime.fromtimestamp(at)
    return f"{_day(day.isoformat(), year)}, {day:%H:%M}"


def _span(seconds: float) -> str:
    minutes = round(seconds / 60)
    return f"{minutes} min" if minutes < 60 else f"{minutes / 60:.1f} h" if minutes < 1440 else f"{minutes / 1440:.1f} days"


def _timeline(store: Store, period: str, session: tuple[str, str]) -> tuple[list[dict], list[dict], int]:
    """A session as stretches of work between its pauses, as columns of equally many calls, and how many that is."""
    where, params = _scope(period, session)
    calls = [dict(row) for row in store.db.execute(
        f"""SELECT u.rowid AS id, (julianday(u.timestamp) - 2440587.5) * 86400 AS at, u.cost_total, u.total_tokens,
                   {_PROMPT} AS prompt, COALESCE(u.thread, '') = '' AS main
            FROM usage_records u JOIN sessions s ON s.agent=u.agent AND s.session_id=u.session_id
            WHERE u.total_tokens > 0 AND u.timestamp IS NOT NULL{where} ORDER BY at, id""", params)]
    if not calls:
        return [], [], 0
    expired = _expired_caches(store, where, params)
    year = datetime.fromtimestamp(calls[0]["at"]).year != datetime.fromtimestamp(calls[-1]["at"]).year
    priced = any(call["cost_total"] for call in calls)
    estimated = store.db.execute(
        f"""SELECT MAX(u.cost_provenance='estimated') FROM usage_records u
            JOIN sessions s ON s.agent=u.agent AND s.session_id=u.session_id WHERE 1{where}""", params).fetchone()[0]
    money = lambda cost: f"{'≈' if estimated else ''}${cost:,.2f}"

    def summed(part: list[dict]) -> dict:
        costs = [call["cost_total"] for call in part if call["cost_total"] is not None]
        chat = next((call["prompt"] for call in reversed(part) if call["main"]), None)
        again = sum(expired.get(call["id"], 0) for call in part)
        return {"cost": money(sum(costs)) if costs else "?", "partial": 0 < len(costs) < len(part),
                "tokens": _human(sum(call["total_tokens"] for call in part)),
                "chat": _human(chat) if chat is not None else "", "expired": money(again) if again >= 0.005 else ""}

    starts = [n for n, call in enumerate(calls) if not n or call["at"] - calls[n - 1]["at"] > _PAUSE]
    stretches = []
    for start, end in zip(starts, [*starts[1:], len(calls)]):
        part = calls[start:end]
        stretches.append({"name": _moment(part[0]["at"], year), "calls": str(len(part)),
                          "pause": _span(part[0]["at"] - calls[start - 1]["at"]) if start else "",
                          "worked": _span(part[-1]["at"] - part[0]["at"]), **summed(part)})
    each = -(-len(calls) // 40)
    parts = [calls[n:n + each] for n in range(0, len(calls), each)]
    size = lambda part: sum((call["cost_total"] or 0) if priced else call["total_tokens"] for call in part)
    most, every, columns = max(map(size, parts)), -(-len(parts) // 5), []
    for n, part in enumerate(parts):
        columns.append({"name": _moment(part[0]["at"], year), "size": size(part) / most,
                        "label": _moment(part[0]["at"], False) if n % every == 0 else "", **summed(part)})
    return stretches, columns, each


def _report(store: Store, period: str, projects: str | list[str] | tuple[str, str] | None, name: str | None) -> dict:
    """Everything the dialog shows for one project, some, one session, or (None) all usage. Numbers come as they are shown."""
    first, last = _dates(store, period, projects)
    total = next(iter(_grouped(store, period, "''", projects)), None)
    report = {"name": name, "project": isinstance(projects, str), "total": None}
    if not total:
        return report
    known = total["cost_total"] or 0
    cached = (total["cache_read_tokens"] or 0) + (total["cache_write_tokens"] or 0)

    def shown(row: dict, **more) -> dict:
        whole, part = (known, row["cost_total"]) if known else (total["total_tokens"], row["total_tokens"])
        tokens, given, written, cache, _cost = _usage_cells(row)
        return {"tokens": tokens, "input": given, "output": written, "cache": cache, "share": (part or 0) / whole,
                "cost": _cost_cell({**row, "unpriced": 0}), "partial": bool(row["unpriced"] and row["cost_total"] is not None),
                **more}

    def worked(pair: tuple[float, float]) -> dict:
        return {"hours": f"{pair[0]:.1f}", "agent_hours": f"{pair[1]:.1f}"}

    history = _history(store, period, projects)
    skills = _skills(store, period, projects)
    counted = sorted((row for row in skills if row["uses"] != "?"), key=lambda row: -int(row["uses"]))
    uses = sum(int(row["uses"]) for row in counted)
    report |= {
        "total": shown(total, **worked(_hours(store, period, "''", projects).get("", (0, 0))),
                       cached=f"{cached / total['total_tokens']:.0%}", unpriced_tokens=_human(total["unpriced_tokens"] or 0)),
        "dates": f"{datetime.fromisoformat(first):%B %Y}" if period in ("monthly", "last-month")
                 else _day(first) if first == last else f"{_day(first, first[:4] != last[:4])} to {_day(last)}",
        "columns": _columns(period, first, last, history),
        "by": {"MONTH": "month", "DAY": "day", "HOUR": "hour"}[_HISTORY_STEPS[period][0]],
        "measure": "Cost" if any(row["cost_total"] for row in history) else "Tokens",
        "models": [shown(row, name=row["model"] or "?", agent=row["agent"])
                   for row in _grouped(store, period, "u.agent || ' ' || COALESCE(u.model, '')", projects)],
        "skills": [shown(row, name=row["key"], uses=row["uses"]) for row in skills],
        "top_skills": [shown(row, name=row["key"], uses=row["uses"]) | {"share": int(row["uses"]) / uses}
                       for row in counted[:10]],
        "why": _why(store, period, projects),
    }
    if isinstance(projects, tuple):
        agent, session_id = projects
        title, exists = _session_source(store, agent, session_id)
        cwd, branch = store.db.execute("SELECT cwd, branch FROM sessions WHERE agent=? AND session_id=?", projects).fetchone()
        stretches, columns, each = _timeline(store, period, projects)
        resume = f"{_RESUME[agent]} {shlex.quote(session_id)}"
        report |= {"name": title or "Untitled session", "session": {
                       "agent": agent, "branch": branch or "",
                       "resume": (f"cd {shlex.quote(cwd)} && {resume}" if cwd else resume) if exists else ""},
                   "stretches": stretches, "columns": columns, "by": "call" if each == 1 else f"{each} calls"}
    elif report["project"]:
        report["sessions"] = [
            {"id": f"{row['agent']}:{row['session_id']}",
             "name": _session_source(store, row["agent"], row["session_id"])[0] or row["branch"] or "Untitled session",
             "last_used": f"{_day(row['last_used'], row['last_used'][:4] != last[:4])}, {row['last_used'][11:]}", "agent": row["agent"], "model": row["model"] or "?", "branch": row["branch"] or "",
             "tokens": _human(row["total_tokens"]), "cost": _cost_cell({**row, "unpriced": 0}),
             "partial": bool(row["unpriced"] and row["cost_total"] is not None), "hours": f"{row['hours']:.1f}"}
            for row in _sessions(store, period, projects)]
    else:
        hours = _hours(store, period, "s.project_id", projects)
        report["projects"] = [
            shown(row, id=row["key"], name=_project_name(store, row["key"]) if row["key"] else "No project",
                  **worked(hours.get(row["key"], (0, 0))))
            for row in _grouped(store, period, "s.project_id", projects)]
    return report


SOURCES = ("codex", "claude", "pi", "antigravity", "opencode")


def _add_period(parser: argparse.ArgumentParser) -> None:
    periods = parser.add_mutually_exclusive_group()
    periods.add_argument("--daily", dest="period", action="store_const", const="daily")
    periods.add_argument("--monthly", dest="period", action="store_const", const="monthly")
    periods.add_argument("--last-month", dest="period", action="store_const", const="last-month")
    periods.add_argument("--all-time", dest="period", action="store_const", const="all-time")
    parser.set_defaults(period="all-time")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Persistent local AI usage by project")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("projects", "current", "models", "history", "why", "export"):
        _add_period(commands.add_parser(name))
    for name in ("projects", "models"):
        scope = commands.choices[name].add_mutually_exclusive_group()
        scope.add_argument("--all-projects", action="store_true")
        scope.add_argument("--open-projects", action="store_true", help="only projects open in Herdr (default inside Herdr)")
    commands.choices["export"].add_argument("--tabs", action="store_true", help="tab-separated, for pasting")
    commands.choices["export"].add_argument("--decimal-comma", action="store_true",
                                            help="12,34 and semicolons, as Excel expects in many languages")
    report = commands.add_parser("report", help="one report as JSON, for the dialog")
    _add_period(report)
    scope = report.add_mutually_exclusive_group(required=True)
    scope.add_argument("--current", action="store_true")
    scope.add_argument("--open", action="store_true")
    scope.add_argument("--all", action="store_true")
    scope.add_argument("--project", metavar="ID")
    scope.add_argument("--session", metavar="AGENT:ID")
    project = commands.add_parser("project")
    project.add_argument("name")
    _add_period(project)
    collect = commands.add_parser("collect")
    for source in SOURCES:
        collect.add_argument(f"--{source}", action="append", metavar="PATH")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        with Store() as store:
            if args.command == "collect":
                supplied = {name: getattr(args, name) for name in SOURCES
                            if getattr(args, name) is not None}
                print(json.dumps(collect_all(store, supplied or None), sort_keys=True))
            elif args.command == "projects":
                _print_projects(store, args.period, args.all_projects, args.open_projects)
            elif args.command == "models":
                _print_models(store, args.period, args.all_projects, args.open_projects)
            elif args.command == "history":
                _print_period(store, args.period)
                _print_history(store, args.period)
            elif args.command == "why":
                _print_period(store, args.period)
                if not _print_why(store, args.period):
                    print("No usage with a known cost in this period.")
            elif args.command == "report":
                if args.open:
                    projects, name = [p["id"] for p in _visible_projects(store, False, True)[0]], None
                elif args.all:
                    projects = name = None
                elif args.session:
                    projects, name = tuple(args.session.split(":", 1)), None
                    if not store.db.execute("SELECT 1 FROM sessions WHERE agent=? AND session_id=?", projects + ("",) * (2 - len(projects))).fetchone():
                        raise ValueError(f"unknown session: {args.session}")
                else:
                    projects = args.project or store.resolve_project(Path.cwd())
                    name = _project_name(store, projects)
                print(json.dumps(_report(store, args.period, projects, name)))
            elif args.command == "export":
                _export(store, args.period, args.tabs, args.decimal_comma)
            else:
                project = (_select_project(store, args.name) if args.command == "project"
                           else {"id": store.resolve_project(Path.cwd())})
                project.setdefault("name", _project_name(store, project["id"]))
                _print_project(store, project, args.period)
    except (IdentityConflict, ValueError) as error:
        print(f"burnlog: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
