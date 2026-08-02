"""Persistent JSON storage tools for the Groww MCP server.

Stores raw JSON documents as individual ``.json`` files under a data
directory (default: ``/app/data/storage``). In production this directory is
backed by an Azure Files share mounted at ``/app/data``, so data survives
container restarts and redeploys.

The store is intentionally simple and file-based so Claude can persist
arbitrary JSON payloads (analysis results, watchlists, trade notes, etc.)
and retrieve them later across sessions.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Any

from mcp.server.fastmcp import FastMCP

DEFAULT_STORAGE_DIR = "/app/data/storage"

# Keys must be safe for use as filenames.
_KEY_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")

_lock = threading.Lock()


def _storage_dir() -> str:
    return os.environ.get("MCP_STORAGE_DIR", DEFAULT_STORAGE_DIR)


def _ensure_dir() -> str:
    d = _storage_dir()
    os.makedirs(d, exist_ok=True)
    return d


def _path_for(key: str) -> str:
    return os.path.join(_ensure_dir(), f"{key}.json")


def _validate_key(key: str) -> None:
    if not key or not _KEY_RE.match(key):
        raise ValueError(
            "key must be 1-128 chars of alphanumeric, '.', '_', or '-' "
            "(e.g. 'watchlist', 'analysis_2026-02-08', 'notes.v1')"
        )


def _read_doc(path: str) -> dict[str, Any] | None:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def register_storage_tools(mcp: FastMCP) -> None:
    """Register persistent JSON storage tools with the MCP server."""

    @mcp.tool()
    def store_data(key: str, data: dict, overwrite: bool = True) -> dict:
        """Store raw JSON data in the persistent store.

        The data is written as a raw JSON file on the persistent volume
        (Azure Files share in production), so it survives restarts and
        redeploys. Use get_data to retrieve it later.

        Args:
            key: Unique key/name for the data. Allowed chars: A-Z a-z 0-9 . _ -
                 (max 128 chars). Examples: "watchlist", "analysis_2026-02-08",
                 "trade_notes.v1"
            data: The JSON-serializable data to store (any dict/object)
            overwrite: If True (default), overwrite existing data with the same
                       key. If False and the key already exists, returns an error.

        Returns:
            dict with key, stored_at (epoch seconds), and overwritten flag
        """
        _validate_key(key)
        path = _path_for(key)
        now = time.time()

        with _lock:
            existed = os.path.exists(path)
            if existed and not overwrite:
                return {
                    "ok": False,
                    "error": f"key '{key}' already exists (use overwrite=True to replace)",
                    "key": key,
                }

            doc = {
                "key": key,
                "data": data,
                "created_at": now if not existed else None,
                "updated_at": now,
            }
            # Preserve original created_at when overwriting.
            if existed:
                old = _read_doc(path)
                if old and isinstance(old.get("created_at"), (int, float)):
                    doc["created_at"] = old["created_at"]

            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(doc, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, path)

        return {
            "ok": True,
            "key": key,
            "stored_at": now,
            "overwritten": existed,
            "path": path,
        }

    @mcp.tool()
    def get_data(key: str) -> dict:
        """Retrieve raw JSON data previously stored by key.

        Args:
            key: The key the data was stored under (e.g. "watchlist")

        Returns:
            dict with key, data (the stored JSON payload), created_at, and
            updated_at timestamps
        """
        _validate_key(key)
        path = _path_for(key)
        doc = _read_doc(path)
        if doc is None:
            return {"ok": False, "error": f"no data found for key '{key}'", "key": key}
        return {
            "ok": True,
            "key": key,
            "data": doc.get("data"),
            "created_at": doc.get("created_at"),
            "updated_at": doc.get("updated_at"),
        }

    @mcp.tool()
    def list_data() -> dict:
        """List all stored data keys with metadata.

        Returns:
            dict with a list of stored items, each containing key, size_bytes,
            created_at, and updated_at
        """
        d = _ensure_dir()
        items = []
        with _lock:
            for name in sorted(os.listdir(d)):
                if not name.endswith(".json"):
                    continue
                key = name[: -len(".json")]
                path = os.path.join(d, name)
                try:
                    stat = os.stat(path)
                except FileNotFoundError:
                    continue
                doc = _read_doc(path)
                items.append(
                    {
                        "key": key,
                        "size_bytes": stat.st_size,
                        "created_at": doc.get("created_at") if doc else None,
                        "updated_at": doc.get("updated_at") if doc else None,
                    }
                )
        return {"ok": True, "count": len(items), "items": items}

    @mcp.tool()
    def delete_data(key: str) -> dict:
        """Delete stored data by key.

        Args:
            key: The key of the data to delete

        Returns:
            dict with key and deleted flag
        """
        _validate_key(key)
        path = _path_for(key)
        with _lock:
            if not os.path.exists(path):
                return {"ok": False, "error": f"no data found for key '{key}'", "key": key}
            os.remove(path)
        return {"ok": True, "key": key, "deleted": True}