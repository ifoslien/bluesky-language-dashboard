"""
Starts data collection and the background jobs that run alongside the dashboard.

Every minute   process finished hours (record actuals, correct models, forecast the next hour)
Every hour     back up the database and merge old 10 minute buckets into hourly ones
Once a day     squash the backup history
"""

import logging
import os
import threading
import time

import backup
import db
import forecast
from collector import Collector

log = logging.getLogger("pipeline")

COLLECT = os.environ.get("COLLECT", "1") == "1"
KEEP_FINE_HOURS = 48

collector = Collector()


def latest_event_s():
    if collector.latest_event_s:
        return collector.latest_event_s
    saved = db.get_meta("latest_event_s")
    return float(saved) if saved else 0.0


def _jobs():
    last_backup = time.time()
    backups_done = 0
    while True:
        time.sleep(60)
        try:
            forecast.process_completed_hours(latest_event_s())
        except Exception:
            log.exception("Forecast update failed")

        if time.time() - last_backup >= 3600:
            last_backup = time.time()
            try:
                cutoff = int((time.time() - KEEP_FINE_HOURS * 3600) // 3600 * 3600)
                db.compact(cutoff)
                backups_done += 1
                backup.backup(squash=backups_done % 24 == 0)
            except Exception:
                log.exception("Backup failed")


def start():
    backup.restore()
    db.init_db()
    if COLLECT:
        collector.start()
    else:
        log.info("COLLECT=0, running on existing data only")
    threading.Thread(target=_jobs, daemon=True).start()


def status():
    return {
        "collecting": COLLECT,
        "connected": collector.connected,
        "posts_seen": collector.posts_seen,
        "latest_event_s": latest_event_s(),
        "uptime_s": time.time() - collector.started_at,
        "simulated": db.get_meta("simulated") == "1",
    }
