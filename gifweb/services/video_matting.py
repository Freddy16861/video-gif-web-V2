"""Video matting: SAM 2 locks onto the subject and tracks it, MatAnyone 2 draws the fine alpha edge.

Unlike the per-frame rembg path, both models carry memory from frame to frame, so the subject cannot
switch between frames and the edge does not flicker. SAM 2's mask also bounds MatAnyone's alpha:
pixels far outside the tracked subject are cleared and its solid interior is always kept.
"""
from __future__ import annotations

import logging
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import Callable, Optional

import numpy as np
from PIL import Image

from ..config import BASE_DIR, VIDEO_ENGINE
from ..i18n import msg

log = logging.getLogger(__name__)

SAM2_MODEL_ID = "facebook/sam2.1-hiera-base-plus"
MATANYONE_MODEL_ID = "PeiqingYang/MatAnyone2"
WARMUP_STEPS = 10  # MatAnyone re-reads the first frame this often before moving on, as upstream does
LARGEST_MASK_SHARE = 0.6  # a single click never picks a candidate mask covering more of the frame
# MatAnyone's memory grows with the pixel count: a 4288x2848 photo ran a 12 GB card out of memory.
# Larger frames are matted at this size and the alpha is scaled back up (SAM 2 resizes on its own).
MAX_MATTE_PIXELS = 1920 * 1080

# MatAnyone 2 is vendored (its upstream wheel does not build); see third_party/matanyone2/LICENSE.txt.
_VENDOR = BASE_DIR / "third_party"
if str(_VENDOR) not in sys.path:
    sys.path.insert(0, str(_VENDOR))

_MODELS: dict[str, object] = {}
_MODEL_LOCK = Lock()
_available: Optional[bool] = None


class VideoMattingError(RuntimeError):
    """The video matting models are missing or failed to load."""


@dataclass
class SubjectPrompt:
    """Where the subject is on the first frame, in frame pixel coordinates."""
    points: list = field(default_factory=list)  # [[x, y, label], ...]; label 1 = subject, 0 = background
    box: Optional[list] = None                  # [x1, y1, x2, y2]

    @property
    def empty(self) -> bool:
        return not self.points and not self.box


def available() -> bool:
    """True when torch sees a CUDA GPU and both model packages import. Cached."""
    global _available
    if _available is None:
        try:
            import torch
            import sam2  # noqa: F401
            import matanyone2  # noqa: F401

            _available = bool(torch.cuda.is_available())
        except Exception:  # pylint: disable=broad-except
            log.info("Video matting is unavailable", exc_info=True)
            _available = False
    return _available


def _models():
    """(SAM 2 video predictor, MatAnyone 2 network), loaded once (first use downloads ~1 GB)."""
    with _MODEL_LOCK:
        if not _MODELS:
            if not available():
                raise VideoMattingError(msg("err.video_needs_gpu"))
            try:
                from sam2.build_sam import build_sam2_video_predictor_hf
                from matanyone2 import MatAnyone2

                log.info("Loading %s and %s", SAM2_MODEL_ID, MATANYONE_MODEL_ID)
                _MODELS["sam2"] = build_sam2_video_predictor_hf(SAM2_MODEL_ID, device="cuda")
                _MODELS["matanyone"] = MatAnyone2.from_pretrained(MATANYONE_MODEL_ID).to("cuda").eval()
            except Exception as exc:  # pylint: disable=broad-except
                _MODELS.clear()
                log.exception("Failed to load video matting models")
                raise VideoMattingError(msg("err.video_model_load", reason=str(exc))) from exc
        return _MODELS["sam2"], _MODELS["matanyone"]


# ---------------------------------------------------------------- mask helpers
def _radius(shape: tuple[int, int], fraction: float, minimum: int) -> int:
    return max(minimum, int(round(min(shape) * fraction)))


def _disk(radius: int) -> np.ndarray:
    import cv2

    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1, 2 * radius + 1))


def bound_alpha(alpha: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Clamp a 0..1 alpha to the tracked mask: clear what is far outside it, fill its solid core.

    MatAnyone owns the edge band (hair, motion blur); SAM 2 owns which object it is.
    """
    import cv2

    mask_u8 = mask.astype(np.uint8)
    if not mask_u8.any():
        return np.zeros_like(alpha)
    outer = cv2.dilate(mask_u8, _disk(_radius(mask.shape, 0.03, 6)))
    outer = cv2.GaussianBlur(outer.astype(np.float32), (0, 0), _radius(mask.shape, 0.01, 2))
    core = cv2.erode(mask_u8, _disk(_radius(mask.shape, 0.02, 4))).astype(np.float32)
    return np.clip(np.maximum(alpha * outer, core), 0.0, 1.0)


def _auto_mask(rgb: np.ndarray) -> np.ndarray:
    """BiRefNet's guess at the subject, used when nobody clicked one. Takes the GPU lock itself."""
    from .background import remove_background

    guess = remove_background(Image.fromarray(rgb), VIDEO_ENGINE)
    return np.array(guess.getchannel("A")) > 127


def _prompt_mask(rgb: np.ndarray, prompt: SubjectPrompt, sam2) -> np.ndarray:
    """First-frame subject mask from the clicks / box (SAM 2 image mode)."""
    from sam2.sam2_image_predictor import SAM2ImagePredictor

    predictor = SAM2ImagePredictor(sam2)
    predictor.set_image(rgb)
    coords, labels = _point_arrays(prompt)
    single_click = coords is not None and len(coords) == 1 and not prompt.box
    masks, scores, _ = predictor.predict(point_coords=coords, point_labels=labels,
                                         box=np.array(prompt.box, dtype=np.float32) if prompt.box else None,
                                         multimask_output=single_click)
    masks = masks > 0
    if not single_click:
        return masks[int(np.argmax(scores))]
    # One click is ambiguous (a click on the neckline can mean "the skin"). Someone picking a subject
    # means the whole object, so take the largest candidate, unless it swallows most of the frame.
    for idx in np.argsort([-m.sum() for m in masks]):
        if masks[idx].mean() < LARGEST_MASK_SHARE:
            return masks[idx]
    return masks[int(np.argmax(scores))]


def _point_arrays(prompt: SubjectPrompt):
    if not prompt.points:
        return None, None
    coords = np.array([[p[0], p[1]] for p in prompt.points], dtype=np.float32)
    labels = np.array([int(p[2]) for p in prompt.points], dtype=np.int32)
    return coords, labels


# ---------------------------------------------------------------- inference
def _track(sam2, frames: list[np.ndarray], first_mask: np.ndarray,
           tick: Callable[[], None]) -> list[np.ndarray]:
    """SAM 2: follow the first-frame mask through every frame."""
    import torch

    with tempfile.TemporaryDirectory(prefix="sam2_") as tmp:
        for idx, rgb in enumerate(frames):  # the video predictor reads a folder of <index>.jpg
            Image.fromarray(rgb).save(Path(tmp) / f"{idx:05d}.jpg", quality=95)
        with torch.inference_mode(), torch.autocast("cuda", dtype=torch.bfloat16):
            state = sam2.init_state(tmp, offload_video_to_cpu=len(frames) > 200)
            sam2.add_new_mask(state, frame_idx=0, obj_id=1, mask=first_mask)
            masks: list[Optional[np.ndarray]] = [None] * len(frames)
            for frame_idx, _obj_ids, logits in sam2.propagate_in_video(state):
                masks[frame_idx] = (logits[0, 0] > 0).cpu().numpy()
                tick()
            sam2.reset_state(state)
    return [m if m is not None else np.zeros(frames[0].shape[:2], bool) for m in masks]


def _to_tensor(rgb: np.ndarray):
    import torch

    return torch.from_numpy(rgb).permute(2, 0, 1).float().div(255.0).to("cuda")


def _matte(network, frames: list[np.ndarray], first_mask: np.ndarray,
           tick: Callable[[], None]) -> list[np.ndarray]:
    """MatAnyone 2: alpha for every frame, seeded with the first-frame mask (as upstream's process_video)."""
    import cv2
    import torch
    from matanyone2 import InferenceCore

    height, width = first_mask.shape
    scale = min(1.0, (MAX_MATTE_PIXELS / (height * width)) ** 0.5)
    size = (max(1, round(width * scale)), max(1, round(height * scale)))

    def fit(rgb: np.ndarray) -> np.ndarray:
        return rgb if scale == 1.0 else cv2.resize(rgb, size, interpolation=cv2.INTER_AREA)

    seed = first_mask.astype(np.uint8) * 255
    seed = cv2.erode(cv2.dilate(seed, _disk(5)), _disk(5))  # close small gaps
    if scale < 1.0:
        seed = cv2.resize(seed, size, interpolation=cv2.INTER_NEAREST)
    processor = InferenceCore(network, device="cuda")
    alphas = []
    with torch.inference_mode():
        first = _to_tensor(fit(frames[0]))
        processor.step(first, torch.from_numpy(seed.astype(np.float32)).to("cuda"), objects=[1])
        for _ in range(WARMUP_STEPS):
            prob = processor.step(first, first_frame_pred=True)
        alphas.append(processor.output_prob_to_mask(prob).float().cpu().numpy())
        tick()
        for rgb in frames[1:]:
            prob = processor.step(_to_tensor(fit(rgb)))
            alphas.append(processor.output_prob_to_mask(prob).float().cpu().numpy())
            tick()
    if scale < 1.0:
        alphas = [cv2.resize(a, (width, height), interpolation=cv2.INTER_LINEAR) for a in alphas]
    return [np.clip(a, 0.0, 1.0) for a in alphas]


def _gpu_lock() -> Lock:
    from .background import GPU_LOCK  # late import: background -> device -> this module

    return GPU_LOCK


def _first_mask(rgb: np.ndarray, prompt: SubjectPrompt, sam2) -> np.ndarray:
    """Call with the GPU lock held only for the prompt path; the auto path takes the lock itself."""
    import torch

    with torch.inference_mode(), torch.autocast("cuda", dtype=torch.bfloat16):
        return _prompt_mask(rgb, prompt, sam2)


def matte_frames(frame_paths: list[Path], prompt: SubjectPrompt,
                 progress: Optional[Callable[[float], None]] = None) -> None:
    """Replace each frame file with an RGBA image whose alpha comes from SAM 2 + MatAnyone 2."""
    import torch

    frame_paths = list(frame_paths)
    if not frame_paths:
        return
    sam2, network = _models()
    frames = []
    for path in frame_paths:
        with Image.open(path) as img:
            frames.append(np.array(img.convert("RGB")))
    total = 2 * len(frames)
    done = 0

    def tick() -> None:
        nonlocal done
        done += 1
        if progress:
            progress(done / total)

    auto = _auto_mask(frames[0]) if prompt.empty else None
    with _gpu_lock():
        try:
            first_mask = auto if auto is not None else _first_mask(frames[0], prompt, sam2)
            if not first_mask.any():
                raise VideoMattingError(msg("err.video_no_subject"))
            masks = _track(sam2, frames, first_mask, tick)
            alphas = _matte(network, frames, masks[0], tick)
        finally:
            torch.cuda.empty_cache()

    for path, rgb, mask, alpha in zip(frame_paths, frames, masks, alphas):
        bounded = bound_alpha(alpha, mask)
        rgba = np.dstack([rgb, (bounded * 255.0 + 0.5).astype(np.uint8)])
        Image.fromarray(rgba, "RGBA").save(path)


def preview(image: Image.Image, prompt: SubjectPrompt) -> Image.Image:
    """What the first frame will look like: subject mask from the prompt, MatAnyone 2 edge."""
    import torch

    sam2, network = _models()
    rgb = np.array(image.convert("RGB"))
    auto = _auto_mask(rgb) if prompt.empty else None
    with _gpu_lock():
        try:
            mask = auto if auto is not None else _first_mask(rgb, prompt, sam2)
            alpha = _matte(network, [rgb], mask, lambda: None)[0] if mask.any() else np.zeros(mask.shape)
        finally:
            torch.cuda.empty_cache()
    bounded = bound_alpha(alpha, mask)
    return Image.fromarray(np.dstack([rgb, (bounded * 255.0 + 0.5).astype(np.uint8)]), "RGBA")
