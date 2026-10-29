"""ffmpeg-based frame extraction and image preparation."""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Optional

from PIL import Image

from ..config import find_ffmpeg
from ..i18n import msg

log = logging.getLogger(__name__)


class FFmpegError(RuntimeError):
    """Raised when ffmpeg exits with an error."""


_FRIENDLY_ERRORS = (
    ("Invalid data found", "err.ffmpeg_invalid"),
    ("moov atom not found", "err.ffmpeg_moov"),
    ("No such file or directory", "err.ffmpeg_missing_file"),
    ("does not contain any stream", "err.ffmpeg_no_stream"),
)


def friendly_ffmpeg_message(output: str) -> dict:
    """Turn raw ffmpeg output into a short user message (the raw log stays in app.log)."""
    for needle, key in _FRIENDLY_ERRORS:
        if needle in output:
            return msg(key)
    return msg("err.ffmpeg_generic")


def run_ffmpeg(cmd: list[str]) -> None:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    process = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             errors="replace", creationflags=creationflags)
    if process.returncode != 0:
        tail = "\n".join(process.stdout.strip().splitlines()[-8:])
        log.error("ffmpeg failed (%s): %s", process.returncode, tail)
        raise FFmpegError(friendly_ffmpeg_message(process.stdout))


def _scale_filter(width: Optional[int]) -> list[str]:
    # Only ever shrink (never upscale); -2 keeps the height even and proportional.
    return [f"scale='min({width},iw)':-2:flags=lanczos"] if width else []


def extract_frames(video_path: Path, frames_dir: Path, fps: Optional[int], width: Optional[int],
                   max_frames: int, start: float = 0.0, duration: float = 0.0) -> list[Path]:
    frames_dir.mkdir(parents=True, exist_ok=True)
    filters = ([f"fps={fps}"] if fps else []) + _scale_filter(width)
    cmd = [find_ffmpeg(), "-y"]
    if start > 0:
        cmd += ["-ss", f"{start:g}"]
    cmd += ["-i", str(video_path), "-an"]
    if duration > 0:
        cmd += ["-t", f"{duration:g}"]
    if filters:
        cmd += ["-vf", ",".join(filters)]
    cmd += ["-frames:v", str(max_frames), "-pix_fmt", "rgba", str(frames_dir / "frame_%06d.png")]
    run_ffmpeg(cmd)
    frames = sorted(frames_dir.glob("frame_*.png"))
    if not frames:
        raise FFmpegError(msg("err.ffmpeg_no_frames"))
    return frames


def extract_preview_frame(video_path: Path, output_path: Path, width: Optional[int], start: float = 0.0) -> None:
    filters = _scale_filter(width)
    cmd = [find_ffmpeg(), "-y"]
    if start > 0:
        cmd += ["-ss", f"{start:g}"]
    cmd += ["-i", str(video_path), "-an", "-pix_fmt", "rgba"]
    if filters:
        cmd += ["-vf", ",".join(filters)]
    cmd += ["-frames:v", "1", str(output_path)]
    run_ffmpeg(cmd)


def resize_to_width(image: Image.Image, width: Optional[int]) -> Image.Image:
    if width and 0 < width < image.width:
        height = max(1, int(image.height * width / image.width))
        return image.resize((width, height), Image.LANCZOS)
    return image


def prepare_image_frames(image_path: Path, frames_dir: Path, width: Optional[int]) -> list[Path]:
    frames_dir.mkdir(parents=True, exist_ok=True)
    with Image.open(image_path) as img:
        frame = resize_to_width(img.convert("RGBA"), width)
        frame_path = frames_dir / "frame_000001.png"
        frame.save(frame_path)
    return [frame_path]
