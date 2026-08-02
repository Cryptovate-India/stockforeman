"""SQLite persistence layer for the admin console.

Stores routine definitions (each with its own URL, token, cron, timezone) and
a history of routine runs. The DB file lives at ``/app/data/admin.db`` (mounted
Azure Files share in production) so settings and run history survive restarts
and redeploys.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from typing import Any

DEFAULT_DB_PATH = "/app/data/admin.db"

DEFAULT_TIMEZONE = "Asia/Kolkata"
DEFAULT_CRON = "*/10 9-14 * * mon-fri;0,10,20,30 15 * * mon-fri"


class Store:
    """Thread-safe SQLite store for routines and run history."""

    def __init__(self, db_path: str | None = None):
        self.db_path = db_path or os.environ.get("ADMIN_DB_PATH", DEFAULT_DB_PATH)
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        self._lock = threading.Lock()
        # Azure Files (SMB) has weak file-locking semantics. Use a generous
        # busy timeout so concurrent readers/writers wait instead of failing
        # immediately with "database is locked". Also retry the initial
        # schema setup a few times in case a stale lock is being released.
        self._conn = sqlite3.connect(
            self.db_path,
            check_same_thread=False,
            timeout=30.0,
            isolation_level=None,  # autocommit; explicit BEGIN/COMMIT below
        )
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA busy_timeout = 30000")
            self._conn.execute("PRAGMA journal_mode = TRUNCATE")
            self._conn.execute("PRAGMA synchronous = NORMAL")
            self._init_with_retry()
            self._migrate_runs()
            self._seed_default_routine()

    def _init_with_retry(self, attempts: int = 20, delay: float = 10.0) -> None:
        """Run schema init with retries to survive transient SMB lock errors.

        Azure Files (SMB) can hold stale locks for a while after a container
        stops. Retry for up to ~3 minutes so a rolling deploy doesn't crash
        the new revision while the old one is still shutting down.
        """
        last_exc: Exception | None = None
        for i in range(attempts):
            try:
                self._init_schema()
                return
            except sqlite3.OperationalError as exc:
                last_exc = exc
                if "locked" in str(exc).lower():
                    print(
                        f"WARNING: SQLite DB locked (attempt {i + 1}/{attempts}), "
                        f"retrying in {delay}s...",
                        flush=True,
                    )
                    time.sleep(delay)
                    continue
                raise
        raise last_exc  # type: ignore[misc]

    # ------------------------------------------------------------------
    # Schema
    # ------------------------------------------------------------------
    def _init_schema(self) -> None:
        cur = self._conn.cursor()
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS routines (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                name            TEXT NOT NULL,
                routine_url     TEXT NOT NULL,
                routine_token   TEXT NOT NULL,
                cron_expression TEXT NOT NULL,
                timezone        TEXT NOT NULL DEFAULT 'Asia/Kolkata',
                extra_text      TEXT NOT NULL DEFAULT '',
                enabled         INTEGER NOT NULL DEFAULT 1,
                created_at      REAL NOT NULL,
                updated_at      REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS runs (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                routine_id     INTEGER NOT NULL,
                routine_name   TEXT NOT NULL,
                triggered_at   REAL NOT NULL,
                trigger_type   TEXT NOT NULL,      -- 'scheduled' | 'manual'
                status         TEXT NOT NULL,      -- 'fired' | 'error'
                http_status    INTEGER,
                response_payload TEXT,
                run_id         TEXT,
                error_message  TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_runs_triggered_at
                ON runs (triggered_at DESC);
            CREATE INDEX IF NOT EXISTS idx_runs_routine_id
                ON runs (routine_id);
            """
        )
        self._conn.commit()

    def _migrate_runs(self) -> None:
        """If a legacy runs table exists without routine columns, recreate it."""
        cur = self._conn.cursor()
        cols = [row["name"] for row in cur.execute("PRAGMA table_info(runs)")]
        if "routine_id" not in cols:
            print(
                "WARNING: migration: recreating runs table "
                "(new routine_id/routine_name columns).",
                flush=True,
            )
            cur.execute("DROP TABLE runs")
            cur.execute(
                """
                CREATE TABLE runs (
                    id             INTEGER PRIMARY KEY AUTOINCREMENT,
                    routine_id     INTEGER NOT NULL,
                    routine_name   TEXT NOT NULL,
                    triggered_at   REAL NOT NULL,
                    trigger_type   TEXT NOT NULL,
                    status         TEXT NOT NULL,
                    http_status    INTEGER,
                    response_payload TEXT,
                    run_id         TEXT,
                    error_message  TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_runs_triggered_at
                    ON runs (triggered_at DESC);
                CREATE INDEX IF NOT EXISTS idx_runs_routine_id
                    ON runs (routine_id);
                """
            )
            self._conn.commit()

    def _seed_default_routine(self) -> None:
        """On first boot, if no routines exist, seed one from legacy env vars."""
        cur = self._conn.cursor()
        cur.execute("SELECT COUNT(*) AS n FROM routines")
        if cur.fetchone()["n"] > 0:
            return

        url = os.environ.get(
            "CLAUDE_ROUTINE_URL",
            "https://api.anthropic.com/v1/claude_code/routines/"
            "trig_01EEvbdi88evHYFApjuGTUaq/fire",
        )
        token = os.environ.get("CLAUDE_ROUTINE_TOKEN", "")
        cron = os.environ.get("CRON_EXPRESSION", DEFAULT_CRON)
        tz = os.environ.get("ROUTINE_TIMEZONE", DEFAULT_TIMEZONE)
        extra = os.environ.get(
            "ROUTINE_EXTRA_TEXT", "Scheduled trigger from Groww MCP container."
        )
        flag = os.environ.get("ROUTINE_SCHEDULER_ENABLED", "true").strip().lower()
        enabled = 0 if flag in ("0", "false", "no", "off") else 1

        now = time.time()
        cur.execute(
            """
            INSERT INTO routines
                (name, routine_url, routine_token, cron_expression, timezone,
                 extra_text, enabled, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "Default Routine",
                url,
                token,
                cron,
                tz,
                extra,
                enabled,
                now,
                now,
            ),
        )
        self._conn.commit()

    # ------------------------------------------------------------------
    # Routines CRUD
    # ------------------------------------------------------------------
    def list_routines(self) -> list[dict[str, Any]]:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT * FROM routines ORDER BY created_at ASC")
            return [dict(r) for r in cur.fetchall()]

    def get_routine(self, routine_id: int) -> dict[str, Any] | None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT * FROM routines WHERE id = ?", (routine_id,))
            row = cur.fetchone()
            return dict(row) if row else None

    def add_routine(
        self,
        name: str,
        routine_url: str,
        routine_token: str,
        cron_expression: str,
        timezone: str = DEFAULT_TIMEZONE,
        extra_text: str = "",
        enabled: bool = True,
    ) -> int:
        with self._lock:
            cur = self._conn.cursor()
            now = time.time()
            cur.execute(
                """
                INSERT INTO routines
                    (name, routine_url, routine_token, cron_expression,
                     timezone, extra_text, enabled, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    name,
                    routine_url,
                    routine_token,
                    cron_expression,
                    timezone,
                    extra_text,
                    1 if enabled else 0,
                    now,
                    now,
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def update_routine(self, routine_id: int, **fields: Any) -> None:
        allowed = {
            "name",
            "routine_url",
            "routine_token",
            "cron_expression",
            "timezone",
            "extra_text",
            "enabled",
        }
        sets = {k: v for k, v in fields.items() if k in allowed}
        if not sets:
            return
        sets["updated_at"] = time.time()
        assignments = ", ".join(f"{k} = ?" for k in sets)
        params = list(sets.values()) + [routine_id]
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                f"UPDATE routines SET {assignments} WHERE id = ?", params
            )
            self._conn.commit()

    def delete_routine(self, routine_id: int) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("DELETE FROM routines WHERE id = ?", (routine_id,))
            self._conn.commit()

    # ------------------------------------------------------------------
    # Runs
    # ------------------------------------------------------------------
    def add_run(
        self,
        routine_id: int,
        routine_name: str,
        trigger_type: str,
        status: str,
        http_status: int | None = None,
        response_payload: str | None = None,
        run_id: str | None = None,
        error_message: str | None = None,
    ) -> int:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                INSERT INTO runs
                    (routine_id, routine_name, triggered_at, trigger_type,
                     status, http_status, response_payload, run_id, error_message)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    routine_id,
                    routine_name,
                    time.time(),
                    trigger_type,
                    status,
                    http_status,
                    response_payload,
                    run_id,
                    error_message,
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def update_run(self, run_id_pk: int, **fields: Any) -> None:
        allowed = {
            "status",
            "http_status",
            "response_payload",
            "run_id",
            "error_message",
        }
        sets = {k: v for k, v in fields.items() if k in allowed}
        if not sets:
            return
        assignments = ", ".join(f"{k} = ?" for k in sets)
        params = list(sets.values()) + [run_id_pk]
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                f"UPDATE runs SET {assignments} WHERE id = ?", params
            )
            self._conn.commit()

    def list_runs(
        self,
        page: int = 0,
        page_size: int = 25,
        routine_id: int | None = None,
        trigger_type: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        """Return a page of runs (newest first) plus total count."""
        where = []
        params: list[Any] = []
        if routine_id is not None:
            where.append("routine_id = ?")
            params.append(routine_id)
        if trigger_type:
            where.append("trigger_type = ?")
            params.append(trigger_type)
        if status:
            where.append("status = ?")
            params.append(status)
        where_sql = f"WHERE {' AND '.join(where)}" if where else ""

        with self._lock:
            cur = self._conn.cursor()
            cur.execute(f"SELECT COUNT(*) AS n FROM runs {where_sql}", params)
            total = int(cur.fetchone()["n"])

            offset = page * page_size
            cur.execute(
                f"""
                SELECT * FROM runs {where_sql}
                ORDER BY triggered_at DESC
                LIMIT ? OFFSET ?
                """,
                params + [page_size, offset],
            )
            rows = [dict(row) for row in cur.fetchall()]

        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "runs": rows,
        }

    def get_run(self, run_id_pk: int) -> dict[str, Any] | None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT * FROM runs WHERE id = ?", (run_id_pk,))
            row = cur.fetchone()
            return dict(row) if row else None

    def close(self) -> None:
        with self._lock:
            self._conn.close()