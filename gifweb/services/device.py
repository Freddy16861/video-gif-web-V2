"""Pick the compute device for background removal (CUDA GPU when it really works, else CPU)."""
from __future__ import annotations

import logging
import os
from threading import Lock

from ..config import MODEL_CHOICES, VIDEO_ENGINE
from . import video_matting

log = logging.getLogger(__name__)

CUDA = ["CUDAExecutionProvider", "CPUExecutionProvider"]
CPU = ["CPUExecutionProvider"]

# Best model per device. On a GPU the video engine (SAM 2 + MatAnyone 2) tracks the subject and beats
# any per-frame model; without PyTorch it falls back to BiRefNet. BiRefNet takes seconds per frame on
# CPU, so without a GPU the default is the much faster ISNet.
GPU_DEFAULT_MODEL = "birefnet-general-lite"
CPU_DEFAULT_MODEL = "isnet-general-use"

_lock = Lock()
_info: dict | None = None


def _preload_cuda_libs() -> None:
    """Make onnxruntime find the CUDA / cuDNN DLLs shipped as pip packages (no-op if absent)."""
    try:
        import onnxruntime as ort

        if hasattr(ort, "preload_dlls"):
            ort.preload_dlls()
    except Exception:  # pylint: disable=broad-except
        log.debug("preload_dlls failed", exc_info=True)


def _probe_cuda() -> bool:
    """True only if a CUDA session can really be created (listing the provider is not enough)."""
    try:
        import onnxruntime as ort

        if "CUDAExecutionProvider" not in ort.get_available_providers():
            return False
        _preload_cuda_libs()
        from rembg import new_session

        session = new_session("u2netp", providers=CUDA)
        return session.inner_session.get_providers()[0] == "CUDAExecutionProvider"
    except Exception:  # pylint: disable=broad-except
        log.info("CUDA is not usable, falling back to CPU", exc_info=True)
        return False


def detect(force: bool = False) -> dict:
    """{'device', 'providers', 'video_engine': bool, 'default_model'}. Cached after the first call.

    GIFWEB_DEVICE=cpu|cuda|auto (default auto) overrides the probe.
    """
    global _info
    with _lock:
        if _info is not None and not force:
            return _info
        mode = os.environ.get("GIFWEB_DEVICE", "auto").strip().lower()
        use_cuda = False if mode == "cpu" else (True if mode == "cuda" and _probe_cuda() else (mode == "auto" and _probe_cuda()))
        video = use_cuda and video_matting.available()
        _info = {
            "device": "cuda" if use_cuda else "cpu",
            "providers": list(CUDA if use_cuda else CPU),
            "video_engine": video,
            "default_model": VIDEO_ENGINE if video else (GPU_DEFAULT_MODEL if use_cuda else CPU_DEFAULT_MODEL),
        }
        log.info("Compute device: %s (video engine %s)", _info["device"], "on" if video else "off")
        return _info


def providers() -> list[str]:
    return detect()["providers"]


def default_model() -> str:
    return detect()["default_model"]


def model_choices() -> list[tuple[str, str, str]]:
    """MODEL_CHOICES without the video engine when this machine cannot run it."""
    if detect()["video_engine"]:
        return list(MODEL_CHOICES)
    return [choice for choice in MODEL_CHOICES if choice[0] != VIDEO_ENGINE]


def preload_for(session_providers: list[str]) -> None:
    if session_providers and session_providers[0] == "CUDAExecutionProvider":
        _preload_cuda_libs()
