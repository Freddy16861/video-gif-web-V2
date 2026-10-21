"""The background job: extract frames, clean watermark, matte, crop, then hand over to review."""
from __future__ import annotations

import logging
import shutil
from pathlib import Path

from PIL import Image

from ..config import Settings
from ..options import JobOptions
from ..store import JobStore, remove_job_files
from ..util import boxes_to_metadata, utc_timestamp
from . import imaging
from .background import BackgroundModelError, remove_background_parallel
from .frame_ops import generate_thumbnail
from .media import FFmpegError, extract_frames, prepare_image_frames
from .outputs import extension_for, write_output

log = logging.getLogger(__name__)


def job_dirs(settings: Settings, job_id: str) -> dict[str, Path]:
    root = settings.upload_dir / job_id
    dirs = {"job_dir": root, "source_dir": root / "source", "processed_dir": root / "frames",
            "thumb_dir": root / "thumbs", "trash_dir": root / "trash"}
    for directory in dirs.values():
        directory.mkdir(parents=True, exist_ok=True)
    return dirs


def frame_params(options: JobOptions, watermark_enabled: bool) -> dict:
    return {"model": options.model, "feather": options.feather, "grow": options.grow,
            "selected_bbox": options.selected_bbox, "remove_bg": options.remove_bg,
            "remove_watermark": watermark_enabled, "watermark_radius": options.watermark_radius,
            "threshold": options.threshold}


def init_state(state: dict, settings: Settings, job_id: str, options: JobOptions, file_type: str) -> bool:
    """Populate the job state the review UI reads. Returns whether watermark removal is active."""
    dirs = job_dirs(settings, job_id)
    watermark_enabled = bool((options.remove_watermark or options.watermark_boxes) and imaging.HAS_CV2)
    state.update({k: str(v) for k, v in dirs.items()})
    state.update(
        options=options.to_dict(),
        output_mode=options.output_mode,
        file_type=file_type,
        remove_bg=options.remove_bg,
        watermark_settings={"enabled": watermark_enabled, "radius": options.watermark_radius,
                            "manual_boxes": options.watermark_boxes},
        selected_bbox=options.selected_bbox,
        crop_margins=options.crop_margins,
        gif_settings={"fps": options.fps, "threshold": options.threshold,
                      "colors": options.colors, "optimize": options.optimize},
        default_workers=options.workers,
        pingpong_default=options.pingpong,
        legacy_flow=options.legacy_flow,
        model_name=options.model,
        width=options.width,
        last_parameters=frame_params(options, watermark_enabled),
        updated_at=utc_timestamp(),
    )
    return watermark_enabled


def run_job(store: JobStore, settings: Settings, job_id: str, upload_path: Path,
            options: JobOptions, file_type: str) -> None:
    def update(**kwargs):
        store.update_task(job_id, **kwargs)

    try:
        update(status="running", progress=10, message="正在准备源帧")
        state = store.state(job_id)
        watermark_enabled = init_state(state, settings, job_id, options, file_type)
        dirs = {k: Path(state[k]) for k in ("job_dir", "source_dir", "processed_dir", "thumb_dir")}

        if file_type == "image":
            sources = prepare_image_frames(upload_path, dirs["source_dir"], options.width)
        else:
            sources = extract_frames(upload_path, dirs["source_dir"], options.fps, options.width,
                                     settings.max_frames)
        processed: list[Path] = []
        for src in sorted(sources):
            dest = dirs["processed_dir"] / src.name
            shutil.copy(src, dest)
            processed.append(dest)

        frame_watermarks = _clean_watermarks(update, processed, options, watermark_enabled)
        _matte(update, processed, options)

        if options.smooth > 0 and options.remove_bg:
            update(progress=65, message="时序平滑中")
            imaging.smooth_alpha_sequence(processed, options.smooth)

        if processed and any(options.crop_margins.values()):
            update(progress=70, message="正在裁剪")
            frame_watermarks = _crop_all(processed, options, frame_watermarks)

        if options.legacy_flow:
            _finish_directly(store, settings, job_id, processed, options, file_type, update)
            return

        records = []
        for idx, path in enumerate(processed):
            thumb_name = f"{path.stem}_thumb.png"
            generate_thumbnail(path, dirs["thumb_dir"] / thumb_name)
            records.append({
                "index": idx, "filename": path.name, "source_filename": path.name,
                "thumbnail": thumb_name, "deleted": False, "confirmed": False,
                "last_updated": utc_timestamp(),
                "params": frame_params(options, watermark_enabled),
                "manual_mask": None,
                "watermarks": frame_watermarks.get(path.name, []),
            })
        with store.lock(job_id):
            state.update(frames=records, frames_ready=True, reverse_appended=False,
                         review_url=f"/review/{job_id}", frame_count=len(records),
                         updated_at=utc_timestamp())
        update(status="review", progress=100, message="帧已就绪，等待检查", download_url=None,
               review_url=state["review_url"])
    except BackgroundModelError as exc:
        _fail(store, settings, job_id, str(exc))
    except FFmpegError as exc:
        _fail(store, settings, job_id, str(exc))
    except Exception as exc:  # pylint: disable=broad-except
        log.exception("Job %s failed", job_id)
        _fail(store, settings, job_id, f"处理失败：{exc}")
    finally:
        upload_path.unlink(missing_ok=True)


def _fail(store: JobStore, settings: Settings, job_id: str, message: str) -> None:
    log.error("Job %s failed: %s", job_id, message)
    remove_job_files(job_id, settings.upload_dir, settings.output_dir)
    if store.exists(job_id):
        state = store.state(job_id)
        state["frames_ready"] = False
        store.update_task(job_id, status="failed", progress=100, message="处理失败", error=message)


def _clean_watermarks(update, processed, options, enabled) -> dict[str, list]:
    result: dict[str, list] = {path.name: [] for path in processed}
    if not processed:
        return result
    total = len(processed)
    if options.watermark_boxes:
        metadata = boxes_to_metadata(options.watermark_boxes)
        for idx, path in enumerate(processed, start=1):
            with Image.open(path) as img:
                imaging.remove_watermark_boxes(img.convert("RGBA"), options.watermark_boxes,
                                               options.watermark_radius).save(path)
            result[path.name] = [dict(item) for item in metadata]
            update(progress=25 + int(8 * idx / total), message=f"去水印 {idx}/{total}")
    elif enabled:
        update(progress=25, message="正在检测水印")
        for idx, path in enumerate(processed, start=1):
            with Image.open(path) as img:
                cleaned, boxes = imaging.apply_watermark_removal(img.convert("RGBA"), options.watermark_radius)
                if boxes:
                    cleaned.save(path)
            result[path.name] = boxes
            update(progress=25 + int(8 * idx / total), message=f"去水印 {idx}/{total}")
    elif options.remove_watermark and not imaging.HAS_CV2:
        update(progress=30, message="未安装 OpenCV，已跳过去水印")
    return result


def _matte(update, processed, options) -> None:
    if options.remove_bg and processed:
        total, done = len(processed), 0

        def tick() -> None:
            nonlocal done
            done += 1
            update(progress=35 + int(30 * done / total), message=f"抠图 {done}/{total}")

        update(progress=35, message="正在加载抠图模型并抠图")
        remove_background_parallel(processed, options.model, options.feather, options.grow,
                                   options.workers, options.selected_bbox, tick)
        return
    update(progress=35, message="跳过抠图")
    if options.selected_bbox:
        for path in processed:
            with Image.open(path) as img:
                imaging.apply_component_bbox(img.convert("RGBA"), options.selected_bbox).save(path)


def _crop_all(processed, options, frame_watermarks) -> dict[str, list]:
    adjusted: dict[str, list] = {}
    for path in processed:
        with Image.open(path) as img:
            cropped, regions = imaging.crop_to_margins(img.convert("RGBA"), options.crop_margins,
                                                       frame_watermarks.get(path.name, []))
        cropped.save(path)
        adjusted[path.name] = regions
    return adjusted


def _finish_directly(store, settings, job_id, processed, options, file_type, update) -> None:
    """Legacy flow: skip the review step and write the output right away."""
    mode = "png" if file_type == "image" else options.output_mode
    update(progress=85, message="正在导出")
    filename = f"{job_id}{extension_for(mode, len(processed))}"
    write_output(mode, processed, settings.output_dir / job_id / filename, fps=options.fps,
                 threshold=options.threshold, colors=options.colors, pingpong=options.pingpong,
                 optimize=options.optimize)
    shutil.rmtree(settings.upload_dir / job_id, ignore_errors=True)
    state = store.state(job_id)
    state.update(frames_ready=False, last_output=filename, updated_at=utc_timestamp())
    update(status="completed", progress=100, message="完成，可以下载了",
           download_url=f"/download/{job_id}?filename={filename}", review_url=None)
