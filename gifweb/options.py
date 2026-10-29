"""Typed job options and the form parser shared by the job and preview endpoints."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from typing import Mapping, Optional

from .config import OUTPUT_MODES, Settings
from .i18n import msg
from .services.background import normalize_model
from .util import clamp, parse_bbox, parse_non_negative_int, parse_points, str_to_bool


@dataclass
class JobOptions:
    fps: int = 12
    width: Optional[int] = None
    start: float = 0.0     # seconds into the video
    duration: float = 0.0  # seconds to use; 0 = until the end
    threshold: int = 128
    feather: float = 0.0
    grow: int = 0
    colors: int = 255
    workers: int = 2
    crop_left: int = 0
    crop_top: int = 0
    crop_right: int = 0
    crop_bottom: int = 0
    model: str = ""  # empty = the default model for this machine (see services.device)
    remove_bg: bool = False
    pingpong: bool = False
    optimize: bool = False
    output_mode: str = "gif"
    selected_bbox: Optional[list] = None
    subject_points: list = field(default_factory=list)  # [[x, y, label], ...] clicked on the preview
    legacy_flow: bool = False
    smooth: float = 0.0  # temporal alpha smoothing strength, 0..1

    @property
    def crop_offset(self) -> tuple[int, int]:
        """Where the cropped preview's (0, 0) sits on the uncropped frame the matting runs on."""
        return self.crop_left, self.crop_top

    def frame_bbox(self) -> Optional[list]:
        """selected_bbox (picked on the cropped preview) in uncropped frame coordinates."""
        if not self.selected_bbox:
            return None
        dx, dy = self.crop_offset
        x1, y1, x2, y2 = self.selected_bbox
        return [x1 + dx, y1 + dy, x2 + dx, y2 + dy]

    def frame_points(self) -> list:
        dx, dy = self.crop_offset
        return [[x + dx, y + dy, label] for x, y, label in self.subject_points]

    @property
    def crop_margins(self) -> dict:
        return {"left": self.crop_left, "top": self.crop_top,
                "right": self.crop_right, "bottom": self.crop_bottom}

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping) -> "JobOptions":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


def _int(form: Mapping, name: str, default: int) -> int:
    raw = form.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return int(float(str(raw).strip()))
    except ValueError as exc:
        raise ValueError(msg("err.invalid_number", name=name)) from exc


def _float(form: Mapping, name: str, default: float) -> float:
    raw = form.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return float(str(raw).strip())
    except ValueError as exc:
        raise ValueError(msg("err.invalid_number", name=name)) from exc


def parse_options(form: Mapping, settings: Settings, default_workers: int = 2,
                  file_type: str = "video") -> JobOptions:
    """Validate and clamp user-supplied form values. Raises ValueError with a message for the UI."""
    width = _int(form, "width", 0) or None
    if width is not None:
        width = clamp(width, 16, settings.max_width)

    output_mode = form.get("output_mode", "gif")
    if output_mode not in OUTPUT_MODES:
        output_mode = "gif"
    if file_type == "image":
        output_mode = "png"

    return JobOptions(
        fps=clamp(_int(form, "fps", 12), 1, 60),
        width=width,
        start=clamp(_float(form, "start", 0.0), 0.0, 86400.0),
        duration=clamp(_float(form, "duration", 0.0), 0.0, 3600.0),
        threshold=clamp(_int(form, "threshold", 128), 0, 255),
        feather=clamp(_float(form, "feather", 0.0), 0.0, 10.0),
        grow=clamp(_int(form, "grow", 0), -10, 10),
        colors=clamp(_int(form, "colors", 255), 16, 255),
        workers=clamp(_int(form, "workers", default_workers), 1, 16),
        crop_left=parse_non_negative_int(form.get("crop_left")),
        crop_top=parse_non_negative_int(form.get("crop_top")),
        crop_right=parse_non_negative_int(form.get("crop_right")),
        crop_bottom=parse_non_negative_int(form.get("crop_bottom")),
        model=normalize_model(form.get("model")),
        remove_bg=str_to_bool(form.get("remove_bg")),
        pingpong=str_to_bool(form.get("pingpong")),
        optimize=str_to_bool(form.get("optimize")),
        output_mode=output_mode,
        selected_bbox=parse_bbox(form.get("component_bbox")),
        subject_points=parse_points(form.get("subject_points")),
        legacy_flow=str_to_bool(form.get("legacy_flow")),
        smooth=clamp(_float(form, "smooth", 0.0), 0.0, 1.0),
    )
