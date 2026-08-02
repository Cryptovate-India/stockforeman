"""Generic JSON document store for the Groww MCP server.

Gives the LLM a durable place to persist arbitrary JSON between sessions
(trade journals, strategy notes, watchlists, computed screens, ...).

Why a **separate** SQLite file from the admin console's ``admin.db``
--------------------------------------------------------------------
Both DBs live on the same mounted volume (``/app/data``, an Azure Files share
in production) but in *different files*, because:

* SQLite locks are **per file**. The routine scheduler writes a ``runs`` row on
  every fire; LLM writes can arrive at any rate. Two files = two independent
  write locks and no cross-talk.
* ``admin.db`` owns operational config and has a destructive migration path
  (it can ``DROP TABLE runs``). User data must never share a file with that.
* Backup/erase the LLM data independently of scheduler settings.

Azure Files caveat
------------------
SQLite cannot run *on* an Azure Files SMB mount at all - SMB does not honour
the byte-range locks it needs, so the first write fails with "database is
locked". In production we therefore run SQLite on local disk and snapshot the
file to the share; see :mod:`growmcp.dbsync`. ``MCP_DATA_DB_PATH`` names the
durable location, and ``DataStore.working_path`` is where SQLite actually runs.

WAL is still avoided (it needs shared-memory mmap, unavailable on SMB, and the
snapshot would have to copy the side files too), so we stay on a rollback
journal (``PRAGMA journal_mode=TRUNCATE``) plus a process-wide lock.

Schema
------
A single ``documents`` table keyed by ``(collection, key)``. ``value`` holds the
raw JSON text verbatim - no schema is imposed on the caller. SQLite's built-in
``json1`` extension makes the raw text queryable via ``json_extract``.

Environment variables
---------------------
MCP_DATA_DB_PATH        : path to the SQLite file. Defaults to
                          ``/app/data/mcpdata.db`` when ``/app/data`` exists,
                          else ``~/.growmcp/mcpdata.db``.
MCP_DATA_MAX_DOC_BYTES  : max serialized size of one document (default 262144).
MCP_DATA_MAX_DOCS       : max documents per collection (default 10000).
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
import uuid
from typing import Any

from .dbsync import open_synced_db

# Collections and keys are used in listings/URLs, so keep them boring.
NAME_RE = re.compile(r"^[A-Za-z0-9._:\-]{1,128}$")

# A JSON path we are willing to hand to json_extract(). Deliberately narrow:
# dotted segments and numeric array indexes only.
JSON_PATH_RE = re.compile(r"^\$(\.[A-Za-z0-9_\-]+|\[[0-9]+\])*$")

DEFAULT_MAX_DOC_BYTES = 256 * 1024
DEFAULT_MAX_DOCS_PER_COLLECTION = 10_000

# Guard rails on listing/query result sizes so a single tool call can't blow up
# the model's context window.
MAX_LIMIT = 500


class StorageError(Exception):
    """Raised for validation / capacity failures in the document store."""


def default_db_path() -> str:
    """Resolve the SQLite file path.

    Prefers the explicit env var, then the container's mounted data volume,
    then a per-user directory for local stdio runs.
    """
    explicit = os.environ.get("MCP_DATA_DB_PATH")
    if explicit:
        return explicit
    if os.path.isdir("/app/data"):
        return "/app/data/mcpdata.db"
    return os.path.join(os.path.expanduser("~"), ".growmcp", "mcpdata.db")


def _validate_name(value: str, label: str) -> str:
    value = (value or "").strip()
    if not NAME_RE.match(value):
        raise StorageError(
            f"invalid {label} '{value}': use 1-128 chars from "
            f"[A-Za-z0-9._:-]"
        )
    return value


def _now() -> float:
    return time.time()


class DataStore:
    """Thread-safe SQLite-backed store of raw JSON documents."""

    def __init__(self, db_path: str | None = None):
        self.db_path = db_path or default_db_path()
        parent = os.path.dirname(self.db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)

        self.max_doc_bytes = int(
            os.environ.get("MCP_DATA_MAX_DOC_BYTES", DEFAULT_MAX_DOC_BYTES)
        )
        self.max_docs = int(
            os.environ.get("MCP_DATA_MAX_DOCS", DEFAULT_MAX_DOCS_PER_COLLECTION)
        )

        # `db_path` is the DURABLE location. When snapshotting is on (Azure), we
        # restore it to local disk and actually run SQLite there, because SQLite
        # cannot operate on an Azure Files SMB mount. See growmcp/dbsync.py.
        working_path, self._snapshot = open_synced_db(self.db_path)
        self.working_path = working_path

        self._lock = threading.Lock()
        self._conn = sqlite3.connect(working_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._configure()
            self._init_schema()

        # Start snapshotting only once the schema exists, so the first copy
        # written to the share is always a valid database.
        if self._snapshot is not None:
            self._snapshot.start(self._conn, self._lock)

    # ------------------------------------------------------------------
    # Setup
    # ------------------------------------------------------------------
    def _configure(self) -> None:
        cur = self._conn.cursor()
        # WAL is unavailable on SMB/Azure Files; TRUNCATE is the safest
        # rollback journal there. busy_timeout absorbs brief lock contention.
        cur.execute("PRAGMA journal_mode=TRUNCATE")
        cur.execute("PRAGMA synchronous=FULL")
        cur.execute("PRAGMA busy_timeout=5000")
        self._conn.commit()

    def _init_schema(self) -> None:
        cur = self._conn.cursor()
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS documents (
                collection TEXT    NOT NULL,
                key        TEXT    NOT NULL,
                value      TEXT    NOT NULL,
                tags       TEXT    NOT NULL DEFAULT '[]',
                version    INTEGER NOT NULL DEFAULT 1,
                created_at REAL    NOT NULL,
                updated_at REAL    NOT NULL,
                expires_at REAL,
                PRIMARY KEY (collection, key)
            );

            CREATE INDEX IF NOT EXISTS idx_documents_collection_updated
                ON documents (collection, updated_at DESC);
            CREATE INDEX IF NOT EXISTS idx_documents_expires
                ON documents (expires_at);
            """
        )
        self._conn.commit()

    # ------------------------------------------------------------------
    # Internal helpers (assume the lock is held unless noted)
    # ------------------------------------------------------------------
    def _purge_expired(self, cur: sqlite3.Cursor) -> None:
        cur.execute(
            "DELETE FROM documents WHERE expires_at IS NOT NULL AND expires_at < ?",
            (_now(),),
        )

    def _serialize(self, data: Any) -> str:
        """Normalize caller input into canonical JSON text.

        Accepts a dict/list/scalar, or a JSON *string* which is parsed first so
        we never persist something that isn't valid JSON.
        """
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except json.JSONDecodeError as exc:
                raise StorageError(
                    f"data is a string but not valid JSON: {exc}. "
                    "Pass an object/array, or a correctly-escaped JSON string."
                ) from exc
        try:
            text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError) as exc:
            raise StorageError(f"data is not JSON-serializable: {exc}") from exc

        size = len(text.encode("utf-8"))
        if size > self.max_doc_bytes:
            raise StorageError(
                f"document is {size} bytes, exceeds the "
                f"{self.max_doc_bytes}-byte limit. Split it across "
                "multiple keys."
            )
        return text

    @staticmethod
    def _normalize_tags(tags: Any) -> str:
        if tags is None:
            return "[]"
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]
        if not isinstance(tags, (list, tuple)):
            raise StorageError("tags must be a list of strings")
        clean = [str(t).strip() for t in tags if str(t).strip()]
        return json.dumps(clean, ensure_ascii=False)

    @staticmethod
    def _row_to_doc(row: sqlite3.Row, include_value: bool = True) -> dict[str, Any]:
        doc: dict[str, Any] = {
            "collection": row["collection"],
            "key": row["key"],
            "version": row["version"],
            "tags": json.loads(row["tags"] or "[]"),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "expires_at": row["expires_at"],
            "size_bytes": len((row["value"] or "").encode("utf-8")),
        }
        if include_value:
            try:
                doc["data"] = json.loads(row["value"])
            except json.JSONDecodeError:
                # Should be impossible (we validate on write) but never let a
                # corrupt row break a whole listing.
                doc["data"] = None
                doc["raw"] = row["value"]
        return doc

    # ------------------------------------------------------------------
    # Create / update
    # ------------------------------------------------------------------
    def put(
        self,
        collection: str,
        data: Any,
        key: str | None = None,
        tags: Any = None,
        ttl_seconds: int | None = None,
        overwrite: bool = True,
    ) -> dict[str, Any]:
        """Insert or replace a document. Returns its metadata."""
        collection = _validate_name(collection, "collection")
        key = _validate_name(key, "key") if key else uuid.uuid4().hex
        value = self._serialize(data)
        tags_json = self._normalize_tags(tags)

        now = _now()
        expires_at = None
        if ttl_seconds is not None:
            if int(ttl_seconds) <= 0:
                raise StorageError("ttl_seconds must be a positive integer")
            expires_at = now + int(ttl_seconds)

        with self._lock:
            cur = self._conn.cursor()
            self._purge_expired(cur)

            cur.execute(
                "SELECT version, created_at FROM documents "
                "WHERE collection = ? AND key = ?",
                (collection, key),
            )
            existing = cur.fetchone()

            if existing and not overwrite:
                raise StorageError(
                    f"key '{key}' already exists in collection '{collection}' "
                    "and overwrite=False"
                )

            if not existing:
                cur.execute(
                    "SELECT COUNT(*) AS n FROM documents WHERE collection = ?",
                    (collection,),
                )
                if int(cur.fetchone()["n"]) >= self.max_docs:
                    raise StorageError(
                        f"collection '{collection}' has reached the "
                        f"{self.max_docs}-document limit; delete some first"
                    )

            created_at = existing["created_at"] if existing else now
            version = (existing["version"] + 1) if existing else 1

            cur.execute(
                """
                INSERT INTO documents
                    (collection, key, value, tags, version,
                     created_at, updated_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(collection, key) DO UPDATE SET
                    value      = excluded.value,
                    tags       = excluded.tags,
                    version    = excluded.version,
                    updated_at = excluded.updated_at,
                    expires_at = excluded.expires_at
                """,
                (
                    collection,
                    key,
                    value,
                    tags_json,
                    version,
                    created_at,
                    now,
                    expires_at,
                ),
            )
            self._conn.commit()

        return {
            "collection": collection,
            "key": key,
            "version": version,
            "created": existing is None,
            "created_at": created_at,
            "updated_at": now,
            "expires_at": expires_at,
            "size_bytes": len(value.encode("utf-8")),
        }

    def update(
        self,
        collection: str,
        key: str,
        data: Any,
        merge: bool = False,
    ) -> dict[str, Any]:
        """Replace (or shallow-merge into) an existing document.

        Raises ``StorageError`` when the document does not exist - unlike
        :meth:`put`, this never creates.
        """
        collection = _validate_name(collection, "collection")
        key = _validate_name(key, "key")

        with self._lock:
            cur = self._conn.cursor()
            self._purge_expired(cur)
            cur.execute(
                "SELECT * FROM documents WHERE collection = ? AND key = ?",
                (collection, key),
            )
            row = cur.fetchone()

        if row is None:
            raise StorageError(
                f"no document with key '{key}' in collection '{collection}'"
            )

        if merge:
            current = json.loads(row["value"])
            incoming = data
            if isinstance(incoming, str):
                incoming = json.loads(incoming)
            if not isinstance(current, dict) or not isinstance(incoming, dict):
                raise StorageError(
                    "merge=True requires both the stored document and the new "
                    "data to be JSON objects"
                )
            current.update(incoming)
            data = current

        return self.put(collection, data, key=key, tags=json.loads(row["tags"] or "[]"))

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------
    def get(self, collection: str, key: str) -> dict[str, Any] | None:
        collection = _validate_name(collection, "collection")
        key = _validate_name(key, "key")
        with self._lock:
            cur = self._conn.cursor()
            self._purge_expired(cur)
            self._conn.commit()
            cur.execute(
                "SELECT * FROM documents WHERE collection = ? AND key = ?",
                (collection, key),
            )
            row = cur.fetchone()
        return self._row_to_doc(row) if row else None

    def list(
        self,
        collection: str,
        key_prefix: str | None = None,
        tag: str | None = None,
        limit: int = 50,
        offset: int = 0,
        include_values: bool = False,
    ) -> dict[str, Any]:
        collection = _validate_name(collection, "collection")
        limit = max(1, min(int(limit), MAX_LIMIT))
        offset = max(0, int(offset))

        where = ["collection = ?"]
        params: list[Any] = [collection]
        if key_prefix:
            where.append("key LIKE ? ESCAPE '\\'")
            escaped = key_prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            params.append(escaped + "%")
        if tag:
            # tags is a JSON array; EXISTS over json_each is the index-free but
            # correct way to test membership.
            where.append(
                "EXISTS (SELECT 1 FROM json_each(documents.tags) "
                "WHERE json_each.value = ?)"
            )
            params.append(tag)
        where_sql = " AND ".join(where)

        with self._lock:
            cur = self._conn.cursor()
            self._purge_expired(cur)
            self._conn.commit()

            cur.execute(f"SELECT COUNT(*) AS n FROM documents WHERE {where_sql}", params)
            total = int(cur.fetchone()["n"])

            cur.execute(
                f"""
                SELECT * FROM documents WHERE {where_sql}
                ORDER BY updated_at DESC
                LIMIT ? OFFSET ?
                """,
                params + [limit, offset],
            )
            rows = cur.fetchall()

        return {
            "collection": collection,
            "total": total,
            "limit": limit,
            "offset": offset,
            "documents": [self._row_to_doc(r, include_values) for r in rows],
        }

    def query(
        self,
        collection: str,
        json_path: str,
        equals: Any = None,
        contains: str | None = None,
        limit: int = 50,
        include_values: bool = True,
    ) -> dict[str, Any]:
        """Filter documents on a JSON field via ``json_extract``.

        ``json_path`` is validated against a strict pattern and the comparison
        value is always bound as a parameter, so this cannot be used for SQL
        injection.
        """
        collection = _validate_name(collection, "collection")
        limit = max(1, min(int(limit), MAX_LIMIT))

        path = (json_path or "").strip()
        if not path.startswith("$"):
            path = "$." + path.lstrip(".")
        if not JSON_PATH_RE.match(path):
            raise StorageError(
                f"invalid json_path '{json_path}'. Use forms like "
                "'$.symbol', 'symbol', '$.legs[0].strike'"
            )

        if equals is None and contains is None:
            raise StorageError("provide either 'equals' or 'contains'")

        params: list[Any] = [collection, path]
        if equals is not None:
            # Compare as text so 5 and "5" both match what json_extract returns.
            cond = "CAST(json_extract(value, ?) AS TEXT) = ?"
            params.append(
                json.dumps(equals, ensure_ascii=False)
                if isinstance(equals, (dict, list))
                else str(equals)
            )
        else:
            cond = "CAST(json_extract(value, ?) AS TEXT) LIKE ?"
            params.append(f"%{contains}%")

        with self._lock:
            cur = self._conn.cursor()
            self._purge_expired(cur)
            self._conn.commit()
            cur.execute(
                f"""
                SELECT * FROM documents
                WHERE collection = ? AND {cond}
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                params + [limit],
            )
            rows = cur.fetchall()

        return {
            "collection": collection,
            "json_path": path,
            "count": len(rows),
            "documents": [self._row_to_doc(r, include_values) for r in rows],
        }

    def collections(self) -> list[dict[str, Any]]:
        with self._lock:
            cur = self._conn.cursor()
            self._purge_expired(cur)
            self._conn.commit()
            cur.execute(
                """
                SELECT collection,
                       COUNT(*)              AS document_count,
                       MAX(updated_at)       AS last_updated,
                       SUM(LENGTH(value))    AS total_bytes
                FROM documents
                GROUP BY collection
                ORDER BY last_updated DESC
                """
            )
            return [dict(r) for r in cur.fetchall()]

    # ------------------------------------------------------------------
    # Delete
    # ------------------------------------------------------------------
    def delete(self, collection: str, key: str) -> bool:
        collection = _validate_name(collection, "collection")
        key = _validate_name(key, "key")
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "DELETE FROM documents WHERE collection = ? AND key = ?",
                (collection, key),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def delete_collection(self, collection: str) -> int:
        collection = _validate_name(collection, "collection")
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("DELETE FROM documents WHERE collection = ?", (collection,))
            self._conn.commit()
            return int(cur.rowcount)

    def stats(self) -> dict[str, Any]:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "SELECT COUNT(*) AS docs, "
                "COUNT(DISTINCT collection) AS collections, "
                "COALESCE(SUM(LENGTH(value)), 0) AS bytes FROM documents"
            )
            row = cur.fetchone()
        # Size the file SQLite is actually writing, not the snapshot target.
        size_on_disk = (
            os.path.getsize(self.working_path)
            if os.path.exists(self.working_path)
            else 0
        )
        snapshot_bytes = (
            os.path.getsize(self.db_path) if os.path.exists(self.db_path) else 0
        )
        return {
            "db_path": self.db_path,
            "documents": int(row["docs"]),
            "collections": int(row["collections"]),
            "total_value_bytes": int(row["bytes"]),
            "db_file_bytes": size_on_disk,
            "max_doc_bytes": self.max_doc_bytes,
            "max_docs_per_collection": self.max_docs,
            # Durability visibility: is anything actually being persisted?
            "persistent": self._snapshot is not None,
            "working_path": self.working_path,
            "snapshot_bytes": snapshot_bytes,
        }

    def close(self) -> None:
        # Flush a final snapshot before dropping the connection, otherwise a
        # clean shutdown would discard everything since the last tick.
        if self._snapshot is not None:
            self._snapshot.close()
        with self._lock:
            self._conn.close()


# ---------------------------------------------------------------------------
# Process-wide singleton
# ---------------------------------------------------------------------------
_store: DataStore | None = None
_store_lock = threading.Lock()


def get_data_store() -> DataStore:
    """Return the shared :class:`DataStore`, creating it on first use."""
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                _store = DataStore()
    return _store


def reset_data_store() -> None:
    """Drop the cached singleton (used by tests)."""
    global _store
    with _store_lock:
        if _store is not None:
            _store.close()
        _store = None
