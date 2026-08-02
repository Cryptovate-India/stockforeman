"""Background worker that fires multiple Claude Code Routines on schedules.

Each routine is configured in the admin SQLite store (see ``deploy/admin/store.py``)
and has its own URL, bearer token, cron expression(s), timezone, and extra text.
Routines can be added/edited/enabled/disabled from the admin console without
redeploying.

This runs *in-process* inside the same Azure Container App as the MCP HTTP
server (see ``http_server.py``). Because the container app is configured with a
single always-on replica (``--min-replicas 1 --max-replicas 1`` in
``deploy.sh``), an in-process scheduler is reliable and cannot double-fire.

Cron expression format
----------------------
Each routine's ``cron_expression`` may contain ONE or MORE cron expressions
separated by ``;``. Each is a standard 5-field cron:
    minute hour day-of-month month day-of-week
e.g. ``*/10 9-14 * * mon-fri;0,10,20,30 15 * * mon-fri``
"""

from __future__ import annotations

import json
import logging
import urllib.request
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from admin.store import Store

logger = logging.getLogger("routine_scheduler")

DEFAULT_ANTHROPIC_VERSION = "2023-06-01"
DEFAULT_ANTHROPIC_BETA = "experimental-cc-routine-2026-04-01"


def _parse_cron_expressions(expr: str) -> list[str]:
    """Split a ``;``-separated cron string into individual expressions."""
    return [e.strip() for e in expr.split(";") if e.strip()]


class RoutineScheduler:
    """Manages one APScheduler job per routine; records every run in the store."""

    def __init__(self, store: Store):
        self.store = store
        self.scheduler: BackgroundScheduler | None = None
        self._anthropic_version = DEFAULT_ANTHROPIC_VERSION
        self._anthropic_beta = DEFAULT_ANTHROPIC_BETA

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def start(self) -> None:
        """Create the scheduler and add a job for every enabled routine."""
        self.scheduler = BackgroundScheduler()
        self._apply_routines()
        self.scheduler.start()
        logger.info("Routine scheduler started with %d routine(s).", self._count_jobs())

    def _count_jobs(self) -> int:
        if self.scheduler is None:
            return 0
        return len(self.scheduler.get_jobs())

    def _apply_routines(self) -> None:
        """(Re)build APScheduler jobs from all enabled routines in the store."""
        if self.scheduler is None:
            return

        for job in self.scheduler.get_jobs():
            job.remove()

        routines = self.store.list_routines()
        added = 0
        for routine in routines:
            if not routine["enabled"]:
                logger.info(
                    "Routine %d (%s) is disabled; skipping schedule.",
                    routine["id"],
                    routine["name"],
                )
                continue

            tz_name = routine["timezone"] or "Asia/Kolkata"
            try:
                tz = ZoneInfo(tz_name)
            except Exception:
                logger.error(
                    "Invalid timezone %r for routine %d; falling back to UTC.",
                    tz_name,
                    routine["id"],
                )
                tz = ZoneInfo("UTC")

            expressions = _parse_cron_expressions(routine["cron_expression"])
            for i, expr in enumerate(expressions):
                try:
                    trigger = CronTrigger.from_crontab(expr, timezone=tz)
                except Exception as exc:
                    logger.error(
                        "Invalid cron expression %r for routine %d: %s",
                        expr,
                        routine["id"],
                        exc,
                    )
                    continue
                self.scheduler.add_job(
                    self._scheduled_fire,
                    trigger,
                    id=f"routine_{routine['id']}_{i}",
                    args=[routine["id"]],
                    max_instances=1,
                    coalesce=True,
                    misfire_grace_time=120,
                )
                added += 1
                logger.info(
                    "Routine %d (%s): scheduled %s",
                    routine["id"],
                    routine["name"],
                    expr,
                )

        logger.info("Scheduled %d job(s) for %d enabled routine(s).",
                    added, sum(1 for r in routines if r["enabled"]))

    def apply_settings(self) -> None:
        """Re-read routines from the store and live-reschedule.

        Called by the admin console after any routine CRUD operation. If the
        scheduler is not running yet, start it; otherwise rebuild all jobs.
        """
        if self.scheduler is None or not self.scheduler.running:
            self.start()
            return
        self._apply_routines()

    def shutdown(self) -> None:
        if self.scheduler is not None:
            self.scheduler.shutdown(wait=False)
            self.scheduler = None
            logger.info("Routine scheduler stopped.")

    # ------------------------------------------------------------------
    # Firing
    # ------------------------------------------------------------------
    def _scheduled_fire(self, routine_id: int) -> None:
        self.fire_routine(routine_id, "scheduled")

    def fire_routine(self, routine_id: int, trigger_type: str = "manual") -> dict:
        """Fire one routine and record the run. Returns the outcome dict."""
        routine = self.store.get_routine(routine_id)
        if routine is None:
            return {"ok": False, "error": f"routine {routine_id} not found"}

        token = (routine["routine_token"] or "").strip()
        url = routine["routine_url"]
        extra_text = routine["extra_text"] or ""
        body = json.dumps({"text": extra_text}).encode()

        run_pk = self.store.add_run(
            routine_id=routine["id"],
            routine_name=routine["name"],
            trigger_type=trigger_type,
            status="fired",
        )

        if not token:
            msg = f"Routine {routine['id']} ({routine['name']}): no token set; skipping."
            logger.warning(msg)
            self.store.update_run(run_pk, status="error", error_message=msg)
            return {"ok": False, "error": msg}

        req = urllib.request.Request(url, data=body, method="POST")
        req.add_header("Authorization", f"Bearer {token}")
        req.add_header("anthropic-version", self._anthropic_version)
        req.add_header("anthropic-beta", self._anthropic_beta)
        req.add_header("Content-Type", "application/json")

        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                status = resp.status
                payload = resp.read().decode(errors="replace")
                run_id = self._extract_run_id(payload)
                self.store.update_run(
                    run_pk,
                    status="fired",
                    http_status=status,
                    response_payload=payload,
                    run_id=run_id,
                )
                logger.info(
                    "Routine %d fired: HTTP %s run_id=%s %s",
                    routine["id"],
                    status,
                    run_id,
                    payload[:500],
                )
                return {
                    "ok": True,
                    "routine_id": routine["id"],
                    "routine_name": routine["name"],
                    "http_status": status,
                    "run_id": run_id,
                    "response": payload,
                }
        except urllib.error.HTTPError as exc:  # noqa: PERF203
            detail = exc.read().decode(errors="replace") if exc.fp else ""
            self.store.update_run(
                run_pk,
                status="error",
                http_status=exc.code,
                response_payload=detail,
                error_message=f"HTTP {exc.code}",
            )
            logger.error("Routine %d fire failed: HTTP %s %s", routine["id"], exc.code, detail[:500])
            return {
                "ok": False,
                "routine_id": routine["id"],
                "routine_name": routine["name"],
                "http_status": exc.code,
                "error": detail,
            }
        except Exception as exc:  # pragma: no cover - defensive
            self.store.update_run(run_pk, status="error", error_message=str(exc))
            logger.error("Routine %d fire error: %s", routine["id"], exc)
            return {
                "ok": False,
                "routine_id": routine["id"],
                "routine_name": routine["name"],
                "error": str(exc),
            }

    @staticmethod
    def _extract_run_id(payload: str) -> str | None:
        """Best-effort parse of a run/execution id from the fire response."""
        try:
            data = json.loads(payload)
        except json.JSONDecodeError:
            return None
        if isinstance(data, dict):
            for key in ("run_id", "runId", "id", "execution_id", "executionId"):
                val = data.get(key)
                if isinstance(val, str) and val:
                    return val
        return None


def start_scheduler(store: Store) -> RoutineScheduler:
    """Create and start the scheduler. Returns the scheduler."""
    scheduler = RoutineScheduler(store)
    scheduler.start()
    return scheduler


if __name__ == "__main__":
    # Allow manual/local testing:  python deploy/routine_scheduler.py
    logging.basicConfig(level=logging.INFO)
    store = Store()
    sched = start_scheduler(store)
    if sched.scheduler is None:
        print("Scheduler not started.")
    else:
        import time

        print("Scheduler running. Press Ctrl+C to exit.")
        try:
            while True:
                time.sleep(60)
        except (KeyboardInterrupt, SystemExit):
            sched.shutdown()