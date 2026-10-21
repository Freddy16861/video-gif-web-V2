"""Background removal via rembg, with one shared model session per model name."""
from __future__ import annotations

import io
import logging
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from threading import Lock
from typing import Callable, Optional

from PIL import Image

from ..config import DEFAULT_MODEL, MODEL_NAMES
from ..util import clamp
from .imaging import apply_alpha_adjust, apply_component_bbox, to_rgba

log = logging.getLogger(__name__)

_SESSIONS: dict[str, object] = {}
_SESSION_LOCK = Lock()


class BackgroundModelError(RuntimeError):
    """The matting model could not be loaded (e.g. download failed)."""


def normalize_model(name: Optional[str]) -> str:
    return name if name in MODEL_NAMES else DEFAULT_MODEL


def get_session(model_name: str):
    """Return the shared rembg session for `model_name`, loading it on first use."""
    model_name = normalize_model(model_name)
    with _SESSION_LOCK:
        session = _SESSIONS.get(model_name)
        if session is None:
            try:
                from rembg import new_session  # imported lazily: heavy, optional for tests

                log.info("Loading matting model %s", model_name)
                session = new_session(model_name)
            except Exception as exc:  # pylint: disable=broad-except
                log.exception("Failed to load model %s", model_name)
                raise BackgroundModelError(
                    f"抠图模型 {model_name} 加载失败（首次使用需要联网下载）：{exc}"
                ) from exc
            _SESSIONS[model_name] = session
        return session


def remove_background(image: Image.Image, model_name: str) -> Image.Image:
    from rembg import remove

    buffer = io.BytesIO()
    to_rgba(image).save(buffer, format="PNG")
    result = remove(buffer.getvalue(), session=get_session(model_name))
    return Image.open(io.BytesIO(result)).convert("RGBA")


def remove_background_parallel(
    frame_paths: list[Path],
    model_name: str,
    feather: float,
    grow: int,
    workers: int,
    selected_bbox: Optional[list[int]],
    progress_callback: Optional[Callable[[], None]] = None,
) -> None:
    """Matte every frame file in place."""
    frame_paths = list(frame_paths)
    if not frame_paths:
        return
    get_session(model_name)  # fail fast, and load once before spawning threads
    workers = clamp(workers, 1, os.cpu_count() or 1)

    def process(path: Path) -> None:
        with Image.open(path) as source:
            image = remove_background(source, model_name)
        image = apply_alpha_adjust(image, feather, grow)
        image = apply_component_bbox(image, selected_bbox)
        image.save(path)
        if progress_callback:
            progress_callback()

    if workers <= 1:
        for path in frame_paths:
            process(path)
        return
    with ThreadPoolExecutor(max_workers=workers) as executor:
        for future in as_completed([executor.submit(process, p) for p in frame_paths]):
            future.result()
