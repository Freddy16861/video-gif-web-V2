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

from ..options import parse_options
from ..services import imaging
from ..services.background import BackgroundModelError, remove_background
from ..services.media import FFmpegError, extract_preview_frame, resize_to_width
from ..services.pipeline import run_job
from ..store import new_state, new_task
from ..util import boxes_to_metadata, clamp, detect_file_type, safe_suffix, str_to_bool
from . import svc

log = logging.getLogger(__name__)
bp = Blueprint("pages", __name__)


def _default_workers() -> int:
    return clamp(os.cpu_count() or 1, 1, 8)


def _index(error: str | None = None, status: int = 200):
    return render_template("index.html", error=error, default_workers=_default_workers()), status


@bp.route("/", methods=["GET", "POST"])
def index():
    if request.method == "GET":
        return _index()
    s = svc()
    file = request.files.get("video")
    if not file or not file.filename:
        return _index("请先选择文件", 400)
    file_type = detect_file_type(file.filename)
    if file_type == "unknown":
        return _index("不支持的文件格式", 400)
    try:
        options = parse_options(request.form, s.settings, _default_workers(), file_type)
    except ValueError as exc:
        return _index(str(exc), 400)
    if options.watermark_boxes and not imaging.HAS_CV2:
        return _index("当前环境缺少 OpenCV，暂时无法去水印", 400)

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
        return jsonify({"error": f"文件超过 {limit} MB 上限"}), 413
    return _index(f"文件超过 {limit} MB 上限", 413)


@bp.get("/healthz")
def healthz():
    return "video-gif-web ok", 200, {"Content-Type": "text/plain; charset=utf-8"}


# ---------------------------------------------------------------- preview
@bp.post("/preview")
def preview():
    s = svc()
    file = request.files.get("video")
    if not file or not file.filename:
        return jsonify({"error": "请先选择文件"}), 400
    file_type = detect_file_type(file.filename)
    if file_type == "unknown":
        return jsonify({"error": "不支持的文件格式"}), 400
    try:
        options = parse_options(request.form, s.settings, _default_workers(), file_type)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    remove_flag = str_to_bool(request.form.get("remove_watermark"))
    boxes = options.watermark_boxes
    auto_detect = str_to_bool(request.form.get("detect_watermark")) or (remove_flag and not boxes)
    if (remove_flag or auto_detect) and not imaging.HAS_CV2:
        return jsonify({"error": "去水印需要安装 OpenCV"}), 400

    token = uuid.uuid4().hex
    upload_path = s.settings.preview_dir / f"{token}{safe_suffix(file.filename)}"
    frame_path = s.settings.preview_dir / f"{token}.png"
    file.save(upload_path)
    try:
        if file_type == "image":
            with Image.open(upload_path) as img:
                resize_to_width(img.convert("RGBA"), options.width).save(frame_path)
        else:
            extract_preview_frame(upload_path, frame_path, options.width)
        with Image.open(frame_path) as img:
            image = img.convert("RGBA")

        watermarks: list[dict] = []
        if boxes:
            watermarks = boxes_to_metadata(boxes)
        elif auto_detect:
            watermarks = imaging.detect_watermark_regions(image)
        if remove_flag:
            if boxes:
                image = imaging.remove_watermark_boxes(image, boxes, options.watermark_radius)
            else:
                image, watermarks = imaging.apply_watermark_removal(image, options.watermark_radius)
        if options.remove_bg:
            image = remove_background(image, options.model)
        image = imaging.apply_alpha_adjust(image, options.feather, options.grow)
        image, watermarks = imaging.crop_to_margins(image, options.crop_margins, watermarks)

        components = imaging.detect_components(image, options.threshold)
        encoded = base64.b64encode(imaging.image_to_png_bytes(image)).decode("ascii")
        return jsonify({"image": f"data:image/png;base64,{encoded}", "width": image.width,
                        "height": image.height, "components": components, "watermarks": watermarks,
                        "file_type": file_type})
    except (BackgroundModelError, FFmpegError) as exc:
        return jsonify({"error": str(exc)}), 500
    except Exception as exc:  # pylint: disable=broad-except
        log.exception("Preview failed")
        return jsonify({"error": f"预览失败：{exc}"}), 500
    finally:
        frame_path.unlink(missing_ok=True)
        upload_path.unlink(missing_ok=True)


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
        return jsonify({"error": "任务不存在或已过期"}), 404
    return jsonify(task)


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
        return _index("文件不存在或已过期", 404)
    return send_from_directory(directory, target.name, as_attachment=True)
