"""Pure image operations: alpha tweaks, temporal smoothing, cropping, subject components."""
from __future__ import annotations

import io
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageFilter
from scipy import ndimage

from ..util import clamp


def to_rgba(image: Image.Image) -> Image.Image:
    return image if image.mode == "RGBA" else image.convert("RGBA")


def image_to_png_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


# ---------------------------------------------------------------- alpha tweaks
def apply_alpha_adjust(image: Image.Image, feather: float, grow: int) -> Image.Image:
    image = to_rgba(image)
    alpha = image.getchannel("A")
    if grow != 0:
        size = max(1, abs(grow) * 2 + 1)
        alpha = alpha.filter(ImageFilter.MaxFilter(size) if grow > 0 else ImageFilter.MinFilter(size))
    if feather > 0:
        alpha = alpha.filter(ImageFilter.GaussianBlur(radius=feather))
    image.putalpha(alpha)
    return image


def apply_alpha_threshold(image: Image.Image, threshold: int) -> Image.Image:
    threshold = clamp(threshold, 0, 255)
    if threshold <= 0 or threshold >= 255:
        return image
    image = to_rgba(image)
    alpha = image.getchannel("A").point(lambda value: 0 if value < threshold else value)
    image.putalpha(alpha)
    return image


def apply_component_bbox(image: Image.Image, bbox: Optional[list[int]]) -> Image.Image:
    """Keep only the pixels inside bbox; everything else becomes transparent."""
    if not bbox:
        return image
    image = to_rgba(image)
    x1, y1, x2, y2 = bbox
    x1, x2 = clamp(x1, 0, image.width), clamp(x2, 0, image.width)
    y1, y2 = clamp(y1, 0, image.height), clamp(y2, 0, image.height)
    if x1 >= x2 or y1 >= y2:
        return image
    arr = np.array(image)
    keep = np.zeros(arr.shape[:2], dtype=bool)
    keep[y1:y2, x1:x2] = True
    arr[~keep, 3] = 0
    return Image.fromarray(arr, "RGBA")


def smooth_alpha_values(alphas: list[np.ndarray], strength: float) -> list[np.ndarray]:
    """Blend each frame's alpha with its neighbours where the neighbours agree (static areas).

    Moving edges (neighbours disagree) are left alone so the result does not ghost.
    """
    strength = max(0.0, min(1.0, float(strength)))
    if strength <= 0 or len(alphas) < 3:
        return alphas
    result = [alphas[0]]
    for i in range(1, len(alphas) - 1):
        prev_a, cur, next_a = alphas[i - 1], alphas[i], alphas[i + 1]
        blended = cur * (1.0 - strength) + (prev_a + next_a) / 2.0 * strength
        result.append(np.where(np.abs(prev_a - next_a) <= 48.0, blended, cur))
    result.append(alphas[-1])
    return result


def smooth_alpha_sequence(paths: list[Path], strength: float) -> None:
    """Reduce frame-to-frame alpha flicker in the PNG files at `paths`, in place."""
    if strength <= 0 or len(paths) < 3:
        return
    alphas = []
    for path in paths:
        with Image.open(path) as img:
            alphas.append(np.array(to_rgba(img).getchannel("A"), dtype=np.float32))
    for path, new_alpha in zip(paths, smooth_alpha_values(alphas, strength)):
        with Image.open(path) as img:
            rgba = to_rgba(img).copy()
        rgba.putalpha(Image.fromarray(np.clip(new_alpha, 0, 255).astype(np.uint8), "L"))
        rgba.save(path)


# ---------------------------------------------------------------- cropping
def build_crop_box(width: int, height: int, left: int, top: int, right: int, bottom: int):
    if width <= 0 or height <= 0:
        return (0, 0, width, height)
    left_px = clamp(left, 0, width - 1)
    top_px = clamp(top, 0, height - 1)
    right_margin = min(clamp(right, 0, width - 1), max(0, width - left_px - 1))
    bottom_margin = min(clamp(bottom, 0, height - 1), max(0, height - top_px - 1))
    return left_px, top_px, max(left_px + 1, width - right_margin), max(top_px + 1, height - bottom_margin)


def crop_to_margins(image: Image.Image, margins: dict) -> Image.Image:
    """Crop by left/top/right/bottom margins."""
    if not any(margins.get(k, 0) for k in ("left", "top", "right", "bottom")):
        return image
    box = build_crop_box(image.width, image.height, margins.get("left", 0), margins.get("top", 0),
                         margins.get("right", 0), margins.get("bottom", 0))
    return image if box == (0, 0, image.width, image.height) else image.crop(box)


# ---------------------------------------------------------------- components
def detect_components(image: Image.Image, threshold: int, min_area: int = 800) -> list[dict]:
    """Connected opaque regions, used for the 'keep only this subject' selector."""
    alpha = np.array(to_rgba(image).getchannel("A"))
    labeled, _ = ndimage.label(alpha > threshold)
    height, width = alpha.shape
    components = []
    for idx, slc in enumerate(ndimage.find_objects(labeled) or [], start=1):
        if slc is None:
            continue
        y_slice, x_slice = slc
        y1, y2, x1, x2 = y_slice.start, y_slice.stop, x_slice.start, x_slice.stop
        area = int((labeled[y1:y2, x1:x2] == idx).sum())
        if area < min_area:
            continue
        components.append({
            "id": idx,
            "bbox": [int(x1), int(y1), int(x2), int(y2)],
            "bbox_norm": [x1 / width, y1 / height, x2 / width, y2 / height],
            "area": area,
        })
    return components
