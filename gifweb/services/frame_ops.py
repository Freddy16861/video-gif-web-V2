"""Frames of a job in review: listing them for the preview player and writing the final file."""
from __future__ import annotations

import re
from pathlib import Path

from ..config import OUTPUT_MODES
from ..i18n import msg
from ..util import clamp, utc_timestamp
from .outputs import extension_for, write_output


class FrameError(Exception):
    """A user-facing error with an HTTP status."""

    def __init__(self, message, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def _dir(state: dict, key: str) -> Path:
    value = state.get(key)
    if not value:
        raise FrameError(msg("err.job_dir_missing", key=key), 500)
    return Path(value)


def _coerce(value, cast, label, lower=None, upper=None):
    try:
        number = cast(value)
    except (TypeError, ValueError):
        raise FrameError(msg("err.invalid_value", label=label)) from None
    return clamp(number, lower, upper) if lower is not None else number


def finalize(state: dict, job_id: str, payload: dict, output_dir: Path) -> dict:
    """Write the final file for the kept frames. Returns {filename, ...} for the response."""
    frames = [f for f in state.get("frames", []) if not f.get("deleted")]
    if not frames:
        raise FrameError(msg("err.no_frames"))
    proc_dir = _dir(state, "processed_dir")
    frame_paths = [proc_dir / f["filename"] for f in frames if (proc_dir / f["filename"]).exists()]
    if not frame_paths:
        raise FrameError(msg("err.frame_files_missing"), 500)

    gif = dict(state.get("gif_settings", {}))
    fps = _coerce(payload.get("fps", gif.get("fps", 12)), int, "FPS", 1, 60)
    threshold = _coerce(payload.get("threshold", gif.get("threshold", 128)), int, msg("label.threshold"), 0, 255)
    colors = _coerce(payload.get("colors", gif.get("colors", 255)), int, msg("label.colors"), 16, 255)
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
