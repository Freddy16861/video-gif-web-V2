"""Operations on the frames of a job in review: reprocess, mask, inpaint, smooth, finalize."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from PIL import Image

from ..config import DEFAULT_MODEL, OUTPUT_MODES
from ..util import boxes_to_metadata, clamp, utc_timestamp
from . import imaging
from .background import normalize_model, remove_background
from .outputs import extension_for, write_output


class FrameError(Exception):
    """A user-facing error with an HTTP status."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


# ---------------------------------------------------------------- lookups / paths
def find_frame(state: dict, frame_index: int) -> dict:
    for frame in state.get("frames", []):
        if frame["index"] == frame_index:
            return frame
    raise FrameError("找不到该帧", 404)


def _dir(state: dict, key: str) -> Path:
    value = state.get(key)
    if not value:
        raise FrameError(f"任务缺少目录：{key}", 500)
    return Path(value)


def processed_path(state: dict, frame: dict) -> Path:
    return _dir(state, "processed_dir") / frame["filename"]


def source_path(state: dict, frame: dict) -> Path:
    return _dir(state, "source_dir") / (frame.get("source_filename") or frame["filename"])


def thumbnail_path(state: dict, frame: dict) -> Path:
    return _dir(state, "thumb_dir") / frame["thumbnail"]


def generate_thumbnail(frame_path: Path, thumb_path: Path, max_size: int = 320) -> None:
    with Image.open(frame_path) as image:
        preview = image.convert("RGBA")
        preview.thumbnail((max_size, max_size), Image.LANCZOS)
        thumb_path.parent.mkdir(parents=True, exist_ok=True)
        preview.save(thumb_path, format="PNG")


def frame_payload(job_id: str, frame: dict) -> dict:
    return {
        "index": frame["index"],
        "filename": frame["filename"],
        "thumbnail": frame["thumbnail"],
        "deleted": frame.get("deleted", False),
        "confirmed": frame.get("confirmed", False),
        "last_updated": frame.get("last_updated"),
        "params": frame.get("params", {}),
        "manual_mask": frame.get("manual_mask"),
        "watermarks": frame.get("watermarks"),
        "job_id": job_id,
    }


def _touch(state: dict, frame: Optional[dict] = None) -> str:
    now = utc_timestamp()
    if frame is not None:
        frame["last_updated"] = now
    state["updated_at"] = now
    return now


def _coerce(value, cast, label: str, lower=None, upper=None):
    try:
        number = cast(value)
    except (TypeError, ValueError):
        raise FrameError(f"{label}无效") from None
    return clamp(number, lower, upper) if lower is not None else number


# ---------------------------------------------------------------- reprocess
def reprocess_frame(state: dict, frame: dict, payload: dict) -> None:
    """Rebuild a frame from its source image using (possibly overridden) parameters."""
    src = source_path(state, frame)
    if not src.exists():
        raise FrameError("原始帧文件丢失", 500)
    ws = state.get("watermark_settings", {})
    manual_boxes = [list(map(int, box)) for box in (ws.get("manual_boxes") or [])]
    params = dict(frame.get("params", {}))
    last = state.get("last_parameters", {})
    gif_settings = state.get("gif_settings", {})

    model = normalize_model(payload.get("model") or params.get("model") or state.get("model_name") or DEFAULT_MODEL)
    remove_bg = payload.get("remove_bg")
    remove_bg = bool(params.get("remove_bg", state.get("remove_bg", False))) if remove_bg is None else bool(remove_bg)
    feather = _coerce(payload.get("feather", params.get("feather", last.get("feather", 0.0))), float, "羽化", 0.0, 10.0)
    grow = _coerce(payload.get("grow", params.get("grow", last.get("grow", 0))), int, "扩张/收缩", -10, 10)
    threshold = _coerce(payload.get("threshold", params.get("threshold", gif_settings.get("threshold", 128))),
                        int, "透明阈值", 0, 255)
    bbox = payload.get("selected_bbox")
    if bbox is None:
        bbox = params.get("selected_bbox", state.get("selected_bbox"))
    wm_flag = payload.get("remove_watermark")
    remove_watermark = bool(ws.get("enabled", False)) if wm_flag is None else bool(wm_flag)
    radius = _coerce(payload.get("watermark_radius", ws.get("radius", 3)), int, "去水印半径", 1, 32)

    image = imaging.to_rgba(Image.open(src))
    watermarks: list[dict] = []
    if remove_watermark:
        if not imaging.HAS_CV2:
            raise FrameError("去水印需要安装 OpenCV")
        if manual_boxes:
            image = imaging.remove_watermark_boxes(image, manual_boxes, radius)
            watermarks = boxes_to_metadata(manual_boxes)
        else:
            image, watermarks = imaging.apply_watermark_removal(image, radius)
    elif manual_boxes:
        watermarks = boxes_to_metadata(manual_boxes)
    elif ws.get("enabled") and imaging.HAS_CV2:
        watermarks = imaging.detect_watermark_regions(image)

    working = remove_background(image, model) if remove_bg else image.copy()
    working = imaging.apply_alpha_adjust(working, feather, grow)
    working = imaging.apply_alpha_threshold(working, threshold)
    working = imaging.apply_component_bbox(working, bbox)
    working, watermarks = imaging.crop_to_margins(working, state.get("crop_margins", {}), watermarks)

    out_path = processed_path(state, frame)
    working.save(out_path)
    if frame.get("manual_mask"):
        with Image.open(out_path) as manual_img:
            imaging.apply_manual_strokes(manual_img.convert("RGBA"), frame["manual_mask"]).save(out_path)
    generate_thumbnail(out_path, thumbnail_path(state, frame))

    frame["watermarks"] = watermarks
    ws_state = state.setdefault("watermark_settings", {})
    ws_state["enabled"] = remove_watermark
    ws_state["radius"] = radius
    if manual_boxes:
        ws_state.setdefault("manual_boxes", manual_boxes)
    frame["params"] = {"model": model, "feather": feather, "grow": grow, "threshold": threshold,
                       "selected_bbox": bbox, "remove_bg": remove_bg, "remove_watermark": remove_watermark,
                       "watermark_radius": radius}
    frame["deleted"] = False
    if "confirmed" in payload:
        frame["confirmed"] = bool(payload["confirmed"])
    state["last_parameters"] = dict(frame["params"])
    _touch(state, frame)


def apply_mask(state: dict, frame: dict, payload: dict) -> None:
    path = processed_path(state, frame)
    if not path.exists():
        raise FrameError("帧文件丢失", 500)
    try:
        with Image.open(path) as img:
            imaging.apply_manual_strokes(img.convert("RGBA"), payload).save(path)
    except Exception as exc:  # pylint: disable=broad-except
        raise FrameError(f"应用蒙版失败：{exc}") from exc
    generate_thumbnail(path, thumbnail_path(state, frame))
    frame["manual_mask"] = payload
    frame["deleted"] = False
    rects = [r for r in (payload.get("rects") or []) if isinstance(r, (list, tuple)) and len(r) == 4]
    frame["watermarks"] = boxes_to_metadata([[int(v) for v in rect] for rect in rects])
    _touch(state, frame)


def inpaint_frames(state: dict, targets: list[dict], payload: dict, radius: int) -> int:
    if not imaging.HAS_CV2:
        raise FrameError("去水印需要安装 OpenCV")
    updated = 0
    for frame in targets:
        path = processed_path(state, frame)
        if not path.exists():
            continue
        try:
            with Image.open(path) as img:
                rgba = img.convert("RGBA")
                mask = imaging.build_mask_from_payload(payload, rgba.size)
                imaging.inpaint_with_mask(rgba, mask, radius=radius).save(path)
        except Exception as exc:  # pylint: disable=broad-except
            raise FrameError(f"第 {frame['index']} 帧去水印失败：{exc}", 500) from exc
        generate_thumbnail(path, thumbnail_path(state, frame))
        frame["deleted"] = False
        frame["watermarks"] = []
        _touch(state, frame)
        updated += 1
    if not updated:
        raise FrameError("没有帧被更新")
    return updated


def smooth_frames(state: dict, strength: float) -> int:
    """Temporal alpha smoothing across the kept frames."""
    kept = [f for f in state.get("frames", []) if not f.get("deleted")]
    paths = [processed_path(state, f) for f in kept if processed_path(state, f).exists()]
    if len(paths) < 3:
        raise FrameError("至少需要 3 帧才能做时序平滑")
    imaging.smooth_alpha_sequence(paths, strength)
    for frame in kept:
        generate_thumbnail(processed_path(state, frame), thumbnail_path(state, frame))
        _touch(state, frame)
    return len(paths)


# ---------------------------------------------------------------- finalize
def finalize(state: dict, job_id: str, payload: dict, output_dir: Path) -> dict:
    """Write the final file for the kept frames. Returns {filename, ...} for the response."""
    frames = [f for f in state.get("frames", []) if not f.get("deleted")]
    if not frames:
        raise FrameError("没有可导出的帧")
    proc_dir = _dir(state, "processed_dir")
    frame_paths = [proc_dir / f["filename"] for f in frames if (proc_dir / f["filename"]).exists()]
    if not frame_paths:
        raise FrameError("帧文件丢失", 500)

    gif = dict(state.get("gif_settings", {}))
    fps = _coerce(payload.get("fps", gif.get("fps", 12)), int, "FPS", 1, 60)
    threshold = _coerce(payload.get("threshold", gif.get("threshold", 128)), int, "透明阈值", 0, 255)
    colors = _coerce(payload.get("colors", gif.get("colors", 255)), int, "颜色数", 16, 255)
    optimize = payload.get("optimize")
    optimize = bool(gif.get("optimize", False)) if optimize is None else bool(optimize)
    reverse = payload.get("auto_reverse", payload.get("pingpong"))
    reverse = bool(state.get("pingpong_default", False)) if reverse is None else bool(reverse)

    mode = payload.get("output_mode") or state.get("output_mode") or "gif"
    if mode not in OUTPUT_MODES:
        mode = "gif"
    if state.get("file_type") == "image":
        mode = "png"

    state["gif_settings"] = {"fps": fps, "threshold": threshold, "colors": colors, "optimize": optimize}
    state["reverse_appended"] = reverse
    state["output_mode"] = mode

    ext = extension_for(mode, len(frame_paths))
    requested = Path(str(payload.get("filename") or "")).name.strip()
    stem = re.sub(r'[^\w\-. ]', "_", Path(requested).stem).strip(" .") if requested else ""
    filename = f"{stem or job_id}{ext}"
    out_path = output_dir / job_id / filename
    out_path.unlink(missing_ok=True)
    write_output(mode, frame_paths, out_path, fps=fps, threshold=threshold, colors=colors,
                 pingpong=reverse, optimize=optimize)

    state["last_output"] = filename
    state["last_finalized_at"] = utc_timestamp()
    state["updated_at"] = state["last_finalized_at"]
    return {"filename": filename, "auto_reverse": reverse, "frame_count": len(frame_paths),
            "output_mode": mode, "download_url": f"/download/{job_id}?filename={filename}"}
