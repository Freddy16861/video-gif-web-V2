"""In-memory job registry persisted to JSON so review sessions survive a restart."""
from __future__ import annotations

import json
import logging
import os
import shutil
import time
from pathlib import Path
from threading import RLock
from typing import Optional

from .util import JOB_ID_RE, utc_timestamp
from .i18n import msg

log = logging.getLogger(__name__)

ACTIVE_STATUSES = {"queued", "running", "finalizing"}


class JobStore:
    def __init__(self, state_dir: Path):
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self._tasks: dict[str, dict] = {}
        self._states: dict[str, dict] = {}
        self._locks: dict[str, RLock] = {}
        self._cancel_requested: set[str] = set()
        self._guard = RLock()

    # ------------------------------------------------------------ registry
    def create(self, job_id: str, task: dict, state: dict) -> None:
        with self._guard:
            self._tasks[job_id] = task
            self._states[job_id] = state
            self._locks[job_id] = RLock()
        self.save(job_id)

    def exists(self, job_id: str) -> bool:
        return job_id in self._states

    def job_ids(self) -> list[str]:
        with self._guard:
            return list(self._states)

    def task(self, job_id: str) -> Optional[dict]:
        with self._guard:
            task = self._tasks.get(job_id)
            return dict(task) if task is not None else None

    def update_task(self, job_id: str, **kwargs) -> None:
        with self._guard:
            self._tasks[job_id].update(kwargs)
        if "status" in kwargs:  # persist transitions, not every progress tick
            self.save(job_id)

    def state(self, job_id: str) -> dict:
        """The live (mutable) state dict. Raises KeyError if the job is unknown."""
        try:
            return self._states[job_id]
        except KeyError:
            raise KeyError(job_id) from None

    def lock(self, job_id: str) -> RLock:
        with self._guard:
            return self._locks.setdefault(job_id, RLock())

    # ------------------------------------------------------------ cancellation
    def request_cancel(self, job_id: str) -> None:
        """Ask the worker running `job_id` to stop at its next progress update."""
        with self._guard:
            self._cancel_requested.add(job_id)

    def cancel_requested(self, job_id: str) -> bool:
        return job_id in self._cancel_requested

    def clear_cancel(self, job_id: str) -> None:
        with self._guard:
            self._cancel_requested.discard(job_id)

    # ------------------------------------------------------------ persistence
    def _path(self, job_id: str) -> Path:
        return self.state_dir / f"{job_id}.json"

    def save(self, job_id: str) -> None:
        with self._guard:
            if job_id not in self._states:
                return
            payload = {"task": self._tasks.get(job_id, {}), "state": self._states[job_id]}
        tmp = self._path(job_id).with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self._path(job_id))
        except OSError:
            log.exception("Could not persist job %s", job_id)

    def load(self) -> int:
        """Reload persisted jobs. Jobs that were mid-flight are marked failed."""
        loaded = 0
        for path in self.state_dir.glob("*.json"):
            job_id = path.stem
            if not JOB_ID_RE.match(job_id):
                continue
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                task, state = payload["task"], payload["state"]
            except (OSError, ValueError, KeyError):
                log.warning("Skipping unreadable job file %s", path)
                continue
            if task.get("status") in ACTIVE_STATUSES:
                task.update(status="failed", progress=100, message=msg("job.interrupted"),
                            error=msg("err.restarted"))
            with self._guard:
                self._tasks[job_id] = task
                self._states[job_id] = state
                self._locks[job_id] = RLock()
            loaded += 1
        return loaded

    # ------------------------------------------------------------ removal
    def delete(self, job_id: str) -> None:
        with self._guard:
            self._tasks.pop(job_id, None)
            self._states.pop(job_id, None)
            self._locks.pop(job_id, None)
            self._cancel_requested.discard(job_id)
        self._path(job_id).unlink(missing_ok=True)

    def expired(self, ttl_hours: float) -> list[str]:
        cutoff = time.time() - ttl_hours * 3600
        stale = []
        for job_id in self.job_ids():
            task = self._tasks.get(job_id, {})
            if task.get("status") in ACTIVE_STATUSES:
                continue
            path = self._path(job_id)
            try:
                touched = path.stat().st_mtime
            except OSError:
                touched = 0
            if touched < cutoff:
                stale.append(job_id)
        return stale


def new_state(job_id: str) -> dict:
    now = utc_timestamp()
    return {"job_id": job_id, "frames": [], "frames_ready": False, "reverse_appended": False,
            "review_url": None, "created_at": now, "updated_at": now}


def new_task() -> dict:
    return {"status": "queued", "progress": 0, "message": msg("job.queued"), "download_url": None,
            "error": None, "review_url": None}


def remove_job_files(job_id: str, upload_dir: Path, output_dir: Path) -> None:
    for directory in (upload_dir / job_id, output_dir / job_id):
        shutil.rmtree(directory, ignore_errors=True)
