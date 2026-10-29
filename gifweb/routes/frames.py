"""JSON API for the review page: the frames to play back, and the final export."""
from __future__ import annotations

import logging
from pathlib import Path

from flask import Blueprint, abort, jsonify, request, send_from_directory, url_for

from ..i18n import msg, tr
from ..services import frame_ops
from ..services.frame_ops import FrameError
from . import svc

log = logging.getLogger(__name__)
bp = Blueprint("frames", __name__)


@bp.errorhandler(FrameError)
def frame_error(exc: FrameError):
    return jsonify({"error": tr(exc.message)}), exc.status


def _state(job_id: str, *, need_ready: bool = True) -> dict:
    try:
        state = svc().store.state(job_id)
    except KeyError:
        raise FrameError(msg("err.job_missing"), 404) from None
    if need_ready and not state.get("frames_ready"):
        raise FrameError(msg("err.frames_not_ready"), 409)
    return state


@bp.get("/frames/<jobid:job_id>")
def list_frames(job_id: str):
    """Frame image URLs in playback order, plus the settings the export form starts from."""
    state = _state(job_id)
    frames = [f for f in state.get("frames", []) if not f.get("deleted")]
    keys = ("gif_settings", "pingpong_default", "remove_bg", "model_name", "output_mode", "file_type",
            "source_name", "updated_at")
    body = {key: state.get(key) for key in keys}
    body.update(job_id=job_id, frame_count=len(frames),
                frames=[url_for("frames.serve_image", job_id=job_id, filename=f["filename"]) for f in frames])
    return jsonify(body)


@bp.get("/frames/<jobid:job_id>/media/<path:filename>")
def serve_image(job_id: str, filename: str):
    state = _state(job_id, need_ready=False)
    directory = state.get("processed_dir")
    if not directory:
        abort(404)
    name = Path(filename).name
    if not (Path(directory) / name).is_file():
        abort(404)
    return send_from_directory(directory, name)


@bp.post("/frames/<jobid:job_id>/finalize")
def finalize(job_id: str):
    s = svc()
    state = _state(job_id)
    payload = request.get_json(silent=True) or {}
    with s.store.lock(job_id):
        s.store.update_task(job_id, status="finalizing", progress=90, message=msg("job.finalizing"), download_url=None)
        try:
            result = frame_ops.finalize(state, job_id, payload, s.settings.output_dir)
        except Exception:
            s.store.update_task(job_id, status="review", message=msg("job.finalize_failed"))
            raise
        s.store.update_task(job_id, status="completed", progress=100, message=msg("job.generated"),
                            download_url=result["download_url"], review_url=state.get("review_url"))
        s.store.save(job_id)
    return jsonify(result)
