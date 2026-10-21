# -*- coding: utf-8 -*-
from __future__ import annotations

import base64
import io
import json
import os
import shutil
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from threading import Lock, Thread, local
from typing import Optional
from zipfile import ZIP_DEFLATED, ZipFile
from datetime import datetime

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from flask import (
    Flask,
    abort,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from rembg import new_session, remove
from scipy import ndimage
try:
    import cv2  # type: ignore
    HAS_CV2 = True
except Exception:  # pragma: no cover
    cv2 = None
    HAS_CV2 = False

FFMPEG_BIN = r"C:\E\software\ffmpeg-2025-09-25-git-9970dc32bf-full_build\bin\ffmpeg.exe"
BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "uploads"
OUTPUT_DIR = BASE_DIR / "outputs"

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".flv", ".wmv", ".webm", ".m4v", ".gif"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".tiff", ".bmp"}

UPLOAD_DIR.mkdir(exist_ok=True)
OUTPUT_DIR.mkdir(exist_ok=True)

app = Flask(__name__)
app.secret_key = "replace-with-random-secret"

TASKS: dict[str, dict] = {}
TASK_LOCK = Lock()
SESSION_CACHE: dict[str, object] = {}
THREAD_LOCAL = local()
JOB_STATE: dict[str, dict] = {}


class FFmpegError(RuntimeError):
    """Raised when ffmpeg exits with an error."""


def run_ffmpeg(cmd: list[str]) -> None:
    process = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if process.returncode != 0:
        raise FFmpegError(process.stdout)


def clamp(value: int, lower: int, upper: int) -> int:
    return max(lower, min(upper, value))


def str_to_bool(value: Optional[str]) -> bool:
    if value is None:
        return False
    return str(value).lower() in {"1", "true", "on", "yes"}


def parse_non_negative_int(value: Optional[str]) -> int:
    if value is None:
        return 0
    text = value.strip()
    if not text:
        return 0
    try:
        number = int(text)
    except ValueError as exc:
        raise ValueError(f"Invalid integer: {value}") from exc
    return number if number >= 0 else 0


def detect_file_type(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    if ext in VIDEO_EXTS:
        return "video"
    if ext in IMAGE_EXTS:
        return "image"
    return "unknown"


def get_session(model_name: str):
    model_name = model_name or "u2net"
    with TASK_LOCK:
        if model_name not in SESSION_CACHE:
            SESSION_CACHE[model_name] = new_session(model_name)
        return SESSION_CACHE[model_name]


def get_thread_session(model_name: str):
    session_name = getattr(THREAD_LOCAL, "session_name", None)
    session = getattr(THREAD_LOCAL, "session", None)
    if session is None or session_name != model_name:
        session = new_session(model_name)
        THREAD_LOCAL.session = session
        THREAD_LOCAL.session_name = model_name
    return session


def ensure_job_dirs(job_id: str) -> dict[str, Path]:
    job_root = UPLOAD_DIR / job_id
    source_dir = job_root / "source"
    processed_dir = job_root / "frames"
    thumb_dir = job_root / "thumbs"
    trash_dir = job_root / "trash"
    for directory in (job_root, source_dir, processed_dir, thumb_dir, trash_dir):
        directory.mkdir(parents=True, exist_ok=True)
    return {
        "job_dir": job_root,
        "source_dir": source_dir,
        "processed_dir": processed_dir,
        "thumb_dir": thumb_dir,
        "trash_dir": trash_dir,
    }


def generate_thumbnail(frame_path: Path, thumb_path: Path, max_size: int = 320) -> None:
    with Image.open(frame_path) as image:
        image = image.convert("RGBA")
        preview = image.copy()
        preview.thumbnail((max_size, max_size), Image.LANCZOS)
        thumb = Image.new("RGBA", preview.size, (0, 0, 0, 0))
        thumb.paste(preview, (0, 0), preview)
        thumb_path.parent.mkdir(parents=True, exist_ok=True)
        thumb.save(thumb_path, format="PNG")


def utc_timestamp() -> str:
    return datetime.utcnow().isoformat() + 'Z'


def get_job_state(job_id: str) -> dict:
    state = JOB_STATE.get(job_id)
    if not state:
        raise KeyError(job_id)
    return state


def find_frame(job_state: dict, frame_index: int) -> dict:
    for frame in job_state.get('frames', []):
        if frame['index'] == frame_index:
            return frame
    raise KeyError(frame_index)


def sanitized_frame_payload(job_id: str, frame: dict) -> dict:
    return {
        'index': frame['index'],
        'filename': frame['filename'],
        'thumbnail': frame['thumbnail'],
        'deleted': frame.get('deleted', False),
        'confirmed': frame.get('confirmed', False),
        'last_updated': frame.get('last_updated'),
        'params': frame.get('params', {}),
        'manual_mask': frame.get('manual_mask'),
        'watermarks': frame.get('watermarks'),
        'job_id': job_id,
    }


def sanitized_job_frames(job_id: str, job_state: dict) -> list[dict]:
    return [sanitized_frame_payload(job_id, frame) for frame in job_state.get('frames', [])]


def cleanup_job_workspace(job_id: str, preserve_state: bool = True) -> None:
    job_state = JOB_STATE.get(job_id)
    if not job_state:
        return
    job_dir_value = job_state.get('job_dir')
    if job_dir_value:
        shutil.rmtree(Path(job_dir_value), ignore_errors=True)
    if not preserve_state:
        JOB_STATE.pop(job_id, None)


def job_path(job_state: dict, key: str) -> Path:
    value = job_state.get(key)
    if not value:
        raise KeyError(f"Missing path '{key}' in job state")
    return Path(value)


def frame_processed_path(job_state: dict, frame: dict) -> Path:
    return job_path(job_state, 'processed_dir') / frame['filename']


def frame_source_path(job_state: dict, frame: dict) -> Path:
    source_name = frame.get('source_filename') or frame['filename']
    return job_path(job_state, 'source_dir') / source_name


def frame_thumbnail_path(job_state: dict, frame: dict) -> Path:
    return job_path(job_state, 'thumb_dir') / frame['thumbnail']


def send_frame_file(job_state: dict, base_key: str, filename: str):
    base_dir = job_path(job_state, base_key)
    target_name = Path(filename).name
    target_path = base_dir / target_name
    if not target_path.exists():
        abort(404)
    return send_from_directory(base_dir, target_name)



def extract_frames(video_path: Path, frames_dir: Path, fps: Optional[int], width: Optional[int]) -> list[Path]:
    frames_dir.mkdir(exist_ok=True)
    filters = []
    if fps:
        filters.append(f"fps={fps}")
    if width:
        filters.append(f"scale={width}:-1:flags=lanczos")
    vf = ",".join(filters) if filters else "null"
    cmd = [
        FFMPEG_BIN,
        "-y",
        "-i",
        str(video_path),
        "-vf",
        vf,
        "-pix_fmt",
        "rgba",
        str(frames_dir / "frame_%06d.png"),
    ]
    run_ffmpeg(cmd)
    return sorted(frames_dir.glob("frame_*.png"))


def prepare_image_frames(image_path: Path, frames_dir: Path, width: Optional[int]) -> list[Path]:
    frames_dir.mkdir(exist_ok=True)
    with Image.open(image_path) as img:
        img = img.convert("RGBA")
        if width and width > 0 and img.width != width:
            scale = width / img.width
            height = max(1, int(img.height * scale))
            img = img.resize((width, height), Image.LANCZOS)
        frame_path = frames_dir / "frame_000001.png"
        img.save(frame_path)
    return [frame_path]


def extract_preview_frame(video_path: Path, output_path: Path, width: Optional[int]) -> None:
    filters = []
    if width:
        filters.append(f"scale={width}:-1:flags=lanczos")
    filters.append("select=eq(n\\,0)")
    vf = ",".join(filters)
    cmd = [FFMPEG_BIN, "-y", "-i", str(video_path), "-pix_fmt", "rgba"]
    if vf:
        cmd.extend(["-vf", vf])
    cmd.extend(["-vframes", "1", str(output_path)])
    run_ffmpeg(cmd)


def apply_alpha_adjust(image: Image.Image, feather: float, grow: int) -> Image.Image:
    if image.mode != "RGBA":
        image = image.convert("RGBA")
    alpha = image.getchannel("A")
    if grow != 0:
        size = max(1, abs(grow) * 2 + 1)
        filt = ImageFilter.MaxFilter if grow > 0 else ImageFilter.MinFilter
        alpha = alpha.filter(filt(size))
    if feather > 0:
        alpha = alpha.filter(ImageFilter.GaussianBlur(radius=feather))
    image.putalpha(alpha)
    return image


def apply_alpha_threshold(image: Image.Image, threshold: int) -> Image.Image:
    threshold = clamp(threshold, 0, 255)
    if threshold <= 0 or threshold >= 255:
        return image
    if image.mode != "RGBA":
        image = image.convert("RGBA")
    alpha = image.getchannel("A")
    alpha = alpha.point(lambda value: 0 if value < threshold else value)
    image.putalpha(alpha)
    return image


def apply_component_bbox(image: Image.Image, bbox: Optional[list[int]]) -> Image.Image:
    if not bbox:
        return image
    if image.mode != "RGBA":
        image = image.convert("RGBA")
    x1, y1, x2, y2 = bbox
    x1 = clamp(x1, 0, image.width)
    x2 = clamp(x2, 0, image.width)
    y1 = clamp(y1, 0, image.height)
    y2 = clamp(y2, 0, image.height)
    if x1 >= x2 or y1 >= y2:
        return image
    arr = np.array(image)
    alpha = arr[:, :, 3]
    mask = np.zeros_like(alpha, dtype=np.uint8)
    mask[y1:y2, x1:x2] = 1
    alpha[mask == 0] = 0
    arr[:, :, 3] = alpha
    return Image.fromarray(arr, "RGBA")


def apply_manual_strokes(image: Image.Image, payload: dict | None) -> Image.Image:
    if not payload:
        return image
    strokes = payload.get('strokes') or []
    width = payload.get('width')
    height = payload.get('height')
    if not strokes or not width or not height:
        return image

    if image.mode != "RGBA":
        image = image.convert("RGBA")
    try:
        width = float(width)
        height = float(height)
    except (TypeError, ValueError):
        return image
    if width <= 0 or height <= 0:
        return image

    scale_x = image.width / width
    scale_y = image.height / height
    mask = Image.new("L", image.size, 0)
    draw = ImageDraw.Draw(mask)

    for stroke in strokes:
        points = stroke.get('points') or []
        if not points:
            continue
        radius_raw = stroke.get('radius', 8)
        try:
            radius = max(1, int(radius_raw))
        except (TypeError, ValueError):
            radius = 8
        scaled = []
        for point in points:
            if not isinstance(point, (list, tuple)) or len(point) != 2:
                continue
            try:
                px = float(point[0]) * scale_x
                py = float(point[1]) * scale_y
            except (TypeError, ValueError):
                continue
            scaled.append((px, py))
        if not scaled:
            continue
        if len(scaled) == 1:
            x, y = scaled[0]
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=255)
        else:
            draw.line(scaled, fill=255, width=radius * 2, joint="round")
            for x, y in scaled:
                draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=255)

    alpha = image.getchannel("A")
    alpha_np = np.array(alpha)
    mask_np = np.array(mask)
    alpha_np[mask_np > 0] = 0
    new_alpha = Image.fromarray(alpha_np, mode="L")
    image.putalpha(new_alpha)
    return image


def build_mask_from_payload(payload: dict | None, size: tuple[int, int]) -> Image.Image:
    """Build a binary mask (mode 'L') from payload with strokes or rects.

    Payload format supports either:
      - strokes: [{ points: [[x,y],...], radius: int }]
      - rects: [[x1,y1,x2,y2], ...]
    Coordinates are in the preview/original image space and will be scaled to `size`.
    """
    mask = Image.new("L", size, 0)
    if not payload:
        return mask
    width = payload.get("width")
    height = payload.get("height")
    draw = ImageDraw.Draw(mask)

    # Rectangles first
    rects = payload.get("rects") or []
    try:
        for rect in rects:
            if not (isinstance(rect, (list, tuple)) and len(rect) == 4):
                continue
            x1, y1, x2, y2 = [float(v) for v in rect]
            if width and height:
                sx = size[0] / float(width)
                sy = size[1] / float(height)
                x1, y1, x2, y2 = x1 * sx, y1 * sy, x2 * sx, y2 * sy
            draw.rectangle((x1, y1, x2, y2), fill=255)
    except Exception:
        pass

    # Strokes (optional)
    strokes = payload.get("strokes") or []
    if strokes:
        try:
            sx = size[0] / float(width) if width else 1.0
            sy = size[1] / float(height) if height else 1.0
        except Exception:
            sx = sy = 1.0
        for stroke in strokes:
            points = stroke.get("points") or []
            if not points:
                continue
            try:
                radius = max(1, int(stroke.get("radius", 8)))
            except Exception:
                radius = 8
            scaled = []
            for point in points:
                if not isinstance(point, (list, tuple)) or len(point) != 2:
                    continue
                try:
                    px = float(point[0]) * sx
                    py = float(point[1]) * sy
                except Exception:
                    continue
                scaled.append((px, py))
            if not scaled:
                continue
            if len(scaled) == 1:
                x, y = scaled[0]
                draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=255)
            else:
                draw.line(scaled, fill=255, width=radius * 2, joint="round")
                for x, y in scaled:
                    draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=255)
    return mask


def inpaint_with_mask(image: Image.Image, mask: Image.Image, radius: int = 3) -> Image.Image:
    """Inpaint watermark regions defined by `mask` using OpenCV if available.

    - Works on RGB content; preserves original alpha channel when present.
    - If OpenCV is not available, raises a RuntimeError.
    """
    if not HAS_CV2:
        raise RuntimeError("OpenCV (opencv-python-headless) is required for watermark removal")
    if image.mode not in ("RGB", "RGBA"):
        image = image.convert("RGBA")
    has_alpha = image.mode == "RGBA"
    if has_alpha:
        rgb = image.convert("RGB")
        alpha = image.getchannel("A")
    else:
        rgb = image
        alpha = None
    mask_l = mask.convert("L").point(lambda v: 255 if v else 0)
    rgb_np = np.array(rgb)
    mask_np = np.array(mask_l)
    # OpenCV expects BGR and uint8
    bgr = cv2.cvtColor(rgb_np, cv2.COLOR_RGB2BGR)
    inpainted = cv2.inpaint(bgr, mask_np, float(max(1, int(radius))), cv2.INPAINT_TELEA)
    out_rgb = cv2.cvtColor(inpainted, cv2.COLOR_BGR2RGB)
    result = Image.fromarray(out_rgb, mode="RGB")
    if has_alpha and alpha is not None:
        result = result.convert("RGBA")
        result.putalpha(alpha)
    return result


def detect_watermark_regions(
    image: Image.Image,
    *,
    min_area_ratio: float = 0.0002,
    max_area_ratio: float = 0.2,
    max_regions: int = 12,
) -> list[dict[str, object]]:
    """Detect candidate watermark bounding boxes using simple morphology heuristics."""
    if not HAS_CV2:
        return []
    if image.mode != "RGBA":
        working = image.convert("RGBA")
    else:
        working = image
    rgb = working.convert("RGB")
    rgb_np = np.array(rgb)
    gray = cv2.cvtColor(rgb_np, cv2.COLOR_RGB2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    grad = cv2.morphologyEx(blurred, cv2.MORPH_GRADIENT, cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)))
    _, thresh = cv2.threshold(grad, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 3))
    dilated = cv2.dilate(thresh, kernel, iterations=1)
    contours, _ = cv2.findContours(dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    height, width = gray.shape
    total_area = float(width * height)
    results: list[dict[str, object]] = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        area = float(w * h)
        if area <= 0:
            continue
        ratio = area / total_area if total_area else 0.0
        if ratio < min_area_ratio or ratio > max_area_ratio:
            continue
        aspect = w / float(h or 1)
        if aspect > 20.0 or aspect < 0.2:
            continue
        margin = max(2, int(max(w, h) * 0.05))
        x1 = clamp(x - margin, 0, width)
        y1 = clamp(y - margin, 0, height)
        x2 = clamp(x + w + margin, 0, width)
        y2 = clamp(y + h + margin, 0, height)
        coverage = ratio
        results.append({
            "bbox": [int(x1), int(y1), int(x2), int(y2)],
            "area": int(area),
            "score": float(coverage),
        })
    results.sort(key=lambda item: item.get("area", 0), reverse=True)
    return results[:max_regions]


def apply_watermark_removal(image: Image.Image, radius: int) -> tuple[Image.Image, list[dict[str, object]]]:
    """Detect and remove watermark regions, returning cleaned image and detections."""
    boxes = detect_watermark_regions(image)
    if not boxes:
        return image, []
    payload = {
        "rects": [box["bbox"] for box in boxes],
        "width": image.width,
        "height": image.height,
    }
    mask = build_mask_from_payload(payload, (image.width, image.height))
    cleaned = inpaint_with_mask(image, mask, radius=radius)
    return cleaned, boxes


def image_to_png_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def build_crop_box(
    img_width: int,
    img_height: int,
    crop_left: int,
    crop_top: int,
    crop_right: int,
    crop_bottom: int,
) -> tuple[int, int, int, int]:
    if img_width <= 0 or img_height <= 0:
        return (0, 0, img_width, img_height)

    left = clamp(crop_left, 0, img_width - 1)
    top = clamp(crop_top, 0, img_height - 1)
    right_margin = clamp(crop_right, 0, img_width - 1)
    bottom_margin = clamp(crop_bottom, 0, img_height - 1)

    max_right_margin = max(0, img_width - left - 1)
    if right_margin > max_right_margin:
        right_margin = max_right_margin

    max_bottom_margin = max(0, img_height - top - 1)
    if bottom_margin > max_bottom_margin:
        bottom_margin = max_bottom_margin

    right = max(left + 1, img_width - right_margin)
    bottom = max(top + 1, img_height - bottom_margin)
    return left, top, right, bottom


def crop_frames_with_margins(
    frame_paths: list[Path],
    crop_left: int,
    crop_top: int,
    crop_right: int,
    crop_bottom: int,
) -> Optional[tuple[int, int, int, int]]:
    if not frame_paths or (crop_left, crop_top, crop_right, crop_bottom) == (0, 0, 0, 0):
        return None

    applied_box: Optional[tuple[int, int, int, int]] = None
    for frame_path in frame_paths:
        with Image.open(frame_path) as img:
            box = build_crop_box(img.width, img.height, crop_left, crop_top, crop_right, crop_bottom)
            if applied_box is None:
                applied_box = box
            if box == (0, 0, img.width, img.height):
                continue
            cropped = img.crop(box)
            cropped.save(frame_path)
    return applied_box


def remove_background_parallel(
    frame_paths: list[Path],
    model_name: str,
    feather: float,
    grow: int,
    workers: int,
    selected_bbox: Optional[list[int]],
    progress_callback=None,
) -> None:
    frame_paths = list(frame_paths)
    if not frame_paths:
        return

    workers = clamp(workers, 1, os.cpu_count() or 1)

    def process(path: Path) -> None:
        session = get_thread_session(model_name)
        data = path.read_bytes()
        result = remove(data, session=session)
        image = Image.open(io.BytesIO(result)).convert("RGBA")
        image = apply_alpha_adjust(image, feather, grow)
        image = apply_component_bbox(image, selected_bbox)
        image.save(path)
        if progress_callback:
            progress_callback()

    if workers <= 1:
        for path in frame_paths:
            process(path)
    else:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(process, path) for path in frame_paths]
            for future in as_completed(futures):
                future.result()


def detect_components(image: Image.Image, threshold: int, min_area: int = 800) -> list[dict[str, object]]:
    if image.mode != "RGBA":
        image = image.convert("RGBA")
    alpha = np.array(image.getchannel("A"))
    mask = alpha > threshold
    labeled, _ = ndimage.label(mask)
    slices = ndimage.find_objects(labeled)
    components: list[dict[str, object]] = []
    if slices is None:
        return components
    height, width = mask.shape
    for idx, slc in enumerate(slices, start=1):
        if slc is None:
            continue
        y_slice, x_slice = slc
        y1, y2 = y_slice.start, y_slice.stop
        x1, x2 = x_slice.start, x_slice.stop
        region = mask[y1:y2, x1:x2]
        area = int(region.sum())
        if area < min_area:
            continue
        components.append(
            {
                "id": idx,
                "bbox": [int(x1), int(y1), int(x2), int(y2)],
                "bbox_norm": [x1 / width, y1 / height, x2 / width, y2 / height],
                "area": area,
            }
        )
    return components


def _rgba_to_gif_frame(frame: Image.Image, threshold: int, colors: int) -> Image.Image:
    threshold = clamp(threshold, 0, 255)
    colors = clamp(colors, 16, 255)
    if frame.mode != "RGBA":
        frame = frame.convert("RGBA")
    alpha = frame.getchannel("A")
    base = frame.convert("RGB").quantize(colors=colors, method=Image.MEDIANCUT)
    palette = base.getpalette()
    if len(palette) < 768:
        palette.extend([0] * (768 - len(palette)))
    transparent_index = 255
    palette[transparent_index * 3 : transparent_index * 3 + 3] = [0, 0, 0]
    base.putpalette(palette)
    mask = alpha.point(lambda a: 255 if a <= threshold else 0)
    base.paste(transparent_index, mask)
    return base


def generate_gif(
    frame_paths: list[Path],
    output_path: Path,
    fps: int,
    threshold: int,
    colors: int,
    pingpong: bool = False,
    optimize: bool = False,
) -> None:
    frame_paths = list(frame_paths)
    if not frame_paths:
        raise FFmpegError("No frames were generated")
    frames: list[Image.Image] = []
    for frame_path in frame_paths:
        with Image.open(frame_path) as img:
            frames.append(_rgba_to_gif_frame(img.convert("RGBA"), threshold, colors))
    if pingpong and len(frames) > 1:
        tail = frames[-2:0:-1]
        frames = frames + tail
    duration = max(int(1000 / fps), 1)
    first, *rest = frames
    first.save(
        output_path,
        save_all=True,
        append_images=rest,
        loop=0,
        duration=duration,
        transparency=255,
        disposal=2,
        optimize=optimize,
    )


def create_zip(frame_paths: list[Path], zip_path: Path) -> None:
    with ZipFile(zip_path, "w", compression=ZIP_DEFLATED) as zf:
        for idx, frame_path in enumerate(frame_paths, start=1):
            arcname = f"frame_{idx:06d}.png"
            zf.write(frame_path, arcname=arcname)


def parse_bbox(bbox_raw: Optional[str]) -> Optional[list[int]]:
    if not bbox_raw:
        return None
    try:
        bbox = json.loads(bbox_raw)
        if isinstance(bbox, list) and len(bbox) == 4:
            return [int(v) for v in bbox]
    except json.JSONDecodeError:
        pass
    return None



def parse_watermark_boxes(raw: Optional[str]) -> list[list[int]]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return []
    boxes: list[list[int]] = []
    if isinstance(data, list):
        for item in data:
            if isinstance(item, (list, tuple)) and len(item) == 4:
                try:
                    boxes.append([int(value) for value in item])
                except (TypeError, ValueError):
                    continue
    return boxes


def boxes_to_metadata(boxes: list[list[int]]) -> list[dict[str, object]]:
    result: list[dict[str, object]] = []
    for box in boxes:
        if len(box) != 4:
            continue
        x1, y1, x2, y2 = box
        width = max(0, int(x2) - int(x1))
        height = max(0, int(y2) - int(y1))
        if width <= 0 or height <= 0:
            continue
        result.append(
            {
                "bbox": [int(x1), int(y1), int(x2), int(y2)],
                "area": width * height,
                "score": 1.0,
            }
        )
    return result


def apply_manual_watermark_removal(
    image: Image.Image,
    boxes: list[list[int]],
    radius: int,
) -> tuple[Image.Image, list[dict[str, object]]]:
    if not boxes:
        return image, []
    payload = {
        "rects": boxes,
        "width": image.width,
        "height": image.height,
    }
    mask = build_mask_from_payload(payload, image.size)
    cleaned = inpaint_with_mask(image, mask, radius=radius)
    return cleaned, boxes_to_metadata(boxes)


def update_task(job_id: str, **kwargs) -> None:
    with TASK_LOCK:
        TASKS[job_id].update(kwargs)


def process_job(
    job_id: str,
    upload_path: Path,
    job_root: Path,
    output_path: Path,
    fps: int,
    width: Optional[int],
    remove_bg_flag: bool,
    remove_watermark_flag: bool,
    watermark_radius: int,
    manual_watermark_boxes: list[list[int]],
    threshold: int,
    model_name: str,
    feather: float,
    grow: int,
    colors: int,
    workers: int,
    output_mode: str,
    selected_bbox: Optional[list[int]],
    file_type: str,
    pingpong: bool = False,
    optimize: bool = False,
    crop_left: int = 0,
    crop_top: int = 0,
    crop_right: int = 0,
    crop_bottom: int = 0,
    legacy_flow: bool = False,
) -> None:
    try:
        update_task(job_id, status="running", progress=10, message="Preparing source frames")
        job_root.mkdir(parents=True, exist_ok=True)
        job_dirs = ensure_job_dirs(job_id)
        job_state = JOB_STATE.setdefault(job_id, {"job_id": job_id, "_lock": Lock()})
        job_state.setdefault("created_at", utc_timestamp())
        job_state.setdefault("frames", [])
        job_state.setdefault("reverse_appended", False)
        job_state.setdefault("frames_ready", False)
        job_state.setdefault("review_url", None)
        job_state["job_dir"] = str(job_dirs["job_dir"])
        job_state["source_dir"] = str(job_dirs["source_dir"])
        job_state["processed_dir"] = str(job_dirs["processed_dir"])
        job_state["thumb_dir"] = str(job_dirs["thumb_dir"])
        job_state["trash_dir"] = str(job_dirs["trash_dir"])
        job_state["output_mode"] = output_mode
        job_state["file_type"] = file_type
        job_state["remove_bg"] = remove_bg_flag
        manual_boxes = [list(map(int, box)) for box in manual_watermark_boxes] if manual_watermark_boxes else []
        watermark_enabled = bool((remove_watermark_flag or manual_boxes) and HAS_CV2)
        job_state["watermark_settings"] = {
            "enabled": watermark_enabled,
            "radius": watermark_radius,
            "manual_boxes": manual_boxes,
        }
        job_state["selected_bbox"] = selected_bbox
        job_state["crop_margins"] = {
            "left": crop_left,
            "top": crop_top,
            "right": crop_right,
            "bottom": crop_bottom,
        }
        job_state["gif_settings"] = {
            "fps": fps,
            "threshold": threshold,
            "colors": colors,
            "optimize": optimize,
        }
        job_state["default_workers"] = workers
        job_state["pingpong_default"] = pingpong
        job_state["legacy_flow"] = legacy_flow
        job_state["model_name"] = model_name
        job_state["width"] = width
        job_state["last_parameters"] = {
            "model": model_name,
            "feather": feather,
            "grow": grow,
            "selected_bbox": selected_bbox,
            "remove_bg": remove_bg_flag,
            "remove_watermark": watermark_enabled,
            "watermark_radius": watermark_radius,
            "threshold": threshold,
        }
        job_state["updated_at"] = utc_timestamp()

        if file_type == "image":
            source_paths = prepare_image_frames(upload_path, job_dirs["source_dir"], width)
        else:
            source_paths = extract_frames(upload_path, job_dirs["source_dir"], fps=fps, width=width)
        source_paths = sorted(source_paths)

        processed_paths: list[Path] = []
        for src in source_paths:
            dest = job_dirs["processed_dir"] / src.name
            shutil.copy(src, dest)
            processed_paths.append(dest)

        frame_watermarks: dict[str, list[dict[str, object]]] = {}

        if manual_boxes and processed_paths:
            manual_metadata = boxes_to_metadata(manual_boxes)
            total = len(processed_paths)
            for idx, processed_path in enumerate(processed_paths, start=1):
                with Image.open(processed_path) as img:
                    cleaned, _ = apply_manual_watermark_removal(img.convert("RGBA"), manual_boxes, watermark_radius)
                    cleaned.save(processed_path)
                frame_watermarks[processed_path.name] = [dict(item) for item in manual_metadata]
                progress_value = 25 + int(8 * idx / total)
                update_task(job_id, progress=progress_value, message=f"Watermark removal {idx}/{total}")
        elif watermark_enabled and processed_paths:
            total = len(processed_paths)
            update_task(job_id, progress=25, message="Detecting watermark regions")
            for idx, processed_path in enumerate(processed_paths, start=1):
                with Image.open(processed_path) as img:
                    cleaned, boxes = apply_watermark_removal(img.convert("RGBA"), radius=watermark_radius)
                    if boxes:
                        cleaned.save(processed_path)
                    frame_watermarks[processed_path.name] = boxes
                progress_value = 25 + int(8 * idx / total)
                update_task(job_id, progress=progress_value, message=f"Watermark removal {idx}/{total}")
        else:
            if remove_watermark_flag and not HAS_CV2:
                update_task(job_id, progress=30, message="Skipping watermark removal (OpenCV unavailable)")
            for processed_path in processed_paths:
                frame_watermarks[processed_path.name] = []

        if remove_bg_flag and processed_paths:
            total = len(processed_paths)
            completed = 0

            def progress_callback() -> None:
                nonlocal completed
                completed += 1
                progress_value = 35 + int(35 * completed / total)
                update_task(job_id, progress=progress_value, message=f"Background removal {completed}/{total}")

            update_task(job_id, progress=35, message="Removing background")
            remove_background_parallel(
                processed_paths,
                model_name=model_name,
                feather=feather,
                grow=grow,
                workers=workers,
                selected_bbox=selected_bbox,
                progress_callback=progress_callback,
            )
        else:
            update_task(job_id, progress=35, message="Skipping background removal")
            if selected_bbox:
                for frame_path in processed_paths:
                    with Image.open(frame_path) as img:
                        image = apply_component_bbox(img.convert("RGBA"), selected_bbox)
                        image.save(frame_path)

        if processed_paths and any((crop_left, crop_top, crop_right, crop_bottom)):
            update_task(job_id, progress=60, message="Cropping with custom margins")
            crop_box = crop_frames_with_margins(
                processed_paths,
                crop_left,
                crop_top,
                crop_right,
                crop_bottom,
            )
            if crop_box:
                new_width = crop_box[2] - crop_box[0]
                new_height = crop_box[3] - crop_box[1]
                if new_width > 0 and new_height > 0 and frame_watermarks:
                    adjusted_map: dict[str, list[dict[str, object]]] = {}
                    for frame_name, boxes in frame_watermarks.items():
                        adjusted_list: list[dict[str, object]] = []
                        for box in boxes:
                            x1, y1, x2, y2 = box.get("bbox", [0, 0, 0, 0])
                            x1 = clamp(int(x1) - crop_box[0], 0, new_width)
                            y1 = clamp(int(y1) - crop_box[1], 0, new_height)
                            x2 = clamp(int(x2) - crop_box[0], 0, new_width)
                            y2 = clamp(int(y2) - crop_box[1], 0, new_height)
                            if x1 < x2 and y1 < y2:
                                area = (x2 - x1) * (y2 - y1)
                                adjusted_list.append({
                                    "bbox": [x1, y1, x2, y2],
                                    "area": area,
                                    "score": box.get("score", 0.0),
                                })
                        adjusted_map[frame_name] = adjusted_list
                    frame_watermarks = adjusted_map
                update_task(job_id, progress=65, message=f"Cropped to {new_width}��{new_height}")
            else:
                update_task(job_id, progress=65, message="Cropping with custom margins (no change)")

        if legacy_flow:
            final_filename: str
            if output_mode == "gif" and file_type == "video":
                update_task(job_id, progress=80, message="Rendering GIF")
                generate_gif(
                    processed_paths,
                    output_path,
                    fps=fps,
                    threshold=threshold,
                    colors=colors,
                    pingpong=pingpong,
                    optimize=optimize,
                )
                final_filename = output_path.name
            else:
                update_task(job_id, progress=80, message="Exporting PNG frames")
                if len(processed_paths) == 1:
                    final_filename = f"{job_id}.png"
                    final_path = OUTPUT_DIR / final_filename
                    shutil.copy(processed_paths[0], final_path)
                else:
                    final_filename = f"{job_id}.zip"
                    zip_path = OUTPUT_DIR / final_filename
                    create_zip(processed_paths, zip_path)
            cleanup_job_workspace(job_id, preserve_state=False)
            update_task(
                job_id,
                status="completed",
                progress=100,
                message="Done, download is ready",
                download_url=f"/download/{job_id}?filename={final_filename}",
                review_url=None,
            )
            return

        frame_records = []
        for idx, processed_path in enumerate(processed_paths):
            thumb_name = f"{processed_path.stem}_thumb.png"
            thumb_path = job_dirs["thumb_dir"] / thumb_name
            generate_thumbnail(processed_path, thumb_path)
            frame_records.append(
                {
                    "index": idx,
                    "filename": processed_path.name,
                    "source_filename": processed_path.name,
                    "thumbnail": thumb_name,
                    "deleted": False,
                    "confirmed": False,
                    "last_updated": utc_timestamp(),
                    "params": {
                        "model": model_name,
                        "feather": feather,
                        "grow": grow,
                        "selected_bbox": selected_bbox,
                        "remove_bg": remove_bg_flag,
                        "remove_watermark": watermark_enabled,
                        "watermark_radius": watermark_radius,
                        "threshold": threshold,
                    },
                    "manual_mask": None,
                    "watermarks": frame_watermarks.get(processed_path.name, []),
                }
            )

        job_state["frames"] = frame_records
        job_state["frames_ready"] = True
        job_state["reverse_appended"] = False
        job_state["review_url"] = f"/review/{job_id}"
        job_state["frame_count"] = len(frame_records)
        job_state["updated_at"] = utc_timestamp()

        update_task(
            job_id,
            status="review",
            progress=100,
            message="Frames ready for review",
            download_url=None,
            review_url=job_state["review_url"],
        )
    except Exception as exc:  # pylint: disable=broad-except
        cleanup_job_workspace(job_id, preserve_state=False)
        update_task(job_id, status="failed", progress=100, message="Processing failed", error=str(exc))
    finally:
        if upload_path.exists():
            upload_path.unlink(missing_ok=True)


@app.route("/", methods=["GET", "POST"])
def index():
    default_workers = clamp(os.cpu_count() or 1, 1, 8)
    if request.method == "POST":
        file = request.files.get("video")
        if not file or file.filename == "":
            return render_template(
                "index.html",
                error="Please select a file first",
                default_workers=default_workers,
            )

        file_type = detect_file_type(file.filename)
        if file_type == "unknown":
            return render_template(
                "index.html",
                error="Unsupported file format",
                default_workers=default_workers,
            )

        try:
            fps = clamp(int(request.form.get("fps", 12)), 1, 60)
            width_raw = request.form.get("width")
            width = int(width_raw) if width_raw else None
            threshold = clamp(int(request.form.get("threshold", 128)), 0, 255)
            feather = max(0.0, float(request.form.get("feather", 0)))
            grow = clamp(int(request.form.get("grow", 0)), -10, 10)
            colors = clamp(int(request.form.get("colors", 255)), 16, 255)
            workers = clamp(int(request.form.get("workers", default_workers)), 1, os.cpu_count() or 1)
            crop_left = parse_non_negative_int(request.form.get("crop_left"))
            crop_top = parse_non_negative_int(request.form.get("crop_top"))
            crop_right = parse_non_negative_int(request.form.get("crop_right"))
            crop_bottom = parse_non_negative_int(request.form.get("crop_bottom"))
            watermark_radius = clamp(int(request.form.get("watermark_radius", 3)), 1, 32)
        except ValueError:
            return render_template(
                "index.html",
                error="Invalid parameter format",
                default_workers=default_workers,
            )

        model_name = request.form.get("model", "u2net")
        remove_bg_flag = str_to_bool(request.form.get("remove_bg"))
        remove_watermark_flag = str_to_bool(request.form.get("remove_watermark"))
        watermark_boxes = parse_watermark_boxes(request.form.get("watermark_boxes"))
        if watermark_boxes and not remove_watermark_flag:
            remove_watermark_flag = True
        pingpong = str_to_bool(request.form.get("pingpong"))
        optimize = str_to_bool(request.form.get("optimize"))
        output_mode = request.form.get("output_mode", "gif")
        selected_bbox = parse_bbox(request.form.get("component_bbox"))
        legacy_flow = str_to_bool(request.form.get("legacy_flow"))

        if file_type == "image":
            output_mode = "png"
        elif output_mode not in {"gif", "png"}:
            output_mode = "gif"

        if watermark_boxes and not HAS_CV2:
            return render_template(
                "index.html",
                error="当前环境缺少 OpenCV，暂时无法进行去水印",
                default_workers=default_workers,
            )

        job_id = uuid.uuid4().hex
        job_dir = UPLOAD_DIR / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        safe_name = Path(file.filename).name
        suffix = Path(safe_name).suffix or ""
        upload_path = job_dir / f"upload{suffix}"
        output_path = OUTPUT_DIR / f"{job_id}.gif"

        file.save(upload_path)

        TASKS[job_id] = {
            "status": "queued",
            "progress": 0,
            "message": "Waiting in queue",
            "download_url": None,
            "error": None,
            "review_url": None,
        }

        JOB_STATE[job_id] = {
            "job_id": job_id,
            "_lock": Lock(),
            "frames": [],
            "frames_ready": False,
            "reverse_appended": False,
            "review_url": None,
            "created_at": utc_timestamp(),
            "updated_at": utc_timestamp(),
            "legacy_flow": legacy_flow,
            "watermark_settings": {
                "enabled": bool((remove_watermark_flag or watermark_boxes) and HAS_CV2),
                "radius": watermark_radius,
                "manual_boxes": watermark_boxes,
            },
        }

        thread = Thread(
            target=process_job,
            args=(
                job_id,
                upload_path,
                job_dir,
                output_path,
                fps,
                width,
                remove_bg_flag,
                remove_watermark_flag,
                watermark_radius,
                watermark_boxes,
                threshold,
                model_name,
                feather,
                grow,
                colors,
                workers,
                output_mode,
                selected_bbox,
                file_type,
                pingpong,
                optimize,
                crop_left,
                crop_top,
                crop_right,
                crop_bottom,
                legacy_flow,
            ),
            daemon=True,
        )
        thread.start()

        return redirect(url_for("status_page", job_id=job_id))

    return render_template("index.html", default_workers=default_workers)


@app.post("/preview")
def preview():
    file = request.files.get("video")
    if not file or file.filename == "":
        return jsonify({"error": "Please choose a file first"}), 400

    file_type = detect_file_type(file.filename)
    if file_type == "unknown":
        return jsonify({"error": "Unsupported file format"}), 400

    try:
        width_raw = request.form.get("width")
        width = int(width_raw) if width_raw else None
        threshold = clamp(int(request.form.get("threshold", 128)), 0, 255)
        model_name = request.form.get("model", "u2net")
        feather = max(0.0, float(request.form.get("feather", 0)))
        grow = clamp(int(request.form.get("grow", 0)), -10, 10)
        colors = clamp(int(request.form.get("colors", 255)), 16, 255)
        crop_left = parse_non_negative_int(request.form.get("crop_left"))
        crop_top = parse_non_negative_int(request.form.get("crop_top"))
        crop_right = parse_non_negative_int(request.form.get("crop_right"))
        crop_bottom = parse_non_negative_int(request.form.get("crop_bottom"))
        watermark_radius = clamp(int(request.form.get("watermark_radius", 3)), 1, 32)
    except ValueError:
        return jsonify({"error": "Invalid parameter format"}), 400

    remove_bg_flag = str_to_bool(request.form.get("remove_bg"))
    remove_watermark_flag = str_to_bool(request.form.get("remove_watermark"))
    detect_watermark_flag = str_to_bool(request.form.get("detect_watermark"))
    manual_boxes = parse_watermark_boxes(request.form.get("watermark_boxes"))
    auto_detect_flag = detect_watermark_flag or (remove_watermark_flag and not manual_boxes)

    if remove_watermark_flag and manual_boxes and not HAS_CV2:
        return jsonify({"error": "Watermark removal requires OpenCV"}), 400

    tmp_id = uuid.uuid4().hex
    upload_path = UPLOAD_DIR / f"preview_{tmp_id}_{file.filename}"
    frame_path = UPLOAD_DIR / f"preview_{tmp_id}.png"

    file.save(upload_path)

    try:
        if file_type == "image":
            with Image.open(upload_path) as img:
                img = img.convert("RGBA")
                if width and width > 0 and img.width != width:
                    scale = width / img.width
                    height = max(1, int(img.height * scale))
                    img = img.resize((width, height), Image.LANCZOS)
                img.save(frame_path)
        else:
            extract_preview_frame(upload_path, frame_path, width)
        image = Image.open(frame_path).convert("RGBA")
        watermarks: list[dict[str, object]] = []
        if auto_detect_flag:
            if not HAS_CV2:
                return jsonify({"error": "Watermark detection requires OpenCV"}), 400
            watermarks = detect_watermark_regions(image)
        if manual_boxes:
            watermarks = boxes_to_metadata(manual_boxes)
        if remove_watermark_flag:
            if manual_boxes:
                image, watermarks = apply_manual_watermark_removal(image, manual_boxes, watermark_radius)
            else:
                if not HAS_CV2:
                    return jsonify({"error": "Watermark removal requires OpenCV"}), 400
                image, watermarks = apply_watermark_removal(image, radius=watermark_radius)
        if remove_bg_flag:
            working_bytes = image_to_png_bytes(image)
            result = remove(working_bytes, session=get_thread_session(model_name))
            image = Image.open(io.BytesIO(result)).convert("RGBA")
        image = apply_alpha_adjust(image, feather, grow)
        if any((crop_left, crop_top, crop_right, crop_bottom)):
            box = build_crop_box(image.width, image.height, crop_left, crop_top, crop_right, crop_bottom)
            if box != (0, 0, image.width, image.height):
                crop_x1, crop_y1, crop_x2, crop_y2 = box
                if watermarks:
                    adjusted: list[dict[str, object]] = []
                    new_width = crop_x2 - crop_x1
                    new_height = crop_y2 - crop_y1
                    for wm in watermarks:
                        bbox = wm.get("bbox") if isinstance(wm, dict) else wm
                        if not bbox or len(bbox) != 4:
                            continue
                        x1, y1, x2, y2 = bbox
                        x1 = clamp(x1 - crop_x1, 0, new_width)
                        y1 = clamp(y1 - crop_y1, 0, new_height)
                        x2 = clamp(x2 - crop_x1, 0, new_width)
                        y2 = clamp(y2 - crop_y1, 0, new_height)
                        if x1 < x2 and y1 < y2:
                            area = (x2 - x1) * (y2 - y1)
                            base_score = wm.get("score", 1.0) if isinstance(wm, dict) else 1.0
                            adjusted.append({
                                "bbox": [int(x1), int(y1), int(x2), int(y2)],
                                "area": int(area),
                                "score": base_score,
                            })
                    watermarks = adjusted
                image = image.crop(box)
        components = detect_components(image, threshold)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
        return jsonify(
            {
                "image": f"data:image/png;base64,{encoded}",
                "width": image.width,
                "height": image.height,
                "components": components,
                "watermarks": watermarks,
                "file_type": file_type,
            }
        )
    except Exception as exc:  # pylint: disable=broad-except
        return jsonify({"error": str(exc)}), 500
    finally:
        if frame_path.exists():
            frame_path.unlink(missing_ok=True)
        if upload_path.exists():
            upload_path.unlink(missing_ok=True)


@app.get("/frames/<job_id>")
def list_frames(job_id: str):
    try:
        job_state = get_job_state(job_id)
    except KeyError:
        return jsonify({"error": "Job not found"}), 404
    if not job_state.get("frames_ready"):
        return jsonify({"error": "Frames are not ready yet"}), 409
    frames_payload: list[dict] = []
    for frame in job_state.get("frames", []):
        payload = sanitized_frame_payload(job_id, frame)
        payload["thumbnail_url"] = url_for("serve_frame_thumbnail", job_id=job_id, filename=frame["thumbnail"])
        payload["image_url"] = url_for("serve_frame_image", job_id=job_id, filename=frame["filename"])
        frames_payload.append(payload)
    deleted_count = sum(1 for frame in job_state.get("frames", []) if frame.get("deleted"))
    confirmed_count = sum(1 for frame in job_state.get("frames", []) if frame.get("confirmed"))
    response = {
        "job_id": job_id,
        "frames": frames_payload,
        "frame_count": len(frames_payload),
        "deleted_count": deleted_count,
        "confirmed_count": confirmed_count,
        "reverse_appended": job_state.get("reverse_appended", False),
        "gif_settings": job_state.get("gif_settings", {}),
        "crop_margins": job_state.get("crop_margins", {}),
        "selected_bbox": job_state.get("selected_bbox"),
        "pingpong_default": job_state.get("pingpong_default", False),
        "remove_bg": job_state.get("remove_bg", False),
        "watermark_settings": job_state.get("watermark_settings", {}),
        "review_url": job_state.get("review_url"),
        "updated_at": job_state.get("updated_at"),
        "legacy_flow": job_state.get("legacy_flow", False),
        "last_parameters": job_state.get("last_parameters", {}),
        "model_name": job_state.get("model_name"),
        "output_mode": job_state.get("output_mode"),
        "file_type": job_state.get("file_type"),
    }
    return jsonify(response)


@app.get("/frames/<job_id>/media/<path:filename>")
def serve_frame_image(job_id: str, filename: str):
    try:
        job_state = get_job_state(job_id)
    except KeyError:
        abort(404)
    return send_frame_file(job_state, "processed_dir", filename)


@app.get("/frames/<job_id>/thumbnails/<path:filename>")
def serve_frame_thumbnail(job_id: str, filename: str):
    try:
        job_state = get_job_state(job_id)
    except KeyError:
        abort(404)
    return send_frame_file(job_state, "thumb_dir", filename)


@app.post("/frames/<job_id>/<int:frame_index>/reprocess")
def reprocess_frame(job_id: str, frame_index: int):
    try:
        job_state = get_job_state(job_id)
    except KeyError:
        return jsonify({"error": "Job not found"}), 404
    if not job_state.get("frames_ready"):
        return jsonify({"error": "Frames are not ready yet"}), 409
    payload = request.get_json(silent=True) or {}
    lock = job_state.setdefault("_lock", Lock())
    with lock:
        try:
            frame = find_frame(job_state, frame_index)
        except KeyError:
            return jsonify({"error": "Frame not found"}), 404
        source_path = frame_source_path(job_state, frame)
        if not source_path.exists():
            return jsonify({"error": "Source frame is missing"}), 500
        watermark_settings = job_state.get("watermark_settings", {})
        manual_boxes_job = [list(map(int, box)) for box in (watermark_settings.get("manual_boxes") or [])]
        params = frame.get("params", {}).copy()
        model = payload.get("model", params.get("model") or job_state.get("model_name") or "u2net")
        remove_bg_flag = payload.get("remove_bg")
        if remove_bg_flag is None:
            remove_bg_flag = params.get("remove_bg", job_state.get("remove_bg", False))
        else:
            remove_bg_flag = bool(remove_bg_flag)
        feather_value = payload.get("feather", params.get("feather", job_state.get("last_parameters", {}).get("feather", 0.0)))
        try:
            feather_value = max(0.0, float(feather_value))
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid feather value"}), 400
        grow_value = payload.get("grow", params.get("grow", job_state.get("last_parameters", {}).get("grow", 0)))
        try:
            grow_value = clamp(int(grow_value), -10, 10)
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid grow value"}), 400
        threshold_value = payload.get("threshold", params.get("threshold", job_state.get("gif_settings", {}).get("threshold", 128)))
        try:
            threshold_value = clamp(int(threshold_value), 0, 255)
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid threshold value"}), 400
        selected_override = payload.get("selected_bbox")
        if selected_override is not None:
            frame_bbox = selected_override
        else:
            frame_bbox = params.get("selected_bbox", job_state.get("selected_bbox"))
        image_bytes = source_path.read_bytes()
        base_image = Image.open(io.BytesIO(image_bytes)).convert("RGBA")
        watermark_settings = job_state.get("watermark_settings", {})
        watermark_flag_raw = payload.get("remove_watermark")
        if watermark_flag_raw is None:
            remove_watermark_flag = bool(watermark_settings.get("enabled", False))
        else:
            remove_watermark_flag = bool(watermark_flag_raw)
        watermark_radius_value = payload.get("watermark_radius", watermark_settings.get("radius", 3))
        try:
            watermark_radius_value = clamp(int(watermark_radius_value), 1, 32)
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid watermark radius"}), 400
        watermarks: list[dict[str, object]] = []
        if remove_watermark_flag:
            if manual_boxes_job:
                if not HAS_CV2:
                    return jsonify({"error": "Watermark removal requires OpenCV"}), 400
                base_image, watermarks = apply_manual_watermark_removal(base_image, manual_boxes_job, watermark_radius_value)
            else:
                if not HAS_CV2:
                    return jsonify({"error": "Watermark removal requires OpenCV"}), 400
                base_image, watermarks = apply_watermark_removal(base_image, radius=watermark_radius_value)
        elif manual_boxes_job:
            watermarks = boxes_to_metadata(manual_boxes_job)
        elif watermark_settings.get("enabled") and HAS_CV2:
            watermarks = detect_watermark_regions(base_image)
        if remove_bg_flag:
            session = get_session(model)
            working_bytes = image_to_png_bytes(base_image)
            removed_bytes = remove(working_bytes, session=session)
            working = Image.open(io.BytesIO(removed_bytes)).convert("RGBA")
        else:
            working = base_image.copy()
        working = apply_alpha_adjust(working, feather_value, grow_value)
        working = apply_alpha_threshold(working, threshold_value)
        working = apply_component_bbox(working, frame_bbox)
        margins = job_state.get("crop_margins", {})
        crop_left = margins.get("left", 0)
        crop_top = margins.get("top", 0)
        crop_right = margins.get("right", 0)
        crop_bottom = margins.get("bottom", 0)
        if any((crop_left, crop_top, crop_right, crop_bottom)):
            crop_box = build_crop_box(
                working.width,
                working.height,
                crop_left,
                crop_top,
                crop_right,
                crop_bottom,
            )
            if crop_box != (0, 0, working.width, working.height):
                if watermarks:
                    adjusted: list[dict[str, object]] = []
                    new_width = crop_box[2] - crop_box[0]
                    new_height = crop_box[3] - crop_box[1]
                    for wm in watermarks:
                        x1, y1, x2, y2 = wm.get("bbox", [0, 0, 0, 0])
                        x1 = clamp(int(x1) - crop_box[0], 0, new_width)
                        y1 = clamp(int(y1) - crop_box[1], 0, new_height)
                        x2 = clamp(int(x2) - crop_box[0], 0, new_width)
                        y2 = clamp(int(y2) - crop_box[1], 0, new_height)
                        if x1 < x2 and y1 < y2:
                            area = (x2 - x1) * (y2 - y1)
                            adjusted.append({
                                "bbox": [x1, y1, x2, y2],
                                "area": area,
                                "score": wm.get("score", 0.0),
                            })
                    watermarks = adjusted
                working = working.crop(crop_box)
        processed_path = frame_processed_path(job_state, frame)
        working.save(processed_path)
        manual_payload = frame.get("manual_mask")
        if manual_payload:
            with Image.open(processed_path) as manual_img:
                edited_img = apply_manual_strokes(manual_img.convert("RGBA"), manual_payload)
                edited_img.save(processed_path)
        thumb_path = frame_thumbnail_path(job_state, frame)
        generate_thumbnail(processed_path, thumb_path)
        now_ts = utc_timestamp()
        frame["watermarks"] = watermarks
        wm_settings = job_state.setdefault("watermark_settings", {})
        wm_settings["enabled"] = remove_watermark_flag
        wm_settings["radius"] = watermark_radius_value
        if manual_boxes_job:
            wm_settings.setdefault("manual_boxes", manual_boxes_job)
        frame["params"] = {
            "model": model,
            "feather": feather_value,
            "grow": grow_value,
            "threshold": threshold_value,
            "selected_bbox": frame_bbox,
            "remove_bg": remove_bg_flag,
            "remove_watermark": remove_watermark_flag,
            "watermark_radius": watermark_radius_value,
        }
        frame["last_updated"] = now_ts
        frame["deleted"] = False
        if "confirmed" in payload:
            frame["confirmed"] = bool(payload.get("confirmed"))
        job_state["last_parameters"] = frame["params"].copy()
        job_state["updated_at"] = now_ts
        update_task(job_id, status="review", message=f"Frame {frame_index} reprocessed")
        response_frame = sanitized_frame_payload(job_id, frame)
        response_frame["thumbnail_url"] = url_for("serve_frame_thumbnail", job_id=job_id, filename=frame["thumbnail"]) + f"?t={now_ts}"
        response_frame["image_url"] = url_for("serve_frame_image", job_id=job_id, filename=frame["filename"]) + f"?t={now_ts}"
        return jsonify({"frame": response_frame})


@app.post("/frames/<job_id>/<int:frame_index>/mask")
def mask_frame(job_id: str, frame_index: int):
    try:
        job_state = get_job_state(job_id)
    except KeyError:
        return jsonify({"error": "Job not found"}), 404
    if not job_state.get("frames_ready"):
        return jsonify({"error": "Frames are not ready yet"}), 409
    payload = request.get_json(silent=True) or {}
    lock = job_state.setdefault("_lock", Lock())
    with lock:
        try:
            frame = find_frame(job_state, frame_index)
        except KeyError:
            return jsonify({"error": "Frame not found"}), 404
        processed_path = frame_processed_path(job_state, frame)
        if not processed_path.exists():
            return jsonify({"error": "Frame file is missing"}), 500
        try:
            with Image.open(processed_path) as img:
                updated = apply_manual_strokes(img.convert("RGBA"), payload)
                updated.save(processed_path)
        except Exception as exc:  # pylint: disable=broad-except
            return jsonify({"error": f"Failed to apply mask: {exc}"}), 400
        thumb_path = frame_thumbnail_path(job_state, frame)
        generate_thumbnail(processed_path, thumb_path)
        now_ts = utc_timestamp()
        frame["manual_mask"] = payload
        frame["deleted"] = False
        rects = payload.get("rects") or []
        frame["watermarks"] = boxes_to_metadata([[int(v) for v in rect] for rect in rects if isinstance(rect, (list, tuple)) and len(rect) == 4])
        frame["last_updated"] = now_ts
        job_state["updated_at"] = now_ts
        update_task(job_id, status="review", message=f"Frame {frame_index} manually edited")
        response_frame = sanitized_frame_payload(job_id, frame)
        response_frame["thumbnail_url"] = url_for("serve_frame_thumbnail", job_id=job_id, filename=frame["thumbnail"]) + f"?t={now_ts}"
        response_frame["image_url"] = url_for("serve_frame_image", job_id=job_id, filename=frame["filename"]) + f"?t={now_ts}"
        return jsonify({"frame": response_frame})


@app.post("/frames/<job_id>/<int:frame_index>/inpaint")
def inpaint_frame(job_id: str, frame_index: int):
    try:
        job_state = get_job_state(job_id)
    except KeyError:
        return jsonify({"error": "Job not found"}), 404
    if not job_state.get("frames_ready"):
        return jsonify({"error": "Frames are not ready yet"}), 409

    if not HAS_CV2:
        return jsonify({"error": "Watermark removal requires OpenCV installed on server"}), 400

    payload = request.get_json(silent=True) or {}
    try:
        radius = clamp(int(payload.get("radius", 3)), 1, 32)
        apply_all = bool(payload.get("apply_all", False))
    except Exception:
        return jsonify({"error": "Invalid parameters"}), 400

    lock = job_state.setdefault("_lock", Lock())
    with lock:
        targets = []
        if apply_all:
            targets = [f for f in job_state.get("frames", []) if not f.get("deleted")]
        else:
            try:
                targets = [find_frame(job_state, frame_index)]
            except KeyError:
                return jsonify({"error": "Frame not found"}), 404

        processed_dir = job_path(job_state, "processed_dir")
        updated_any = False
        now_ts = utc_timestamp()

        for frame in targets:
            processed_path = processed_dir / frame["filename"]
            if not processed_path.exists():
                continue
            try:
                with Image.open(processed_path) as img:
                    img = img.convert("RGBA")
                    mask = build_mask_from_payload(payload, img.size)
                    updated = inpaint_with_mask(img, mask, radius=radius)
                    updated.save(processed_path)
                thumb_path = frame_thumbnail_path(job_state, frame)
                generate_thumbnail(processed_path, thumb_path)
                frame["last_updated"] = now_ts
                frame["deleted"] = False
                frame["watermarks"] = []
                updated_any = True
            except Exception as exc:  # pylint: disable=broad-except
                return jsonify({"error": f"Inpaint failed on frame {frame['index']}: {exc}"}), 500

        if not updated_any:
            return jsonify({"error": "No frames updated"}), 400

        job_state["updated_at"] = now_ts
        update_task(job_id, status="review", message=("Watermark removed (all frames)" if apply_all else f"Watermark removed on frame {frame_index}"))

        # Respond with the specific frame payload if single, otherwise with summary
        if not apply_all:
            frame = targets[0]
            response_frame = sanitized_frame_payload(job_id, frame)
            response_frame["thumbnail_url"] = url_for("serve_frame_thumbnail", job_id=job_id, filename=frame["thumbnail"]) + f"?t={now_ts}"
            response_frame["image_url"] = url_for("serve_frame_image", job_id=job_id, filename=frame["filename"]) + f"?t={now_ts}"
            return jsonify({"frame": response_frame})
        return jsonify({"ok": True, "updated": len(targets)})


@app.delete("/frames/<job_id>/<int:frame_index>")
def delete_frame(job_id: str, frame_index: int):
    try:
        job_state = get_job_state(job_id)
    except KeyError:
        return jsonify({"error": "Job not found"}), 404
    lock = job_state.setdefault("_lock", Lock())
    with lock:
        try:
            frame = find_frame(job_state, frame_index)
        except KeyError:
            return jsonify({"error": "Frame not found"}), 404
        frame["deleted"] = True
        frame["confirmed"] = False
        frame["last_updated"] = utc_timestamp()
        job_state["updated_at"] = frame["last_updated"]
        update_task(job_id, status="review", message=f"Frame {frame_index} deleted")
        payload = sanitized_frame_payload(job_id, frame)
        payload["thumbnail_url"] = url_for("serve_frame_thumbnail", job_id=job_id, filename=frame["thumbnail"])
        payload["image_url"] = url_for("serve_frame_image", job_id=job_id, filename=frame["filename"])
        return jsonify({"frame": payload})


@app.post("/frames/<job_id>/<int:frame_index>/restore")
def restore_frame(job_id: str, frame_index: int):
    try:
        job_state = get_job_state(job_id)
    except KeyError:
        return jsonify({"error": "Job not found"}), 404
    lock = job_state.setdefault("_lock", Lock())
    with lock:
        try:
            frame = find_frame(job_state, frame_index)
        except KeyError:
            return jsonify({"error": "Frame not found"}), 404
        frame["deleted"] = False
        frame["last_updated"] = utc_timestamp()
        job_state["updated_at"] = frame["last_updated"]
        update_task(job_id, status="review", message=f"Frame {frame_index} restored")
        payload = sanitized_frame_payload(job_id, frame)
        payload["thumbnail_url"] = url_for("serve_frame_thumbnail", job_id=job_id, filename=frame["thumbnail"])
        payload["image_url"] = url_for("serve_frame_image", job_id=job_id, filename=frame["filename"])
        return jsonify({"frame": payload})


@app.post("/frames/<job_id>/<int:frame_index>/confirm")
def confirm_frame(job_id: str, frame_index: int):
    try:
        job_state = get_job_state(job_id)
    except KeyError:
        return jsonify({"error": "Job not found"}), 404
    payload = request.get_json(silent=True) or {}
    confirmed_flag = bool(payload.get("confirmed", True))
    lock = job_state.setdefault("_lock", Lock())
    with lock:
        try:
            frame = find_frame(job_state, frame_index)
        except KeyError:
            return jsonify({"error": "Frame not found"}), 404
        frame["confirmed"] = confirmed_flag
        frame["last_updated"] = utc_timestamp()
        job_state["updated_at"] = frame["last_updated"]
        payload_response = sanitized_frame_payload(job_id, frame)
        payload_response["thumbnail_url"] = url_for("serve_frame_thumbnail", job_id=job_id, filename=frame["thumbnail"])
        payload_response["image_url"] = url_for("serve_frame_image", job_id=job_id, filename=frame["filename"])
        return jsonify({"frame": payload_response})


@app.post("/frames/<job_id>/finalize")
def finalize_frames(job_id: str):
    try:
        job_state = get_job_state(job_id)
    except KeyError:
        return jsonify({"error": "Job not found"}), 404
    if not job_state.get("frames_ready"):
        return jsonify({"error": "Frames are not ready yet"}), 409
    payload = request.get_json(silent=True) or {}
    lock = job_state.setdefault("_lock", Lock())
    with lock:
        frames = [frame for frame in job_state.get("frames", []) if not frame.get("deleted")]
        if not frames:
            return jsonify({"error": "No frames selected"}), 400
        processed_dir = job_path(job_state, "processed_dir")
        frame_paths = [processed_dir / frame["filename"] for frame in frames if (processed_dir / frame["filename"]).exists()]
        if not frame_paths:
            return jsonify({"error": "Frame files are missing"}), 500
        gif_settings = job_state.get("gif_settings", {}).copy()
        fps_value = payload.get("fps", gif_settings.get("fps", 12))
        try:
            fps_value = clamp(int(fps_value), 1, 60)
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid fps value"}), 400
        threshold_value = payload.get("threshold", gif_settings.get("threshold", 128))
        try:
            threshold_value = clamp(int(threshold_value), 0, 255)
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid threshold value"}), 400
        colors_value = payload.get("colors", gif_settings.get("colors", 255))
        try:
            colors_value = clamp(int(colors_value), 16, 255)
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid colors value"}), 400
        optimize_value = payload.get("optimize")
        if optimize_value is None:
            optimize_value = gif_settings.get("optimize", False)
        else:
            optimize_value = bool(optimize_value)
        auto_reverse = payload.get("auto_reverse")
        if auto_reverse is None:
            auto_reverse = payload.get("pingpong")
        if auto_reverse is None:
            auto_reverse = job_state.get("pingpong_default", False)
        else:
            auto_reverse = bool(auto_reverse)
        job_state["gif_settings"] = {
            "fps": fps_value,
            "threshold": threshold_value,
            "colors": colors_value,
            "optimize": optimize_value,
        }
        job_state["reverse_appended"] = auto_reverse
        job_state["updated_at"] = utc_timestamp()
        output_mode = job_state.get("output_mode", "gif")
        filename_override = payload.get("filename")
        if filename_override:
            safe_filename = Path(filename_override).name
        else:
            safe_filename = ""
        if not safe_filename:
            if output_mode == "gif":
                safe_filename = f"{job_id}.gif"
            elif len(frame_paths) == 1:
                safe_filename = f"{job_id}.png"
            else:
                safe_filename = f"{job_id}.zip"
        else:
            if output_mode == "gif" and not safe_filename.lower().endswith(".gif"):
                safe_filename = f"{safe_filename}.gif"
            elif output_mode != "gif" and not safe_filename.lower().endswith(".zip"):
                safe_filename = f"{safe_filename}.zip"
        output_path = OUTPUT_DIR / safe_filename
        output_path.unlink(missing_ok=True)
        update_task(job_id, status="finalizing", progress=90, message="Generating final output", download_url=None)
        if output_mode == "gif":
            generate_gif(
                frame_paths,
                output_path,
                fps=fps_value,
                threshold=threshold_value,
                colors=colors_value,
                pingpong=auto_reverse,
                optimize=optimize_value,
            )
        else:
            if len(frame_paths) == 1:
                shutil.copy(frame_paths[0], output_path)
            else:
                create_zip(frame_paths, output_path)
        job_state["last_output"] = safe_filename
        job_state["last_finalized_at"] = utc_timestamp()
        download_url = f"/download/{job_id}?filename={safe_filename}"
        update_task(
            job_id,
            status="completed",
            progress=100,
            message="Output ready",
            download_url=download_url,
            review_url=job_state.get("review_url"),
        )
        response = {
            "download_url": download_url,
            "filename": safe_filename,
            "auto_reverse": auto_reverse,
            "frame_count": len(frame_paths),
            "output_mode": output_mode,
        }
        return jsonify(response)


@app.route("/status/<job_id>")
def status_page(job_id: str):
    if job_id not in TASKS:
        return redirect(url_for("index"))
    return render_template("status.html", job_id=job_id)


@app.route("/status/<job_id>/data")
def status_data(job_id: str):
    task = TASKS.get(job_id)
    if not task:
        return jsonify({"error": "Task not found"}), 404
    return jsonify(task)


@app.get("/review/<job_id>")
def review_page(job_id: str):
    try:
        job_state = get_job_state(job_id)
    except KeyError:
        return redirect(url_for("index"))
    if not job_state.get("frames_ready"):
        task = TASKS.get(job_id)
        if task and task.get("status") not in {"failed", "completed"}:
            return redirect(url_for("status_page", job_id=job_id))
        return redirect(url_for("index"))
    return render_template("review.html", job_id=job_id)


@app.route("/download/<job_id>")
def download_file(job_id: str):
    filename = request.args.get("filename")
    if not filename:
        filename = f"{job_id}.gif"
    file_path = OUTPUT_DIR / filename
    if not file_path.exists():
        return render_template(
            "index.html",
            error="File is missing or expired",
            default_workers=clamp(os.cpu_count() or 1, 1, 8),
        )
    return send_from_directory(OUTPUT_DIR, filename, as_attachment=True)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
