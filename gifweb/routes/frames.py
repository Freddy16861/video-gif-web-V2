"""JSON API for the per-frame review UI."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from flask import Blueprint, abort, jsonify, request, send_from_directory, url_for

from ..services import frame_ops
from ..services.background import BackgroundModelError
from ..services.frame_ops import FrameError, find_frame, frame_payload
from ..util import clamp, utc_timestamp
from . import svc

log = logging.getLogger(__name__)
bp = Blueprint("frames", __name__)


@bp.errorhandler(FrameError)
def frame_error(exc: FrameError):
    return jsonify({"error": exc.message}), exc.status


@bp.errorhandler(BackgroundModelError)
def model_error(exc: BackgroundModelError):
    return jsonify({"error": str(exc)}), 500


def _state(job_id: str, *, need_ready: bool = True) -> dict:
    try:
        state = svc().store.state(job_id)
    except KeyError:
        raise FrameError("任务不存在或已过期", 404) from None
    if need_ready and not state.get("frames_ready"):
        raise FrameError("帧尚未准备好", 409)
    return state


def _with_urls(job_id: str, frame: dict, bust: Optional[str] = None) -> dict:
    suffix = f"?t={bust}" if bust else ""
    payload = frame_payload(job_id, frame)
    payload["thumbnail_url"] = url_for("frames.serve_thumbnail", job_id=job_id, filename=frame["thumbnail"]) + suffix
    payload["image_url"] = url_for("frames.serve_image", job_id=job_id, filename=frame["filename"]) + suffix
    return payload


def _commit(job_id: str, message: str, status: str = "review") -> None:
    store = svc().store
    store.update_task(job_id, status=status, message=message)
    store.save(job_id)


@bp.get("/frames/<jobid:job_id>")
def list_frames(job_id: str):
    state = _state(job_id)
    frames = state.get("frames", [])
    keys = ("gif_settings", "crop_margins", "selected_bbox", "pingpong_default", "remove_bg",
            "watermark_settings", "review_url", "updated_at", "legacy_flow", "last_parameters",
            "model_name", "output_mode", "file_type", "reverse_appended")
    body = {key: state.get(key) for key in keys}
    body.update(job_id=job_id, frames=[_with_urls(job_id, f) for f in frames], frame_count=len(frames),
                deleted_count=sum(1 for f in frames if f.get("deleted")),
                confirmed_count=sum(1 for f in frames if f.get("confirmed")))
    return jsonify(body)


def _send(job_id: str, key: str, filename: str):
    state = _state(job_id, need_ready=False)
    directory = state.get(key)
    if not directory:
        abort(404)
    name = Path(filename).name
    if not (Path(directory) / name).is_file():
        abort(404)
    return send_from_directory(directory, name)


@bp.get("/frames/<jobid:job_id>/media/<path:filename>")
def serve_image(job_id: str, filename: str):
    return _send(job_id, "processed_dir", filename)


@bp.get("/frames/<jobid:job_id>/thumbnails/<path:filename>")
def serve_thumbnail(job_id: str, filename: str):
    return _send(job_id, "thumb_dir", filename)


@bp.post("/frames/<jobid:job_id>/<int:frame_index>/reprocess")
def reprocess(job_id: str, frame_index: int):
    state = _state(job_id)
    payload = request.get_json(silent=True) or {}
    with svc().store.lock(job_id):
        frame = find_frame(state, frame_index)
        frame_ops.reprocess_frame(state, frame, payload)
        _commit(job_id, f"第 {frame_index} 帧已重新抠图")
        return jsonify({"frame": _with_urls(job_id, frame, frame["last_updated"])})


@bp.post("/frames/<jobid:job_id>/<int:frame_index>/mask")
def mask(job_id: str, frame_index: int):
    state = _state(job_id)
    payload = request.get_json(silent=True) or {}
    with svc().store.lock(job_id):
        frame = find_frame(state, frame_index)
        frame_ops.apply_mask(state, frame, payload)
        _commit(job_id, f"第 {frame_index} 帧已手动编辑")
        return jsonify({"frame": _with_urls(job_id, frame, frame["last_updated"])})


@bp.post("/frames/<jobid:job_id>/<int:frame_index>/inpaint")
def inpaint(job_id: str, frame_index: int):
    state = _state(job_id)
    payload = request.get_json(silent=True) or {}
    try:
        radius = clamp(int(payload.get("radius", 3)), 1, 32)
    except (TypeError, ValueError):
        raise FrameError("参数无效") from None
    apply_all = bool(payload.get("apply_all", False))
    with svc().store.lock(job_id):
        if apply_all:
            targets = [f for f in state.get("frames", []) if not f.get("deleted")]
        else:
            targets = [find_frame(state, frame_index)]
        updated = frame_ops.inpaint_frames(state, targets, payload, radius)
        _commit(job_id, "已对全部保留帧去水印" if apply_all else f"第 {frame_index} 帧已去水印")
        if apply_all:
            return jsonify({"ok": True, "updated": updated})
        return jsonify({"frame": _with_urls(job_id, targets[0], targets[0]["last_updated"])})


@bp.post("/frames/<jobid:job_id>/smooth")
def smooth(job_id: str):
    state = _state(job_id)
    payload = request.get_json(silent=True) or {}
    try:
        strength = clamp(float(payload.get("strength", 0.5)), 0.0, 1.0)
    except (TypeError, ValueError):
        raise FrameError("平滑强度无效") from None
    with svc().store.lock(job_id):
        count = frame_ops.smooth_frames(state, strength)
        _commit(job_id, "已完成时序平滑")
    return jsonify({"ok": True, "updated": count})


def _set_flag(job_id: str, frame_index: int, **changes):
    state = _state(job_id, need_ready=False)
    with svc().store.lock(job_id):
        frame = find_frame(state, frame_index)
        frame.update(changes)
        now = utc_timestamp()
        frame["last_updated"] = state["updated_at"] = now
        svc().store.save(job_id)
        return jsonify({"frame": _with_urls(job_id, frame)})


@bp.delete("/frames/<jobid:job_id>/<int:frame_index>")
def delete_frame(job_id: str, frame_index: int):
    return _set_flag(job_id, frame_index, deleted=True, confirmed=False)


@bp.post("/frames/<jobid:job_id>/<int:frame_index>/restore")
def restore_frame(job_id: str, frame_index: int):
    return _set_flag(job_id, frame_index, deleted=False)


@bp.post("/frames/<jobid:job_id>/<int:frame_index>/confirm")
def confirm_frame(job_id: str, frame_index: int):
    payload = request.get_json(silent=True) or {}
    return _set_flag(job_id, frame_index, confirmed=bool(payload.get("confirmed", True)))


@bp.post("/frames/<jobid:job_id>/finalize")
def finalize(job_id: str):
    s = svc()
    state = _state(job_id)
    payload = request.get_json(silent=True) or {}
    with s.store.lock(job_id):
        s.store.update_task(job_id, status="finalizing", progress=90, message="正在生成最终文件", download_url=None)
        try:
            result = frame_ops.finalize(state, job_id, payload, s.settings.output_dir)
        except Exception:
            s.store.update_task(job_id, status="review", message="生成失败，请重试")
            raise
        s.store.update_task(job_id, status="completed", progress=100, message="已生成，可以下载了",
                            download_url=result["download_url"], review_url=state.get("review_url"))
        s.store.save(job_id)
    return jsonify(result)
