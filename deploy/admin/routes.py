"""Admin console HTTP routes for the Groww MCP routine scheduler.

Served at ``/admin/*`` and intentionally kept OUTSIDE the OAuth gateway (no
auth for now, per requirements). Provides:

  GET  /admin/                    -> the console HTML page
  GET  /admin/static/...          -> static assets (JS/CSS)
  GET  /admin/api/routines        -> list all routines
  POST /admin/api/routines        -> create a new routine
  POST /admin/api/routines/<id>   -> update a routine
  DELETE /admin/api/routines/<id> -> delete a routine
  POST /admin/api/routines/<id>/trigger -> manual run for a routine
  GET  /admin/api/runs            -> paginated run history
  GET  /admin/api/runs/<id>       -> single run detail

Data browser (the MCP JSON document store, a SEPARATE SQLite file - see
``growmcp.storage``):

  GET    /admin/api/data/collections -> collections + counts + stats
  GET    /admin/api/data/documents   -> paginated documents in a collection
  GET    /admin/api/data/document    -> one document with its full payload
  POST   /admin/api/data/document    -> create/replace a document (raw JSON)
  DELETE /admin/api/data/document    -> delete one document
  DELETE /admin/api/data/collection  -> delete every document in a collection
"""


from __future__ import annotations

import json
import os
import urllib.parse
from typing import Any, Callable

from apscheduler.triggers.cron import CronTrigger

from admin.store import Store

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")

# Fields that can be set/updated on a routine.
ROUTINE_FIELDS = {
    "name",
    "routine_url",
    "routine_token",
    "cron_expression",
    "timezone",
    "extra_text",
    "enabled",
}


class AdminApp:
    """Minimal ASGI router for the admin console."""

    def __init__(self, store: Store, scheduler: Any):
        self.store = store
        self.scheduler = scheduler

    # ------------------------------------------------------------------
    # ASGI entrypoint
    # ------------------------------------------------------------------
    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return

        path = scope.get("path", "")
        method = scope.get("method", "GET").upper()

        # Static assets
        if path.startswith("/admin/static/"):
            await self._serve_static(send, path)
            return

        # Routine CRUD
        if path == "/admin/api/routines" and method == "GET":
            await self._list_routines(send)
            return
        if path == "/admin/api/routines" and method == "POST":
            await self._create_routine(receive, send)
            return
        if path.startswith("/admin/api/routines/") and method == "POST":
            # /admin/api/routines/<id> -> update
            # /admin/api/routines/<id>/trigger -> manual fire
            parts = path[len("/admin/api/routines/") :].split("/")
            if len(parts) == 1 and parts[0].isdigit():
                await self._update_routine(int(parts[0]), receive, send)
                return
            if len(parts) == 2 and parts[0].isdigit() and parts[1] == "trigger":
                await self._trigger_routine(int(parts[0]), send)
                return
        if path.startswith("/admin/api/routines/") and method == "DELETE":
            parts = path[len("/admin/api/routines/") :].split("/")
            if len(parts) == 1 and parts[0].isdigit():
                await self._delete_routine(int(parts[0]), send)
                return

        # Runs
        if path == "/admin/api/runs" and method == "GET":
            await self._list_runs(scope, send)
            return
        if path.startswith("/admin/api/runs/") and method == "GET":
            await self._get_run(path, send)
            return

        # Data browser (MCP JSON document store)
        if path.startswith("/admin/api/data/"):
            await self._route_data(scope, receive, send, path, method)
            return

        # Console page
        if path == "/admin" or path == "/admin/":
            await self._serve_index(send)
            return

        await self._json(send, 404, {"error": "not found"})

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    async def _json(self, send, status: int, obj):
        payload = json.dumps(obj).encode()
        headers = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(payload)).encode()),
        ]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": payload})

    async def _html(self, send, status: int, body: str):
        payload = body.encode()
        headers = [
            (b"content-type", b"text/html; charset=utf-8"),
            (b"content-length", str(len(payload)).encode()),
        ]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": payload})

    async def _read_json(self, receive) -> dict:
        raw = b""
        more = True
        while more:
            msg = await receive()
            raw += msg.get("body", b"")
            more = msg.get("more_body", False)
        try:
            data = json.loads(raw or b"{}")
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return {}

    async def _serve_index(self, send):
        await self._html(send, 200, INDEX_HTML)

    async def _serve_static(self, send, path: str):
        rel = path[len("/admin/static/") :]
        if ".." in rel or rel.startswith("/"):
            await self._json(send, 400, {"error": "bad path"})
            return
        full = os.path.join(STATIC_DIR, rel)
        if not os.path.isfile(full):
            await self._json(send, 404, {"error": "not found"})
            return
        with open(full, "rb") as fh:
            data = fh.read()
        ctype = "text/plain"
        if rel.endswith(".js"):
            ctype = "application/javascript"
        elif rel.endswith(".css"):
            ctype = "text/css"
        headers = [
            (b"content-type", ctype.encode()),
            (b"content-length", str(len(data)).encode()),
        ]
        await send({"type": "http.response.start", "status": 200, "headers": headers})
        await send({"type": "http.response.body", "body": data})

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------
    @staticmethod
    def _validate_cron(value: str) -> str | None:
        """Validate a ``;``-separated cron string. Returns error or None."""
        from zoneinfo import ZoneInfo

        expressions = [e.strip() for e in value.split(";") if e.strip()]
        if not expressions:
            return "cron_expression cannot be empty"
        for expr in expressions:
            try:
                CronTrigger.from_crontab(expr, timezone=ZoneInfo("UTC"))
            except Exception as exc:
                return f"invalid cron expression '{expr}': {exc}"
        return None

    @staticmethod
    def _validate_timezone(value: str) -> str | None:
        from zoneinfo import ZoneInfo

        try:
            ZoneInfo(value)
        except Exception:
            return f"invalid timezone '{value}'"
        return None

    def _validate_routine_payload(self, data: dict, partial: bool = False) -> tuple[dict, str | None]:
        """Validate a routine payload. Returns (clean_fields, error).

        When ``partial`` is True (used for updates), only the fields present in
        the payload are validated — the rest are left unchanged in the DB.
        """
        fields = {}
        for key in ROUTINE_FIELDS:
            if key in data:
                fields[key] = data[key]

        if not partial:
            required = ["name", "routine_url", "cron_expression"]
            for key in required:
                if key not in fields or not str(fields[key]).strip():
                    return {}, f"'{key}' is required"
        else:
            # For updates, if any of these is present it must be non-empty.
            for key in ("name", "routine_url", "cron_expression"):
                if key in fields and not str(fields[key]).strip():
                    return {}, f"'{key}' cannot be empty"

        if "enabled" in fields:
            fields["enabled"] = str(fields["enabled"]).strip().lower() in (
                "1", "true", "yes", "on"
            )

        if "cron_expression" in fields:
            err = self._validate_cron(str(fields["cron_expression"]))
            if err:
                return {}, err

        if "timezone" in fields and str(fields["timezone"]).strip():
            err = self._validate_timezone(str(fields["timezone"]))
            if err:
                return {}, err

        return fields, None

    # ------------------------------------------------------------------
    # API: routines
    # ------------------------------------------------------------------
    async def _list_routines(self, send):
        routines = self.store.list_routines()
        # Mask the token so it's not dumped in the UI list.
        for r in routines:
            if r.get("routine_token"):
                r["routine_token"] = "***"
        running = bool(
            self.scheduler is not None
            and self.scheduler.scheduler is not None
            and self.scheduler.scheduler.running
        )
        await self._json(send, 200, {"routines": routines, "scheduler_running": running})

    async def _create_routine(self, receive, send):
        data = await self._read_json(receive)
        fields, err = self._validate_routine_payload(data)
        if err:
            await self._json(send, 400, {"error": err})
            return

        routine_id = self.store.add_routine(
            name=str(fields["name"]).strip(),
            routine_url=str(fields["routine_url"]).strip(),
            routine_token=str(fields.get("routine_token", "")).strip(),
            cron_expression=str(fields["cron_expression"]).strip(),
            timezone=str(fields.get("timezone", "Asia/Kolkata")).strip(),
            extra_text=str(fields.get("extra_text", "")),
            enabled=bool(fields.get("enabled", True)),
        )

        try:
            self.scheduler.apply_settings()
        except Exception as exc:  # pragma: no cover
            await self._json(send, 500, {"error": f"routine saved but reschedule failed: {exc}"})
            return

        await self._json(send, 200, {"ok": True, "routine_id": routine_id})

    async def _update_routine(self, routine_id: int, receive, send):
        if self.store.get_routine(routine_id) is None:
            await self._json(send, 404, {"error": "routine not found"})
            return

        data = await self._read_json(receive)
        fields, err = self._validate_routine_payload(data, partial=True)
        if err:
            await self._json(send, 400, {"error": err})
            return

        # Token is masked in the UI (***), so if "***" comes back don't overwrite.
        if fields.get("routine_token") == "***":
            del fields["routine_token"]

        self.store.update_routine(routine_id, **fields)

        try:
            self.scheduler.apply_settings()
        except Exception as exc:  # pragma: no cover
            await self._json(send, 500, {"error": f"routine saved but reschedule failed: {exc}"})
            return

        await self._json(send, 200, {"ok": True})

    async def _delete_routine(self, routine_id: int, send):
        if self.store.get_routine(routine_id) is None:
            await self._json(send, 404, {"error": "routine not found"})
            return
        self.store.delete_routine(routine_id)
        try:
            self.scheduler.apply_settings()
        except Exception as exc:  # pragma: no cover
            await self._json(send, 500, {"error": f"routine deleted but reschedule failed: {exc}"})
            return
        await self._json(send, 200, {"ok": True})

    async def _trigger_routine(self, routine_id: int, send):
        result = self.scheduler.fire_routine(routine_id, "manual")
        await self._json(send, 200, result)

    # ------------------------------------------------------------------
    # API: runs
    # ------------------------------------------------------------------
    async def _list_runs(self, scope, send):
        qs = urllib.parse.parse_qs(scope.get("query_string", b"").decode())
        try:
            page = int(qs.get("page", ["0"])[0])
        except ValueError:
            page = 0
        try:
            page_size = int(qs.get("page_size", ["25"])[0])
        except ValueError:
            page_size = 25
        page_size = max(1, min(page_size, 100))
        routine_id = qs.get("routine_id", [None])[0]
        trigger_type = qs.get("trigger_type", [None])[0]
        status = qs.get("status", [None])[0]

        result = self.store.list_runs(
            page=page,
            page_size=page_size,
            routine_id=int(routine_id) if routine_id and routine_id.isdigit() else None,
            trigger_type=trigger_type,
            status=status,
        )
        await self._json(send, 200, result)

    async def _get_run(self, path, send):
        try:
            run_pk = int(path.rsplit("/", 1)[-1])
        except ValueError:
            await self._json(send, 400, {"error": "bad run id"})
            return
        run = self.store.get_run(run_pk)
        if run is None:
            await self._json(send, 404, {"error": "run not found"})
            return
        await self._json(send, 200, run)

    # ------------------------------------------------------------------
    # API: data browser (MCP JSON document store)
    # ------------------------------------------------------------------
    @staticmethod
    def _data_store():
        """Return the shared MCP document store.

        Imported lazily so the admin console still boots if the ``growmcp``
        package is unavailable (e.g. someone runs the admin app standalone).
        Because ``http_server`` hosts the MCP app and the admin app in the same
        process, this is the *same* singleton the MCP tools write through, so
        the single connection lock covers both readers and writers.
        """
        from growmcp.storage import get_data_store

        return get_data_store()

    async def _route_data(self, scope, receive, send, path: str, method: str):
        try:
            store = self._data_store()
        except Exception as exc:  # pragma: no cover - defensive
            await self._json(
                send, 500, {"error": f"data store unavailable: {exc}"}
            )
            return

        qs = urllib.parse.parse_qs(scope.get("query_string", b"").decode())

        def q(name: str, default: str | None = None) -> str | None:
            value = qs.get(name, [default])[0]
            return value if value not in ("", None) else default

        try:
            if path == "/admin/api/data/collections" and method == "GET":
                await self._json(
                    send,
                    200,
                    {"collections": store.collections(), "stats": store.stats()},
                )
                return

            if path == "/admin/api/data/documents" and method == "GET":
                collection = q("collection")
                if not collection:
                    await self._json(send, 400, {"error": "collection is required"})
                    return
                try:
                    page = max(0, int(q("page", "0")))
                    page_size = max(1, min(int(q("page_size", "25")), 100))
                except ValueError:
                    page, page_size = 0, 25
                result = store.list(
                    collection=collection,
                    key_prefix=q("key_prefix"),
                    tag=q("tag"),
                    limit=page_size,
                    offset=page * page_size,
                    include_values=False,
                )
                result["page"] = page
                result["page_size"] = page_size
                await self._json(send, 200, result)
                return

            if path == "/admin/api/data/document" and method == "GET":
                collection, key = q("collection"), q("key")
                if not collection or not key:
                    await self._json(
                        send, 400, {"error": "collection and key are required"}
                    )
                    return
                doc = store.get(collection, key)
                if doc is None:
                    await self._json(send, 404, {"error": "document not found"})
                    return
                await self._json(send, 200, doc)
                return

            if path == "/admin/api/data/document" and method == "POST":
                body = await self._read_json(receive)
                collection = str(body.get("collection", "")).strip()
                key = str(body.get("key", "")).strip()
                if not collection or not key:
                    await self._json(
                        send, 400, {"error": "collection and key are required"}
                    )
                    return
                if "data" not in body:
                    await self._json(send, 400, {"error": "'data' is required"})
                    return
                result = store.put(
                    collection=collection,
                    data=body["data"],
                    key=key,
                    tags=body.get("tags"),
                )
                await self._json(send, 200, {"ok": True, **result})
                return

            if path == "/admin/api/data/document" and method == "DELETE":
                collection, key = q("collection"), q("key")
                if not collection or not key:
                    await self._json(
                        send, 400, {"error": "collection and key are required"}
                    )
                    return
                await self._json(
                    send, 200, {"ok": True, "deleted": store.delete(collection, key)}
                )
                return

            if path == "/admin/api/data/collection" and method == "DELETE":
                collection = q("collection")
                if not collection:
                    await self._json(send, 400, {"error": "collection is required"})
                    return
                count = store.delete_collection(collection)
                await self._json(send, 200, {"ok": True, "deleted_count": count})
                return
        except Exception as exc:
            # Validation failures from the store (bad names, oversized docs,
            # malformed JSON) surface as a readable 400 rather than a 500.
            await self._json(send, 400, {"error": str(exc)})
            return

        await self._json(send, 404, {"error": "not found"})


# ---------------------------------------------------------------------------
# Console HTML (single page, tabs: Dashboard + Settings + Data)
# ---------------------------------------------------------------------------
INDEX_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Groww Routine Admin</title>
<link rel="stylesheet" href="/admin/static/style.css">
</head>
<body>
<header>
  <h1>Groww Routine Admin</h1>
  <nav>
    <button class="tab-btn active" data-tab="dashboard">Dashboard</button>
    <button class="tab-btn" data-tab="settings">Settings</button>
    <button class="tab-btn" data-tab="data">Data</button>
  </nav>
</header>

<main>
  <!-- Dashboard tab -->
  <section id="tab-dashboard" class="tab-panel active">
    <div class="toolbar">
      <label>Routine
        <select id="run-target"></select>
      </label>
      <button id="btn-run-now" class="btn btn-primary">Run Now</button>
      <span id="run-now-status" class="status"></span>
    </div>
    <div class="filters">
      <label>Routine
        <select id="filter-routine"><option value="">All</option></select>
      </label>
      <label>Trigger
        <select id="filter-trigger">
          <option value="">All</option>
          <option value="scheduled">Scheduled</option>
          <option value="manual">Manual</option>
        </select>
      </label>
      <label>Status
        <select id="filter-status">
          <option value="">All</option>
          <option value="fired">Fired</option>
          <option value="error">Error</option>
        </select>
      </label>
      <button id="btn-refresh" class="btn">Refresh</button>
    </div>
    <table id="runs-table">
      <thead>
        <tr>
          <th>Time</th>
          <th>Routine</th>
          <th>Trigger</th>
          <th>Status</th>
          <th>HTTP</th>
          <th>Run ID</th>
          <th>Response</th>
        </tr>
      </thead>
      <tbody></tbody>
    </table>
    <div class="pagination">
      <button id="btn-prev" class="btn">Prev</button>
      <span id="page-info"></span>
      <button id="btn-next" class="btn">Next</button>
    </div>
  </section>

  <!-- Settings tab -->
  <section id="tab-settings" class="tab-panel">
    <div class="settings-header">
      <h2>Routines</h2>
      <button id="btn-add-routine" class="btn btn-primary">+ Add Routine</button>
    </div>
    <div id="routine-form" class="routine-form hidden">
      <h3 id="routine-form-title">Add Routine</h3>
      <div class="field">
        <label for="r_name">Name</label>
        <input type="text" id="r_name" placeholder="e.g. Morning Analysis">
      </div>
      <div class="field">
        <label for="r_url">Routine URL</label>
        <input type="text" id="r_url" placeholder="https://api.anthropic.com/v1/claude_code/routines/.../fire">
      </div>
      <div class="field">
        <label for="r_token">Token</label>
        <input type="password" id="r_token" placeholder="sk-ant-oat01-...">
      </div>
      <div class="field">
        <label for="r_cron">Cron expression</label>
        <input type="text" id="r_cron" placeholder="*/10 9-14 * * mon-fri;0,10,20,30 15 * * mon-fri">
        <p class="hint">Separate multiple expressions with <code>;</code>. Format: <code>minute hour day-of-month month day-of-week</code></p>
      </div>
      <div class="field">
        <label for="r_timezone">Timezone</label>
        <input type="text" id="r_timezone" placeholder="Asia/Kolkata">
      </div>
      <div class="field">
        <label for="r_extra">Extra text (body)</label>
        <input type="text" id="r_extra" placeholder="Scheduled trigger from Groww MCP container.">
      </div>
      <div class="field">
        <label for="r_enabled">Enabled</label>
        <select id="r_enabled">
          <option value="true">Enabled</option>
          <option value="false">Disabled</option>
        </select>
      </div>
      <div class="field-row">
        <button id="btn-save-routine" class="btn btn-primary">Save Routine</button>
        <button id="btn-cancel-routine" class="btn">Cancel</button>
        <span id="routine-status" class="status"></span>
      </div>
      <input type="hidden" id="r_id" value="">
    </div>

    <div id="routines-list"></div>
    <div id="scheduler-state" class="state"></div>
  </section>

  <!-- Data tab: browse the MCP JSON document store -->
  <section id="tab-data" class="tab-panel">
    <div class="settings-header">
      <h2>Stored Data</h2>
      <button id="btn-data-refresh" class="btn">Refresh</button>
    </div>
    <p class="hint">
      Documents written by the MCP <code>store_data</code> tool. Stored in a
      separate SQLite file from the scheduler settings.
    </p>

    <div id="data-stats" class="state"></div>

    <div class="data-layout">
      <aside class="data-sidebar">
        <h3>Collections</h3>
        <div id="collections-list"></div>
      </aside>

      <div class="data-main">
        <div class="filters">
          <label>Key prefix
            <input type="text" id="data-filter-prefix" placeholder="e.g. 2026-02">
          </label>
          <label>Tag
            <input type="text" id="data-filter-tag" placeholder="e.g. swing">
          </label>
          <button id="btn-data-apply" class="btn">Apply</button>
          <button id="btn-data-wipe" class="btn btn-danger hidden">Delete collection</button>
        </div>
        <table id="data-table">
          <thead>
            <tr>
              <th>Key</th>
              <th>Tags</th>
              <th>Ver</th>
              <th>Size</th>
              <th>Updated</th>
              <th>Expires</th>
              <th></th>
            </tr>
          </thead>
          <tbody></tbody>
        </table>
        <div class="pagination">
          <button id="btn-data-prev" class="btn">Prev</button>
          <span id="data-page-info"></span>
          <button id="btn-data-next" class="btn">Next</button>
        </div>
      </div>
    </div>
  </section>
</main>

<script src="/admin/static/app.js"></script>
</body>
</html>
"""