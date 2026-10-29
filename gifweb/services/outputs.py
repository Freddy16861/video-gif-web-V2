"""Final output writers: GIF, animated WebP, APNG, PNG sequence (zip)."""
from __future__ import annotations

import shutil
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image

from ..config import OUTPUT_MODES
from ..i18n import msg
from ..util import clamp
from .imaging import to_rgba


class OutputError(RuntimeError):
    pass


def pingpong_sequence(items: list) -> list:
    """Forward then backward, without repeating the first/last frame."""
    if len(items) <= 1:
        return list(items)
    return list(items) + items[-2:0:-1]


def _load_rgba(frame_paths: list[Path]) -> list[Image.Image]:
    if not frame_paths:
        raise OutputError(msg("err.no_frames"))
    frames = []
    for path in frame_paths:
        with Image.open(path) as img:
            frames.append(to_rgba(img).copy())
    return frames


def _frame_duration_ms(fps: int) -> int:
    return max(int(round(1000 / max(1, fps))), 1)


def rgba_to_gif_frame(frame: Image.Image, threshold: int, colors: int) -> Image.Image:
    """Quantise to a palette with palette index 255 reserved for transparency."""
    threshold = clamp(threshold, 0, 255)
    colors = clamp(colors, 16, 255)
    frame = to_rgba(frame)
    alpha = frame.getchannel("A")
    base = frame.convert("RGB").quantize(colors=colors, method=Image.MEDIANCUT)
    palette = base.getpalette() or []
    palette.extend([0] * (768 - len(palette)))
    palette[255 * 3:255 * 3 + 3] = [0, 0, 0]
    base.putpalette(palette)
    base.paste(255, alpha.point(lambda a: 255 if a <= threshold else 0))
    return base


def write_gif(frame_paths: list[Path], output_path: Path, fps: int, threshold: int, colors: int,
              pingpong: bool = False, optimize: bool = False) -> None:
    frames = [rgba_to_gif_frame(f, threshold, colors) for f in _load_rgba(frame_paths)]
    if pingpong:
        frames = pingpong_sequence(frames)
    first, *rest = frames
    first.save(output_path, save_all=True, append_images=rest, loop=0,
               duration=_frame_duration_ms(fps), transparency=255, disposal=2, optimize=optimize)


def write_webp(frame_paths: list[Path], output_path: Path, fps: int, pingpong: bool = False,
               lossless: bool = False, quality: int = 90) -> None:
    # Lossy q90 looks the same as lossless on real footage at about a quarter of the size;
    # the alpha channel stays lossless either way (Pillow's alpha_quality defaults to 100).
    frames = _load_rgba(frame_paths)
    if pingpong:
        frames = pingpong_sequence(frames)
    first, *rest = frames
    first.save(output_path, format="WEBP", save_all=True, append_images=rest, loop=0,
               duration=_frame_duration_ms(fps), lossless=lossless, quality=quality, method=4)


def write_apng(frame_paths: list[Path], output_path: Path, fps: int, pingpong: bool = False) -> None:
    frames = _load_rgba(frame_paths)
    if pingpong:
        frames = pingpong_sequence(frames)
    first, *rest = frames
    # disposal 1 = clear to transparent after each frame, blend 0 = replace (keeps alpha exact)
    first.save(output_path, format="PNG", save_all=True, append_images=rest, loop=0,
               duration=_frame_duration_ms(fps), disposal=1, blend=0)


def write_zip(frame_paths: list[Path], zip_path: Path) -> None:
    with ZipFile(zip_path, "w", compression=ZIP_DEFLATED) as zf:
        for idx, frame_path in enumerate(frame_paths, start=1):
            zf.write(frame_path, arcname=f"frame_{idx:06d}.png")


def extension_for(output_mode: str, frame_count: int) -> str:
    if output_mode == "png" and frame_count == 1:
        return ".png"
    return OUTPUT_MODES.get(output_mode, OUTPUT_MODES["gif"])[1]


def write_output(output_mode: str, frame_paths: list[Path], output_path: Path, *, fps: int = 12,
                 threshold: int = 128, colors: int = 255, pingpong: bool = False,
                 optimize: bool = False) -> Path:
    """Write `frame_paths` as `output_mode` to `output_path`."""
    frame_paths = list(frame_paths)
    if not frame_paths:
        raise OutputError(msg("err.no_frames"))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_mode == "gif":
        write_gif(frame_paths, output_path, fps, threshold, colors, pingpong, optimize)
    elif output_mode == "webp":
        write_webp(frame_paths, output_path, fps, pingpong)
    elif output_mode == "apng":
        write_apng(frame_paths, output_path, fps, pingpong)
    elif len(frame_paths) == 1:
        shutil.copy(frame_paths[0], output_path)
    else:
        write_zip(frame_paths, output_path)
    return output_path
