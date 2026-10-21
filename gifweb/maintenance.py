"""Background housekeeping: delete expired jobs and stale scratch files."""
from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path
from threading import Event, Thread

from .config import Settings
from .store import JobStore, remove_job_files
from .util import JOB_ID_RE

log = logging.getLogger(__name__)


def _sweep_orphans(directory: Path, store: JobStore, cutoff: float) -> int:
    """Remove job-shaped folders / preview scratch files older than cutoff that no job owns."""
    removed = 0
    if not directory.exists():
        return removed
    for entry in directory.iterdir():
        owned = JOB_ID_RE.match(entry.name) and store.exists(entry.name)
        if owned:
            continue
        try:
            if entry.stat().st_mtime >= cutoff:
                continue
            if entry.is_dir():
                if entry.name == "_preview":
                    removed += _sweep_orphans(entry, store, cutoff)
                    continue
                shutil.rmtree(entry, ignore_errors=True)
            else:
                entry.unlink(missing_ok=True)
            removed += 1
        except OSError:
            continue
    return removed


def run_cleanup(store: JobStore, settings: Settings) -> dict:
    """One cleanup pass. Returns counts for logging/tests."""
    expired = store.expired(settings.job_ttl_hours)
    for job_id in expired:
        remove_job_files(job_id, settings.upload_dir, settings.output_dir)
        store.delete(job_id)
    # Scratch files (previews, half-written uploads) get a shorter, fixed grace period.
    cutoff = time.time() - max(settings.job_ttl_hours, 1) * 3600
    orphans = _sweep_orphans(settings.upload_dir, store, cutoff) + _sweep_orphans(settings.output_dir, store, cutoff)
    if expired or orphans:
        log.info("Cleanup removed %d expired job(s) and %d orphan item(s)", len(expired), orphans)
    return {"expired": len(expired), "orphans": orphans}


def start_cleanup_thread(store: JobStore, settings: Settings) -> Event:
    stop = Event()

    def loop() -> None:
        interval = max(settings.cleanup_interval_minutes, 1) * 60
        while not stop.wait(interval):
            try:
                run_cleanup(store, settings)
            except Exception:  # pylint: disable=broad-except
                log.exception("Cleanup pass failed")

    Thread(target=loop, name="gifweb-cleanup", daemon=True).start()
    return stop
