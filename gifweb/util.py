"""Small pure helpers shared across modules."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .config import IMAGE_EXTS, VIDEO_EXTS

JOB_ID_RE = re.compile(r"^[0-9a-f]{32}$")


def clamp(value, lower, upper):
    return max(lower, min(upper, value))


def utc_timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def str_to_bool(value: Optional[str]) -> bool:
    if value is None:
        return False
    return str(value).strip().lower() in {"1", "true", "on", "yes"}


def parse_non_negative_int(value: Optional[str]) -> int:
    if value is None:
        return 0
    text = str(value).strip()
    if not text:
        return 0
    try:
        number = int(text)
    except ValueError as exc:
        raise ValueError(f"无效的整数：{value}") from exc
    return max(number, 0)


def detect_file_type(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    if ext in VIDEO_EXTS:
        return "video"
    if ext in IMAGE_EXTS:
        return "image"
    return "unknown"


def safe_suffix(filename: str) -> str:
    """Return a whitelisted lowercase extension for an uploaded file name (or '')."""
    ext = Path(filename).suffix.lower()
    return ext if ext in VIDEO_EXTS | IMAGE_EXTS else ""


def parse_bbox(raw: Optional[str]) -> Optional[list[int]]:
    if not raw:
        return None
    try:
        bbox = json.loads(raw)
        if isinstance(bbox, list) and len(bbox) == 4:
            return [int(v) for v in bbox]
    except (json.JSONDecodeError, TypeError, ValueError):
        pass
    return None


def parse_boxes(raw: Optional[str]) -> list[list[int]]:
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
                    boxes.append([int(v) for v in item])
                except (TypeError, ValueError):
                    continue
    return boxes


def boxes_to_metadata(boxes: list[list[int]]) -> list[dict]:
    result = []
    for box in boxes:
        if len(box) != 4:
            continue
        x1, y1, x2, y2 = (int(v) for v in box)
        if x2 - x1 <= 0 or y2 - y1 <= 0:
            continue
        result.append({"bbox": [x1, y1, x2, y2], "area": (x2 - x1) * (y2 - y1), "score": 1.0})
    return result
