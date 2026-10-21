"""Pure image operations: alpha tweaks, masks, inpainting, watermark detection, cropping."""
from __future__ import annotations

import io
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from scipy import ndimage

from ..util import clamp

try:
    import cv2  # type: ignore

    HAS_CV2 = True
except Exception:  # pragma: no cover - depends on environment
    cv2 = None
    HAS_CV2 = False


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


# ---------------------------------------------------------------- masks
def _draw_strokes(draw: ImageDraw.ImageDraw, strokes, sx: float, sy: float) -> None:
    for stroke in strokes or []:
        points = stroke.get("points") or []
        try:
            radius = max(1, int(stroke.get("radius", 8)))
        except (TypeError, ValueError):
            radius = 8
        scaled = []
        for point in points:
            if not isinstance(point, (list, tuple)) or len(point) != 2:
                continue
            try:
                scaled.append((float(point[0]) * sx, float(point[1]) * sy))
            except (TypeError, ValueError):
                continue
        if not scaled:
            continue
        if len(scaled) > 1:
            draw.line(scaled, fill=255, width=radius * 2, joint="curve")
        for x, y in scaled:
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=255)


def build_mask_from_payload(payload: Optional[dict], size: tuple[int, int]) -> Image.Image:
    """Binary mask ('L') from {rects, strokes, width, height}; coordinates scale to `size`."""
    mask = Image.new("L", size, 0)
    if not payload:
        return mask
    try:
        sx = size[0] / float(payload["width"]) if payload.get("width") else 1.0
        sy = size[1] / float(payload["height"]) if payload.get("height") else 1.0
    except (TypeError, ValueError, ZeroDivisionError):
        sx = sy = 1.0
    draw = ImageDraw.Draw(mask)
    for rect in payload.get("rects") or []:
        if not (isinstance(rect, (list, tuple)) and len(rect) == 4):
            continue
        try:
            x1, y1, x2, y2 = (float(v) for v in rect)
        except (TypeError, ValueError):
            continue
        draw.rectangle((x1 * sx, y1 * sy, x2 * sx, y2 * sy), fill=255)
    _draw_strokes(draw, payload.get("strokes"), sx, sy)
    return mask


def apply_manual_strokes(image: Image.Image, payload: Optional[dict]) -> Image.Image:
    """Erase (make transparent) the brushed strokes in payload."""
    if not payload or not payload.get("strokes") or not payload.get("width") or not payload.get("height"):
        return image
    image = to_rgba(image)
    mask = build_mask_from_payload(
        {"strokes": payload["strokes"], "width": payload["width"], "height": payload["height"]}, image.size
    )
    alpha = np.array(image.getchannel("A"))
    alpha[np.array(mask) > 0] = 0
    image.putalpha(Image.fromarray(alpha, "L"))
    return image


# ---------------------------------------------------------------- watermark
def inpaint_with_mask(image: Image.Image, mask: Image.Image, radius: int = 3) -> Image.Image:
    if not HAS_CV2:
        raise RuntimeError("去水印需要 OpenCV（opencv-python-headless）")
    image = to_rgba(image)
    alpha = image.getchannel("A")
    mask_np = np.array(mask.convert("L").point(lambda v: 255 if v else 0))
    bgr = cv2.cvtColor(np.array(image.convert("RGB")), cv2.COLOR_RGB2BGR)
    inpainted = cv2.inpaint(bgr, mask_np, float(max(1, int(radius))), cv2.INPAINT_TELEA)
    result = Image.fromarray(cv2.cvtColor(inpainted, cv2.COLOR_BGR2RGB), "RGB").convert("RGBA")
    result.putalpha(alpha)
    return result


def detect_watermark_regions(image: Image.Image, *, min_area_ratio: float = 0.0002,
                             max_area_ratio: float = 0.2, max_regions: int = 12) -> list[dict]:
    """Heuristic watermark candidates (edge gradient + morphology)."""
    if not HAS_CV2:
        return []
    gray = cv2.cvtColor(np.array(to_rgba(image).convert("RGB")), cv2.COLOR_RGB2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    grad = cv2.morphologyEx(blurred, cv2.MORPH_GRADIENT, cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)))
    _, thresh = cv2.threshold(grad, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    dilated = cv2.dilate(thresh, cv2.getStructuringElement(cv2.MORPH_RECT, (5, 3)), iterations=1)
    contours, _ = cv2.findContours(dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    height, width = gray.shape
    total_area = float(width * height) or 1.0
    results = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        area = float(w * h)
        ratio = area / total_area
        if area <= 0 or ratio < min_area_ratio or ratio > max_area_ratio:
            continue
        aspect = w / float(h or 1)
        if aspect > 20.0 or aspect < 0.2:
            continue
        margin = max(2, int(max(w, h) * 0.05))
        results.append({
            "bbox": [clamp(x - margin, 0, width), clamp(y - margin, 0, height),
                     clamp(x + w + margin, 0, width), clamp(y + h + margin, 0, height)],
            "area": int(area),
            "score": float(ratio),
        })
    results.sort(key=lambda item: item["area"], reverse=True)
    return results[:max_regions]


def remove_watermark_boxes(image: Image.Image, boxes: list[list[int]], radius: int) -> Image.Image:
    mask = build_mask_from_payload({"rects": boxes, "width": image.width, "height": image.height}, image.size)
    return inpaint_with_mask(image, mask, radius=radius)


def apply_watermark_removal(image: Image.Image, radius: int) -> tuple[Image.Image, list[dict]]:
    """Auto-detect and remove watermark regions."""
    detections = detect_watermark_regions(image)
    if not detections:
        return image, []
    return remove_watermark_boxes(image, [d["bbox"] for d in detections], radius), detections


# ---------------------------------------------------------------- cropping
def build_crop_box(width: int, height: int, left: int, top: int, right: int, bottom: int):
    if width <= 0 or height <= 0:
        return (0, 0, width, height)
    left_px = clamp(left, 0, width - 1)
    top_px = clamp(top, 0, height - 1)
    right_margin = min(clamp(right, 0, width - 1), max(0, width - left_px - 1))
    bottom_margin = min(clamp(bottom, 0, height - 1), max(0, height - top_px - 1))
    return left_px, top_px, max(left_px + 1, width - right_margin), max(top_px + 1, height - bottom_margin)


def adjust_regions_for_crop(regions: list[dict], crop_box) -> list[dict]:
    """Shift watermark region metadata into the cropped coordinate space."""
    new_width = crop_box[2] - crop_box[0]
    new_height = crop_box[3] - crop_box[1]
    adjusted = []
    for region in regions:
        bbox = region.get("bbox") if isinstance(region, dict) else region
        if not bbox or len(bbox) != 4:
            continue
        x1 = clamp(int(bbox[0]) - crop_box[0], 0, new_width)
        y1 = clamp(int(bbox[1]) - crop_box[1], 0, new_height)
        x2 = clamp(int(bbox[2]) - crop_box[0], 0, new_width)
        y2 = clamp(int(bbox[3]) - crop_box[1], 0, new_height)
        if x1 < x2 and y1 < y2:
            adjusted.append({
                "bbox": [x1, y1, x2, y2],
                "area": (x2 - x1) * (y2 - y1),
                "score": region.get("score", 1.0) if isinstance(region, dict) else 1.0,
            })
    return adjusted


def crop_to_margins(image: Image.Image, margins: dict, regions: Optional[list[dict]] = None):
    """Crop by left/top/right/bottom margins. Returns (image, regions)."""
    if not any(margins.get(k, 0) for k in ("left", "top", "right", "bottom")):
        return image, regions or []
    box = build_crop_box(image.width, image.height, margins.get("left", 0), margins.get("top", 0),
                         margins.get("right", 0), margins.get("bottom", 0))
    if box == (0, 0, image.width, image.height):
        return image, regions or []
    return image.crop(box), adjust_regions_for_crop(regions or [], box)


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
