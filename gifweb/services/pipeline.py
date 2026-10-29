"""The background job: extract frames, matte, crop, then hand over to the preview."""
from __future__ import annotations

import logging
import shutil
from pathlib import Path

from PIL import Image

from ..config import VIDEO_ENGINE, Settings
from ..i18n import msg, reason, tr
from ..options import JobOptions
from ..store import JobStore, remove_job_files
from ..util import utc_timestamp
from . import imaging, video_matting
from .background import BackgroundModelError, release_memory, remove_background_parallel
from .media import FFmpegError, extract_frames, prepare_image_frames
from .outputs import extension_for, write_output

log = logging.getLogger(__name__)


class JobCancelled(Exception):
    """The user pressed cancel; raised from the next progress update."""


def job_dirs(settings: Settings, job_id: str) -> dict[str, Path]:
    root = settings.upload_dir / job_id
    dirs = {"job_dir": root, "source_dir": root / "source", "processed_dir": root / "frames"}
    for directory in dirs.values():
        directory.mkdir(parents=True, exist_ok=True)
    return dirs


def init_state(state: dict, settings: Settings, job_id: str, options: JobOptions, file_type: str) -> None:
    """Populate the job state the preview page reads."""
    dirs = job_dirs(settings, job_id)
    state.update({k: str(v) for k, v in dirs.items()})
    state.update(
        options=options.to_dict(),
        output_mode=options.output_mode,
        file_type=file_type,
        remove_bg=options.remove_bg,
        selected_bbox=options.selected_bbox,
        crop_margins=options.crop_margins,
        gif_settings={"fps": options.fps, "threshold": options.threshold,
                      "colors": options.colors, "optimize": options.optimize},
        default_workers=options.workers,
        pingpong_default=options.pingpong,
        legacy_flow=options.legacy_flow,
        model_name=options.model,
        width=options.width,
        updated_at=utc_timestamp(),
    )


def run_job(store: JobStore, settings: Settings, job_id: str, upload_path: Path,
            options: JobOptions, file_type: str) -> None:
    def update(**kwargs):
        # Every stage reports progress (per frame while matting), so this is where a cancel lands.
        if store.cancel_requested(job_id):
            raise JobCancelled
        store.update_task(job_id, **kwargs)

    try:
        update(status="running", progress=10, message=msg("job.preparing"))
        state = store.state(job_id)
        init_state(state, settings, job_id, options, file_type)
        dirs = {k: Path(state[k]) for k in ("job_dir", "source_dir", "processed_dir")}

        if file_type == "image":
            sources = prepare_image_frames(upload_path, dirs["source_dir"], options.width)
        else:
            sources = extract_frames(upload_path, dirs["source_dir"], options.fps, options.width,
                                     settings.max_frames, options.start, options.duration)
        processed: list[Path] = []
        for src in sorted(sources):
            dest = dirs["processed_dir"] / src.name
            shutil.copy(src, dest)
            processed.append(dest)

        _matte(update, processed, options)

        # The video engine is temporally consistent already; smoothing would only soften moving edges.
        if options.smooth > 0 and options.remove_bg and options.model != VIDEO_ENGINE:
            update(progress=65, message=msg("job.smoothing"))
            imaging.smooth_alpha_sequence(processed, options.smooth)

        if processed and any(options.crop_margins.values()):
            update(progress=70, message=msg("job.cropping"))
            _crop_all(processed, options)

        if options.legacy_flow:
            _finish_directly(store, settings, job_id, processed, options, file_type, update)
            return

        records = [{"index": idx, "filename": path.name} for idx, path in enumerate(processed)]
        with store.lock(job_id):
            state.update(frames=records, frames_ready=True, reverse_appended=False,
                         review_url=f"/review/{job_id}", frame_count=len(records),
                         updated_at=utc_timestamp())
        update(status="review", progress=100, message=msg("job.ready"), download_url=None,
               review_url=state["review_url"])
    except JobCancelled:
        _cancelled(store, settings, job_id)
    except (BackgroundModelError, video_matting.VideoMattingError) as exc:
        _fail(store, settings, job_id, reason(exc))
    except FFmpegError as exc:
        _fail(store, settings, job_id, reason(exc))
    except Exception as exc:  # pylint: disable=broad-except
        log.exception("Job %s failed", job_id)
        _fail(store, settings, job_id, msg("err.failed", reason=reason(exc)))
    finally:
        upload_path.unlink(missing_ok=True)
        store.clear_cancel(job_id)
        release_memory()  # after the except blocks, so the traceback no longer pins the frames


def _cancelled(store: JobStore, settings: Settings, job_id: str) -> None:
    log.info("Job %s cancelled", job_id)
    remove_job_files(job_id, settings.upload_dir, settings.output_dir)
    if store.exists(job_id):
        store.state(job_id)["frames_ready"] = False
        store.update_task(job_id, status="cancelled", progress=0, message=msg("job.cancelled"), error=None)


def _fail(store: JobStore, settings: Settings, job_id: str, message) -> None:
    log.error("Job %s failed: %s", job_id, tr(message, "en"))
    remove_job_files(job_id, settings.upload_dir, settings.output_dir)
    if store.exists(job_id):
        state = store.state(job_id)
        state["frames_ready"] = False
        store.update_task(job_id, status="failed", progress=100, message=msg("job.failed"), error=message)


def _matte(update, processed, options) -> None:
    if options.remove_bg and processed and options.model == VIDEO_ENGINE:
        update(progress=35, message=msg("job.loading_video_model"))
        prompt = video_matting.SubjectPrompt(points=options.frame_points(), box=options.frame_bbox())

        def report(fraction: float) -> None:
            stage = "job.video_tracking" if fraction <= 0.5 else "job.video_refining"
            update(progress=35 + int(30 * fraction), message=msg(stage, percent=int(fraction * 100)))

        video_matting.matte_frames(processed, prompt, report)
        if options.feather or options.grow:
            for path in processed:
                with Image.open(path) as img:
                    imaging.apply_alpha_adjust(img.convert("RGBA"), options.feather, options.grow).save(path)
        return
    if options.remove_bg and processed:
        total, done = len(processed), 0

        def tick() -> None:
            nonlocal done
            done += 1
            update(progress=35 + int(30 * done / total), message=msg("job.matting_progress", done=done, total=total))

        update(progress=35, message=msg("job.loading_model"))
        remove_background_parallel(processed, options.model, options.feather, options.grow,
                                   options.workers, options.frame_bbox(), tick)
        return
    update(progress=35, message=msg("job.skip_matting"))
    if options.selected_bbox:
        for path in processed:
            with Image.open(path) as img:
                imaging.apply_component_bbox(img.convert("RGBA"), options.frame_bbox()).save(path)


def _crop_all(processed, options) -> None:
    for path in processed:
        with Image.open(path) as img:
            cropped = imaging.crop_to_margins(img.convert("RGBA"), options.crop_margins)
        cropped.save(path)


def _finish_directly(store, settings, job_id, processed, options, file_type, update) -> None:
    """Legacy flow: skip the review step and write the output right away."""
    mode = "png" if file_type == "image" else options.output_mode
    update(progress=85, message=msg("job.exporting"))
    filename = f"{job_id}{extension_for(mode, len(processed))}"
    write_output(mode, processed, settings.output_dir / job_id / filename, fps=options.fps,
                 threshold=options.threshold, colors=options.colors, pingpong=options.pingpong,
                 optimize=options.optimize)
    shutil.rmtree(settings.upload_dir / job_id, ignore_errors=True)
    state = store.state(job_id)
    state.update(frames_ready=False, last_output=filename, updated_at=utc_timestamp())
    update(status="completed", progress=100, message=msg("job.done"),
           download_url=f"/download/{job_id}?filename={filename}", review_url=None)
