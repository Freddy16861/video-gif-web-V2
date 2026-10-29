"""Background removal via rembg, with one shared model session per model name."""
from __future__ import annotations

import gc
import logging
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from threading import Lock
from typing import Callable, Optional

from PIL import Image

from ..config import MODEL_NAMES, REMBG_MODELS, VIDEO_ENGINE
from ..i18n import msg, reason
from ..util import clamp
from . import device
from .imaging import apply_alpha_adjust, apply_component_bbox, to_rgba

log = logging.getLogger(__name__)

_SESSIONS: dict[str, object] = {}
_SESSION_LOCK = Lock()
# Concurrent runs on one GPU overflow its memory and run ~16x slower (measured on a 12 GB card:
# 0.3 s/frame alone vs 5 s/frame with two threads), so all GPU inference goes one at a time.
GPU_LOCK = Lock()
# onnxruntime keeps its CUDA memory pool at the high-water mark after a run (BiRefNet: ~6 GB on a
# 1600 px image), so the next video job spilled into shared memory and ran ~6x slower. Shrinking the
# pool after every run gives it back while the model itself stays loaded.
_SHRINK_ARENA = "memory.enable_memory_arena_shrinkage"


class BackgroundModelError(RuntimeError):
    """The matting model could not be loaded (e.g. download failed)."""


def normalize_model(name: Optional[str]) -> str:
    if name == VIDEO_ENGINE and not device.detect()["video_engine"]:
        return device.default_model()
    return name if name in MODEL_NAMES else device.default_model()


def rembg_model(name: Optional[str]) -> str:
    """The per-frame model to use for `name`; the video engine's single-image stand-in is BiRefNet."""
    name = normalize_model(name)
    return name if name in REMBG_MODELS else device.GPU_DEFAULT_MODEL


MAX_CACHED_SESSIONS = 2  # each GPU session can hold gigabytes; keep only the most recent models


def get_session(model_name: str):
    """Return the shared rembg session for `model_name`, loading it on first use."""
    model_name = rembg_model(model_name)
    with _SESSION_LOCK:
        session = _SESSIONS.pop(model_name, None)
        if session is None:
            try:
                from rembg import new_session  # imported lazily: heavy, optional for tests

                providers = device.providers()
                device.preload_for(providers)
                log.info("Loading matting model %s on %s", model_name, providers[0])
                session = new_session(model_name, providers=providers)
                # Older rembg versions silently fell back to U2Net for names they did not know;
                # never quietly run a different model than the one that was asked for.
                if session.name() != model_name:
                    raise RuntimeError(msg("err.rembg_mismatch", model=model_name, loaded=session.name()))
                if providers[0] == "CUDAExecutionProvider":
                    session.inner_session = _ShrinkingSession(session.inner_session)
            except Exception as exc:  # pylint: disable=broad-except
                log.exception("Failed to load model %s", model_name)
                raise BackgroundModelError(
                    msg("err.model_load", model=model_name, reason=reason(exc))
                ) from exc
        _SESSIONS[model_name] = session  # re-insert = most recently used
        while len(_SESSIONS) > MAX_CACHED_SESSIONS:
            oldest = next(iter(_SESSIONS))
            log.info("Releasing matting model %s", oldest)
            del _SESSIONS[oldest]
        return session


class _ShrinkingSession:
    """An onnxruntime session whose runs hand the GPU memory pool back afterwards."""

    def __init__(self, inner):
        import onnxruntime as ort

        self._inner = inner
        self._options = ort.RunOptions()
        self._options.add_run_config_entry(_SHRINK_ARENA, "gpu:0")

    def run(self, output_names, input_feed, run_options=None):
        return self._inner.run(output_names, input_feed, run_options or self._options)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def release_memory() -> None:
    """Free what a finished, failed or cancelled job left behind (frames, torch's cached GPU blocks).

    Loaded model weights stay, so the next job does not reload them.
    """
    gc.collect()
    torch = sys.modules.get("torch")
    if torch is not None and torch.cuda.is_available():
        torch.cuda.empty_cache()


def remove_background(image: Image.Image, model_name: str) -> Image.Image:
    from rembg import remove

    session = get_session(model_name)
    rgb = to_rgba(image).convert("RGB")
    if device.detect()["device"] == "cuda":
        with GPU_LOCK:
            result = remove(rgb, session=session)
    else:
        result = remove(rgb, session=session)
    return result.convert("RGBA")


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
        futures = [executor.submit(process, p) for p in frame_paths]
        try:
            for future in as_completed(futures):
                future.result()
        except BaseException:
            for future in futures:  # stop at the first error (or a cancelled job), not after every frame
                future.cancel()
            raise
