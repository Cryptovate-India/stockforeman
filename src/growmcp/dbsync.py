"""Durable SQLite on Azure Files, without running SQLite on SMB.

Why this exists
---------------
SQLite cannot operate directly on an Azure Files **SMB** mount. SMB does not
honour the byte-range locks SQLite relies on, so the very first write fails
with ``sqlite3.OperationalError: database is locked`` and the container
crash-loops. This was confirmed in production: the mounted share was left with
a 0-byte ``admin.db`` -- SQLite created the file, then could not write it.

Plain file I/O on the very same share works fine. So instead of running SQLite
*on* the share, we run it on the container's local (ephemeral) disk and copy
the database file to the share as a snapshot:

* **startup**  -- copy share -> local, so we resume from the last snapshot
* **periodic** -- copy local -> share whenever the DB has changed
* **shutdown** -- one final copy, so a graceful stop loses nothing

Snapshots use SQLite's online backup API into a local temp file, which yields a
consistent copy even if a write is in flight. That temp file is then moved onto
the share with an ordinary byte copy plus an atomic rename -- operations SMB
handles correctly.

Change detection uses ``Connection.total_changes``, so callers do not have to
annotate their write paths; nothing needs to call into this module after a
write.

Trade-off: a crash can lose up to ``DB_SNAPSHOT_INTERVAL_SECONDS`` of writes.
For routine config and LLM-authored notes that is an acceptable exchange for
keeping ordinary SQLite semantics (indexes, ``json_extract`` queries, joins).

Disabled unless ``DB_SNAPSHOT_ENABLED`` is truthy, so local/stdio runs keep
writing straight to their normal path.
"""

from __future__ import annotations

import atexit
import logging
import os
import shutil
import sqlite3
import threading
from typing import Optional

log = logging.getLogger(__name__)

DEFAULT_LOCAL_DIR = "/tmp/growmcp-db"
DEFAULT_INTERVAL_SECONDS = 10.0

_TRUTHY = {"1", "true", "yes", "on"}


def snapshots_enabled() -> bool:
    """True when the app should run SQLite locally and snapshot to a share."""
    return os.environ.get("DB_SNAPSHOT_ENABLED", "").strip().lower() in _TRUTHY


class SqliteSnapshot:
    """Keeps a local SQLite file mirrored to a durable path on a mounted share.

    Usage::

        snap = SqliteSnapshot("/app/data/mcpdata.db")
        snap.restore()                       # share -> local (before connecting)
        conn = sqlite3.connect(snap.local_path)
        snap.start(conn, lock)               # begin periodic snapshots

    The instance is a no-op unless snapshots are enabled, so callers can wire it
    in unconditionally.
    """

    def __init__(
        self,
        persist_path: str,
        local_dir: str | None = None,
        interval_seconds: float | None = None,
    ):
        self.persist_path = os.path.abspath(persist_path)

        local_dir = local_dir or os.environ.get(
            "DB_SNAPSHOT_LOCAL_DIR", DEFAULT_LOCAL_DIR
        )
        os.makedirs(local_dir, exist_ok=True)
        self.local_path = os.path.join(local_dir, os.path.basename(self.persist_path))

        if interval_seconds is None:
            interval_seconds = float(
                os.environ.get(
                    "DB_SNAPSHOT_INTERVAL_SECONDS", DEFAULT_INTERVAL_SECONDS
                )
            )
        self.interval = max(1.0, interval_seconds)

        self._conn: Optional[sqlite3.Connection] = None
        self._conn_lock: Optional[threading.Lock] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_total_changes = -1
        self._snapshot_lock = threading.Lock()

    # ------------------------------------------------------------------
    # Restore (share -> local)
    # ------------------------------------------------------------------
    def restore(self) -> None:
        """Seed the local DB from the durable snapshot, if one exists.

        A missing or 0-byte snapshot is normal on first boot (and 0-byte is
        exactly what a previous failed SQLite-on-SMB attempt leaves behind), so
        both are treated as "nothing to restore". Any failure here is logged
        and swallowed: a corrupt snapshot must never stop the app from booting.
        """
        os.makedirs(os.path.dirname(self.local_path) or ".", exist_ok=True)
        try:
            if not os.path.isfile(self.persist_path):
                log.info("dbsync: no snapshot at %s, starting fresh", self.persist_path)
                return
            if os.path.getsize(self.persist_path) == 0:
                log.info("dbsync: snapshot %s is empty, starting fresh", self.persist_path)
                return

            shutil.copyfile(self.persist_path, self.local_path)
            log.info(
                "dbsync: restored %s -> %s (%d bytes)",
                self.persist_path,
                self.local_path,
                os.path.getsize(self.local_path),
            )
        except OSError as exc:
            log.warning("dbsync: restore from %s failed: %s", self.persist_path, exc)

    # ------------------------------------------------------------------
    # Periodic snapshots (local -> share)
    # ------------------------------------------------------------------
    def start(self, conn: sqlite3.Connection, conn_lock: threading.Lock) -> None:
        """Attach a live connection and begin snapshotting in the background.

        ``conn_lock`` must be the same lock the owning store uses to serialize
        access to ``conn`` -- the backup API reads through that connection, so
        it has to take its turn like any other query.
        """
        self._conn = conn
        self._conn_lock = conn_lock

        # Force one snapshot so a freshly created schema is persisted even
        # though DDL does not bump total_changes.
        self.snapshot_now()

        self._thread = threading.Thread(
            target=self._run, name="dbsync-snapshot", daemon=True
        )
        self._thread.start()
        atexit.register(self.close)
        log.info(
            "dbsync: snapshotting %s -> %s every %.0fs",
            self.local_path,
            self.persist_path,
            self.interval,
        )

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.snapshot_now()
            except Exception:  # pragma: no cover - background thread guard
                log.exception("dbsync: periodic snapshot failed")

    def _dirty(self) -> bool:
        if self._conn is None:
            return False
        return self._conn.total_changes != self._last_total_changes

    def snapshot_now(self, force: bool = False) -> bool:
        """Copy the local DB to the durable path. Returns True if it wrote."""
        if self._conn is None:
            return False

        with self._snapshot_lock:
            if not force and not self._dirty():
                return False

            tmp_local = f"{self.local_path}.snap"
            tmp_remote = f"{self.persist_path}.tmp"
            try:
                # Consistent copy via the online backup API, taking the store's
                # lock so we never touch the connection mid-statement.
                assert self._conn_lock is not None
                with self._conn_lock:
                    total_changes = self._conn.total_changes
                    dest = sqlite3.connect(tmp_local)
                    try:
                        self._conn.backup(dest)
                    finally:
                        dest.close()

                # Plain byte copy + atomic rename: SMB handles both correctly.
                os.makedirs(os.path.dirname(self.persist_path) or ".", exist_ok=True)
                shutil.copyfile(tmp_local, tmp_remote)
                try:
                    os.replace(tmp_remote, self.persist_path)
                except OSError:
                    # Some SMB mounts refuse rename-over-existing; fall back to
                    # writing in place. Slightly less atomic, still correct.
                    shutil.copyfile(tmp_local, self.persist_path)

                self._last_total_changes = total_changes
                return True
            except (OSError, sqlite3.Error) as exc:
                # A failed snapshot must never take the app down - the local DB
                # is still fine, we just lose durability until the next tick.
                log.warning("dbsync: snapshot to %s failed: %s", self.persist_path, exc)
                return False
            finally:
                for path in (tmp_local, tmp_remote):
                    try:
                        os.unlink(path)
                    except OSError:
                        pass

    # ------------------------------------------------------------------
    # Shutdown
    # ------------------------------------------------------------------
    def close(self) -> None:
        """Stop the background thread after taking one final snapshot."""
        if self._stop.is_set():
            return
        self._stop.set()
        try:
            self.snapshot_now(force=True)
        except Exception:  # pragma: no cover - shutdown guard
            log.exception("dbsync: final snapshot failed")


def open_synced_db(persist_path: str) -> tuple[str, Optional[SqliteSnapshot]]:
    """Resolve where SQLite should actually open, restoring any snapshot first.

    Returns ``(working_path, snapshot_or_None)``. When snapshots are disabled
    the working path is ``persist_path`` itself, so behaviour is unchanged for
    local runs.

    The caller connects to ``working_path`` and then calls
    ``snapshot.start(conn, lock)`` once its schema is ready.
    """
    if not snapshots_enabled():
        return persist_path, None

    snap = SqliteSnapshot(persist_path)
    snap.restore()
    return snap.local_path, snap
