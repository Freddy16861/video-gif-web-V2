"""HTML pages: upload form, status, review, download, preview."""
from __future__ import annotations

import base64
import io
import logging
import os
import uuid
from pathlib import Path

from flask import Blueprint, jsonify, redirect, render_template, request, send_from_directory, url_for
from PIL import Image
from werkzeug.exceptions import RequestEntityTooLarge

from ..i18n import msg, reason, tr
from ..options import parse_options
from ..config import VIDEO_ENGINE
from ..services import imaging, video_matting
from ..services.background import BackgroundModelError, release_memory, remove_background
from ..services.media import FFmpegError, extract_preview_frame, resize_to_width
from ..services.pipeline import run_job
from ..store import new_state, new_task
from ..util import clamp, detect_file_type, safe_suffix
from . import svc

log = logging.getLogger(__name__)
bp = Blueprint("pages", __name__)


def _default_workers() -> int:
    return clamp(os.cpu_count() or 1, 1, 8)


def _index(error=None, status: int = 200):
    return render_template("index.html", error=tr(error), default_workers=_default_workers()), status


@bp.route("/", methods=["GET", "POST"])
def index():
    if request.method == "GET":
        return _index()
    s = svc()
    file = request.files.get("video")
    if not file or not file.filename:
        return _index(msg("err.no_file"), 400)
    file_type = detect_file_type(file.filename)
    if file_type == "unknown":
        return _index(msg("err.unsupported"), 400)
    try:
        options = parse_options(request.form, s.settings, _default_workers(), file_type)
    except ValueError as exc:
        return _index(reason(exc), 400)

    job_id = uuid.uuid4().hex
    job_dir = s.settings.upload_dir / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    upload_path = job_dir / f"upload{safe_suffix(file.filename)}"
    file.save(upload_path)

    state = new_state(job_id)
    state["source_name"] = Path(file.filename).name[:120]
    s.store.create(job_id, new_task(), state)
    s.executor.submit(run_job, s.store, s.settings, job_id, upload_path, options, file_type)
    log.info("Job %s queued (%s, %s)", job_id, file_type, options.output_mode)
    return redirect(url_for("pages.status_page", job_id=job_id))


@bp.errorhandler(RequestEntityTooLarge)
def too_large(_exc):
    limit = svc().settings.max_upload_mb
    if request.path == "/preview":
        return jsonify({"error": tr(msg("err.too_large", limit=limit))}), 413
    return _index(msg("err.too_large", limit=limit), 413)


@bp.get("/healthz")
def healthz():
    return "video-gif-web ok", 200, {"Content-Type": "text/plain; charset=utf-8"}


# ---------------------------------------------------------------- preview
@bp.post("/preview")
def preview():
    s = svc()
    file = request.files.get("video")
    if not file or not file.filename:
        return jsonify({"error": tr(msg("err.no_file"))}), 400
    file_type = detect_file_type(file.filename)
    if file_type == "unknown":
        return jsonify({"error": tr(msg("err.unsupported"))}), 400
    try:
        options = parse_options(request.form, s.settings, _default_workers(), file_type)
    except ValueError as exc:
        return jsonify({"error": tr(reason(exc))}), 400

    token = uuid.uuid4().hex
    upload_path = s.settings.preview_dir / f"{token}{safe_suffix(file.filename)}"
    frame_path = s.settings.preview_dir / f"{token}.png"
    file.save(upload_path)
    try:
        if file_type == "image":
            with Image.open(upload_path) as img:
                resize_to_width(img.convert("RGBA"), options.width).save(frame_path)
        else:
            extract_preview_frame(upload_path, frame_path, options.width, options.start)
        with Image.open(frame_path) as img:
            image = img.convert("RGBA")

        if options.remove_bg and options.model == VIDEO_ENGINE:
            prompt = video_matting.SubjectPrompt(points=options.frame_points(), box=options.frame_bbox())
            image = video_matting.preview(image, prompt)
        elif options.remove_bg:
            image = remove_background(image, options.model)
        image = imaging.apply_alpha_adjust(image, options.feather, options.grow)
        image = imaging.crop_to_margins(image, options.crop_margins)

        components = imaging.detect_components(image, options.threshold)
        encoded = base64.b64encode(imaging.image_to_png_bytes(image)).decode("ascii")
        return jsonify({"image": f"data:image/png;base64,{encoded}", "width": image.width,
                        "height": image.height, "components": components,
                        "file_type": file_type})
    except (BackgroundModelError, video_matting.VideoMattingError, FFmpegError) as exc:
        return jsonify({"error": tr(reason(exc))}), 500
    except Exception as exc:  # pylint: disable=broad-except
        log.exception("Preview failed")
        return jsonify({"error": tr(msg("err.preview_failed", reason=reason(exc)))}), 500
    finally:
        frame_path.unlink(missing_ok=True)
        upload_path.unlink(missing_ok=True)
        release_memory()


# ---------------------------------------------------------------- status / review / download
@bp.get("/status/<jobid:job_id>")
def status_page(job_id: str):
    if svc().store.task(job_id) is None:
        return redirect(url_for("pages.index"))
    return render_template("status.html", job_id=job_id)


@bp.get("/status/<jobid:job_id>/data")
def status_data(job_id: str):
    task = svc().store.task(job_id)
    if task is None:
        return jsonify({"error": tr(msg("err.job_missing"))}), 404
    return jsonify({**task, "message": tr(task.get("message")), "error": tr(task.get("error"))})


@bp.get("/review/<jobid:job_id>")
def review_page(job_id: str):
    s = svc()
    try:
        state = s.store.state(job_id)
    except KeyError:
        return redirect(url_for("pages.index"))
    if not state.get("frames_ready"):
        task = s.store.task(job_id) or {}
        if task.get("status") in {"queued", "running"}:
            return redirect(url_for("pages.status_page", job_id=job_id))
        return redirect(url_for("pages.index"))
    return render_template("review.html", job_id=job_id)


@bp.get("/download/<jobid:job_id>")
def download_file(job_id: str):
    s = svc()
    directory = (s.settings.output_dir / job_id).resolve()
    state = s.store.state(job_id) if s.store.exists(job_id) else {}
    requested = Path(request.args.get("filename") or state.get("last_output") or "").name
    target = (directory / requested).resolve() if requested else None
    if target is None or target.parent != directory or not target.is_file():
        return _index(msg("err.file_missing"), 404)
    return send_from_directory(directory, target.name, as_attachment=True)
