"""Persistent JSON data-storage tools for the Groww MCP server.

Exposes a small, generic CRUD surface over :mod:`growmcp.storage` so the model
can keep state across sessions (trade journals, strategy notes, watchlists,
computed screens, ...). No schema is imposed - documents are stored as raw JSON.

The docstrings below are the only specification the model ever sees, so they
carry the naming conventions and usage guidance.
"""

from typing import Any, Optional

from mcp.server.fastmcp import FastMCP

from ..storage import get_data_store


def _error(exc: Exception) -> dict:
    """Return a structured error instead of raising.

    A raised exception becomes an opaque MCP protocol error; a dict lets the
    model read the message and correct its own call.
    """
    return {"ok": False, "error": str(exc)}


def register_storage_tools(mcp: FastMCP) -> None:
    """Register persistent data-storage tools with the MCP server."""

    @mcp.tool()
    def store_data(
        collection: str,
        data: Any,
        key: Optional[str] = None,
        tags: Optional[list[str]] = None,
        ttl_seconds: Optional[int] = None,
        overwrite: bool = True,
    ) -> dict:
        """Persist a JSON document so it survives across sessions.

        Data is stored verbatim as raw JSON - there is no fixed schema, so you
        can save anything: analysis results, trade rationale, watchlists,
        strategy parameters, computed screens.

        Args:
            collection: Namespace for related documents, e.g. "trade_journal",
                "watchlist", "strategy_notes". Allowed chars: A-Z a-z 0-9 . _ : -
                Reuse the same collection name across sessions so you can find
                the data again with list_collections/list_data.
            data: The JSON payload. Pass an object or array (a JSON string is
                also accepted and will be parsed/validated).
            key: Unique id within the collection. Omit to auto-generate a UUID.
                Prefer meaningful, sortable keys such as "2026-02-08-RELIANCE".
            tags: Optional labels for later filtering, e.g. ["nifty", "swing"].
            ttl_seconds: Optional expiry. The document is deleted automatically
                after this many seconds. Use for transient caches (e.g. an
                intraday snapshot); omit for permanent records.
            overwrite: When False, fail instead of replacing an existing key.

        Returns:
            dict with ok, collection, key, version, created (bool),
            created_at, updated_at, expires_at, size_bytes.
        """
        try:
            result = get_data_store().put(
                collection=collection,
                data=data,
                key=key,
                tags=tags,
                ttl_seconds=ttl_seconds,
                overwrite=overwrite,
            )
            return {"ok": True, **result}
        except Exception as exc:
            return _error(exc)

    @mcp.tool()
    def get_data(collection: str, key: str) -> dict:
        """Retrieve one stored JSON document by collection and key.

        Args:
            collection: The collection the document was stored in.
            key: The document's unique key within that collection.

        Returns:
            dict with ok and the document (data, tags, version, timestamps),
            or ok=False with an error when the key does not exist.
        """
        try:
            doc = get_data_store().get(collection, key)
            if doc is None:
                return {
                    "ok": False,
                    "error": f"no document with key '{key}' in "
                    f"collection '{collection}'",
                }
            return {"ok": True, **doc}
        except Exception as exc:
            return _error(exc)

    @mcp.tool()
    def list_data(
        collection: str,
        key_prefix: Optional[str] = None,
        tag: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
        include_values: bool = False,
    ) -> dict:
        """List documents in a collection, newest-updated first.

        By default only metadata is returned (keys, tags, timestamps, sizes) to
        keep the response small. Set include_values=True only when you actually
        need the payloads, or fetch specific ones with get_data.

        Args:
            collection: Collection to list.
            key_prefix: Only return keys starting with this prefix, e.g.
                "2026-02" to get one month of date-prefixed entries.
            tag: Only return documents carrying this tag.
            limit: Max documents to return (1-500, default 50).
            offset: Number of documents to skip, for paging.
            include_values: Include each document's full JSON payload.

        Returns:
            dict with ok, collection, total, limit, offset, documents[].
        """
        try:
            result = get_data_store().list(
                collection=collection,
                key_prefix=key_prefix,
                tag=tag,
                limit=limit,
                offset=offset,
                include_values=include_values,
            )
            return {"ok": True, **result}
        except Exception as exc:
            return _error(exc)

    @mcp.tool()
    def query_data(
        collection: str,
        json_path: str,
        equals: Optional[str] = None,
        contains: Optional[str] = None,
        limit: int = 50,
        include_values: bool = True,
    ) -> dict:
        """Find documents by matching a field inside their stored JSON.

        Args:
            collection: Collection to search.
            json_path: Path to the field, e.g. "$.symbol", "symbol" (the "$."
                is added for you), or "$.legs[0].strike" for nested/array data.
            equals: Exact match on the field's value (compared as text).
            contains: Substring match on the field's value.
            limit: Max documents to return (1-500, default 50).
            include_values: Include each document's full JSON payload.

        Provide exactly one of equals or contains.

        Returns:
            dict with ok, collection, json_path, count, documents[].
        """
        try:
            result = get_data_store().query(
                collection=collection,
                json_path=json_path,
                equals=equals,
                contains=contains,
                limit=limit,
                include_values=include_values,
            )
            return {"ok": True, **result}
        except Exception as exc:
            return _error(exc)

    @mcp.tool()
    def update_data(
        collection: str,
        key: str,
        data: Any,
        merge: bool = False,
    ) -> dict:
        """Update an existing document. Fails if the key does not exist.

        Use store_data to create; use this when you specifically want to avoid
        accidentally creating a new record.

        Args:
            collection: The document's collection.
            key: The document's key.
            data: The new JSON payload.
            merge: When True, shallow-merge these top-level fields into the
                existing object (both must be JSON objects). When False the
                document is replaced entirely.

        Returns:
            dict with ok, collection, key, version (incremented), updated_at.
        """
        try:
            result = get_data_store().update(
                collection=collection, key=key, data=data, merge=merge
            )
            return {"ok": True, **result}
        except Exception as exc:
            return _error(exc)

    @mcp.tool()
    def delete_data(collection: str, key: str) -> dict:
        """Delete a single stored document.

        Args:
            collection: The document's collection.
            key: The document's key.

        Returns:
            dict with ok and deleted (False when the key was not found).
        """
        try:
            deleted = get_data_store().delete(collection, key)
            return {"ok": True, "deleted": deleted, "collection": collection, "key": key}
        except Exception as exc:
            return _error(exc)

    @mcp.tool()
    def delete_collection(collection: str, confirm: bool = False) -> dict:
        """Delete EVERY document in a collection. Irreversible.

        Args:
            collection: The collection to wipe.
            confirm: Must be explicitly True. This guard exists so the
                collection cannot be destroyed by an accidental call.

        Returns:
            dict with ok and deleted_count.
        """
        if not confirm:
            return {
                "ok": False,
                "error": "refusing to delete: pass confirm=True to wipe "
                f"collection '{collection}'",
            }
        try:
            count = get_data_store().delete_collection(collection)
            return {"ok": True, "collection": collection, "deleted_count": count}
        except Exception as exc:
            return _error(exc)

    @mcp.tool()
    def list_collections() -> dict:
        """List all collections with document counts and last-updated times.

        Call this first in a new session to discover what data you previously
        saved, then drill in with list_data or get_data.

        Returns:
            dict with ok, collections[] (collection, document_count,
            last_updated, total_bytes) and storage stats.
        """
        try:
            store = get_data_store()
            return {
                "ok": True,
                "collections": store.collections(),
                "stats": store.stats(),
            }
        except Exception as exc:
            return _error(exc)
