"""ffmpeg-based frame extraction and image preparation."""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Optional

from PIL import Image

from ..config import find_ffmpeg

log = logging.getLogger(__name__)


class FFmpegError(RuntimeError):
    """Raised when ffmpeg exits with an error."""


def run_ffmpeg(cmd: list[str]) -> None:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    process = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             errors="replace", creationflags=creationflags)
    if process.returncode != 0:
        tail = "\n".join(process.stdout.strip().splitlines()[-8:])
        log.error("ffmpeg failed (%s): %s", process.returncode, tail)
        raise FFmpegError(f"ffmpeg 处理失败：{tail}")


def _scale_filter(width: Optional[int]) -> list[str]:
    # -2 keeps the height even and proportional.
    return [f"scale={width}:-2:flags=lanczos"] if width else []


def extract_frames(video_path: Path, frames_dir: Path, fps: Optional[int], width: Optional[int],
                   max_frames: int) -> list[Path]:
    frames_dir.mkdir(parents=True, exist_ok=True)
    filters = ([f"fps={fps}"] if fps else []) + _scale_filter(width)
    cmd = [find_ffmpeg(), "-y", "-i", str(video_path), "-an"]
    if filters:
        cmd += ["-vf", ",".join(filters)]
    cmd += ["-frames:v", str(max_frames), "-pix_fmt", "rgba", str(frames_dir / "frame_%06d.png")]
    run_ffmpeg(cmd)
    frames = sorted(frames_dir.glob("frame_*.png"))
    if not frames:
        raise FFmpegError("没有从视频中解出任何帧，请确认文件是否损坏")
    return frames


def extract_preview_frame(video_path: Path, output_path: Path, width: Optional[int]) -> None:
    filters = _scale_filter(width)
    cmd = [find_ffmpeg(), "-y", "-i", str(video_path), "-an", "-pix_fmt", "rgba"]
    if filters:
        cmd += ["-vf", ",".join(filters)]
    cmd += ["-frames:v", "1", str(output_path)]
    run_ffmpeg(cmd)


def resize_to_width(image: Image.Image, width: Optional[int]) -> Image.Image:
    if width and width > 0 and image.width != width:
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
