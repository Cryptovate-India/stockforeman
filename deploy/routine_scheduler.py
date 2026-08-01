"""Background worker that fires a Claude Code Routine on a schedule.

This runs *in-process* inside the same Azure Container App as the MCP HTTP
server (see ``http_server.py``). Because the container app is configured with a
single always-on replica (``--min-replicas 1 --max-replicas 1`` in
``deploy.sh``), an in-process scheduler is reliable and cannot double-fire.

Schedule (Asia/Kolkata, weekdays only):
    Every 10 minutes from 09:00 to 15:30 inclusive.

We express that with two cron triggers so the 15:30 cap is exact:
    * hour 9-14, minute */10   -> 09:00, 09:10, ... 14:50
    * hour 15,   minute 0,10,20,30 -> 15:00, 15:10, 15:20, 15:30

Configuration (environment variables)
-------------------------------------
ROUTINE_SCHEDULER_ENABLED : "true" to start the worker (default "false").
CLAUDE_ROUTINE_URL        : full ``.../fire`` endpoint to POST to.
CLAUDE_ROUTINE_TOKEN      : the ``sk-ant-oat01-...`` bearer token (inject as an
                            Azure Container Apps secret; never bake into image).
ROUTINE_EXTRA_TEXT        : optional ``text`` value sent in the JSON body.
ROUTINE_TIMEZONE          : IANA tz name (default "Asia/Kolkata").
ANTHROPIC_VERSION         : default "2023-06-01".
ANTHROPIC_BETA            : default "experimental-cc-routine-2026-04-01".

.. important::
   If you ever raise ``max-replicas`` above 1, every replica would run its own
   scheduler and fire duplicates. In that case switch to a leader lock or move
   this to a dedicated Azure Container Apps *Job* with a cron schedule.
"""

from __future__ import annotations

import json
import logging
import os
import urllib.request
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

logger = logging.getLogger("routine_scheduler")

DEFAULT_URL = (
    "https://api.anthropic.com/v1/claude_code/routines/"
    "trig_01EEvbdi88evHYFApjuGTUaq/fire"
)
DEFAULT_TIMEZONE = "Asia/Kolkata"
DEFAULT_ANTHROPIC_VERSION = "2023-06-01"
DEFAULT_ANTHROPIC_BETA = "experimental-cc-routine-2026-04-01"


def _env_flag(name: str, default: bool = False) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def fire_routine() -> None:
    """POST to the Claude routine ``fire`` endpoint.

    Any exception is caught and logged so a transient failure never kills the
    scheduler thread.
    """
    url = os.environ.get("CLAUDE_ROUTINE_URL", DEFAULT_URL)
    token = os.environ.get("CLAUDE_ROUTINE_TOKEN", "").strip()
    if not token:
        logger.warning("CLAUDE_ROUTINE_TOKEN is not set; skipping routine fire.")
        return

    extra_text = os.environ.get(
        "ROUTINE_EXTRA_TEXT", "Scheduled trigger from Groww MCP container."
    )
    body = json.dumps({"text": extra_text}).encode()

    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header(
        "anthropic-version",
        os.environ.get("ANTHROPIC_VERSION", DEFAULT_ANTHROPIC_VERSION),
    )
    req.add_header(
        "anthropic-beta",
        os.environ.get("ANTHROPIC_BETA", DEFAULT_ANTHROPIC_BETA),
    )
    req.add_header("Content-Type", "application/json")

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            status = resp.status
            payload = resp.read().decode(errors="replace")
            logger.info("Routine fired: HTTP %s %s", status, payload[:500])
    except urllib.error.HTTPError as exc:  # noqa: PERF203
        detail = exc.read().decode(errors="replace") if exc.fp else ""
        logger.error("Routine fire failed: HTTP %s %s", exc.code, detail[:500])
    except Exception as exc:  # pragma: no cover - defensive
        logger.error("Routine fire error: %s", exc)


def start_scheduler() -> BackgroundScheduler | None:
    """Start the background scheduler if enabled. Returns the scheduler or None."""
    if not _env_flag("ROUTINE_SCHEDULER_ENABLED", False):
        logger.info("Routine scheduler disabled (set ROUTINE_SCHEDULER_ENABLED=true).")
        return None

    tz_name = os.environ.get("ROUTINE_TIMEZONE", DEFAULT_TIMEZONE)
    try:
        tz = ZoneInfo(tz_name)
    except Exception as exc:  # pragma: no cover - defensive
        logger.error("Invalid ROUTINE_TIMEZONE %r (%s); falling back to UTC.", tz_name, exc)
        tz = ZoneInfo("UTC")

    scheduler = BackgroundScheduler(timezone=tz)

    # 09:00 .. 14:50 every 10 minutes, Mon-Fri
    scheduler.add_job(
        fire_routine,
        CronTrigger(
            day_of_week="mon-fri",
            hour="9-14",
            minute="*/10",
            timezone=tz,
        ),
        id="routine_morning",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=120,
    )

    # 15:00, 15:10, 15:20, 15:30 (cap at 15:30), Mon-Fri
    scheduler.add_job(
        fire_routine,
        CronTrigger(
            day_of_week="mon-fri",
            hour="15",
            minute="0,10,20,30",
            timezone=tz,
        ),
        id="routine_close",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=120,
    )

    scheduler.start()
    logger.info(
        "Routine scheduler started (tz=%s): every 10 min 09:00-15:30 IST, Mon-Fri.",
        tz_name,
    )
    return scheduler


if __name__ == "__main__":
    # Allow manual/local testing:  python deploy/routine_scheduler.py
    logging.basicConfig(level=logging.INFO)
    if _env_flag("ROUTINE_FIRE_NOW", False):
        fire_routine()
    else:
        sched = start_scheduler()
        if sched is None:
            print("Scheduler not enabled. Set ROUTINE_SCHEDULER_ENABLED=true.")
        else:
            import time

            print("Scheduler running. Press Ctrl+C to exit.")
            try:
                while True:
                    time.sleep(60)
            except (KeyboardInterrupt, SystemExit):
                sched.shutdown()
