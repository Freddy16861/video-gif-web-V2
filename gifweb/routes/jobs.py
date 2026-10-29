"""Recent-job list shown on the upload page."""
from __future__ import annotations

from flask import Blueprint, jsonify

from ..store import ACTIVE_STATUSES, remove_job_files
from . import svc

bp = Blueprint("jobs", __name__)

FINISHED_STATUSES = {"completed", "failed", "cancelled"}
CANCELLABLE_STATUSES = {"queued", "running"}
MAX_LISTED = 30


def _summary(job_id: str, task: dict, state: dict) -> dict:
    reviewable = bool(state.get("frames_ready")) and task.get("status") in {"review", "completed"}
    return {
        "id": job_id,
        "status": task.get("status"),
        "progress": task.get("progress", 0),
        "message": task.get("message", ""),
        "error": task.get("error"),
        "download_url": task.get("download_url"),
        "review_url": state.get("review_url") if reviewable else None,
        "source_name": state.get("source_name") or job_id[:8],
        "file_type": state.get("file_type"),
        "output_mode": state.get("output_mode"),
        "frame_count": state.get("frame_count"),
        "created_at": state.get("created_at"),
    }


@bp.get("/api/jobs")
def list_jobs():
    store = svc().store
    jobs = []
    for job_id in store.job_ids():
        task = store.task(job_id)
        if task is not None:
            jobs.append(_summary(job_id, task, store.state(job_id)))
    jobs.sort(key=lambda item: item["created_at"] or "", reverse=True)
    return jsonify(jobs[:MAX_LISTED])


def _remove(job_id: str) -> None:
    s = svc()
    remove_job_files(job_id, s.settings.upload_dir, s.settings.output_dir)
    s.store.delete(job_id)


@bp.delete("/api/jobs/<jobid:job_id>")
def delete_job(job_id: str):
    store = svc().store
    task = store.task(job_id)
    if task is None:
        return jsonify({"error": "任务不存在或已过期"}), 404
    if task.get("status") in ACTIVE_STATUSES:
        return jsonify({"error": "任务仍在处理，暂时不能删除"}), 409
    _remove(job_id)
    return jsonify({"ok": True})


@bp.post("/api/jobs/<jobid:job_id>/cancel")
def cancel_job(job_id: str):
    """Stop a queued or running job; its frames, GPU and memory are freed by the worker."""
    store = svc().store
    task = store.task(job_id)
    if task is None:
        return jsonify({"error": "任务不存在或已过期"}), 404
    if task.get("status") not in CANCELLABLE_STATUSES:
        return jsonify({"error": "任务已结束或正在写出文件，无法取消"}), 409
    store.request_cancel(job_id)
    if task.get("status") == "queued":  # the worker will see the flag as soon as it picks the job up
        store.update_task(job_id, status="cancelled", progress=0, message="已取消")
    else:
        store.update_task(job_id, message="正在取消…")
    return jsonify({"ok": True})


@bp.post("/api/jobs/clear-finished")
def clear_finished():
    store = svc().store
    removed = 0
    for job_id in store.job_ids():
        task = store.task(job_id) or {}
        if task.get("status") in FINISHED_STATUSES:
            _remove(job_id)
            removed += 1
    return jsonify({"ok": True, "removed": removed})
