"""Runtime configuration. Every value can be overridden with a GIFWEB_* env var."""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".flv", ".wmv", ".webm", ".m4v", ".gif"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".tiff", ".bmp"}

# (value, label) pairs shown in the UI. Values are also the whitelist for rembg.
MODEL_CHOICES = [
    ("birefnet-general-lite", "BiRefNet 轻量（推荐，发丝更细）"),
    ("birefnet-general", "BiRefNet 通用（最精细，较慢）"),
    ("birefnet-portrait", "BiRefNet 人像"),
    ("bria-rmbg", "BRIA RMBG"),
    ("isnet-general-use", "ISNet 通用"),
    ("isnet-anime", "ISNet 二次元"),
    ("u2net", "U2Net 通用（旧版）"),
    ("u2net_human_seg", "U2Net 人像（旧版）"),
    ("u2netp", "U2Net 极速（质量较低）"),
]
MODEL_NAMES = {value for value, _ in MODEL_CHOICES}
DEFAULT_MODEL = "birefnet-general-lite"

# output_mode -> (label, file extension)
OUTPUT_MODES = {
    "gif": ("GIF 动图（兼容性最好）", ".gif"),
    "webp": ("WebP 动图（半透明、体积小）", ".webp"),
    "apng": ("APNG 动图（半透明、无损）", ".png"),
    "png": ("PNG 序列（ZIP）", ".zip"),
}


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass
class Settings:
    base_dir: Path = BASE_DIR
    upload_dir: Path = field(default_factory=lambda: BASE_DIR / "uploads")
    output_dir: Path = field(default_factory=lambda: BASE_DIR / "outputs")
    data_dir: Path = field(default_factory=lambda: BASE_DIR / "data")
    log_dir: Path = field(default_factory=lambda: BASE_DIR / "logs")

    host: str = os.environ.get("GIFWEB_HOST", "127.0.0.1")
    port: int = _env_int("GIFWEB_PORT", 5057)

    max_upload_mb: int = _env_int("GIFWEB_MAX_UPLOAD_MB", 500)
    max_frames: int = _env_int("GIFWEB_MAX_FRAMES", 600)
    max_width: int = _env_int("GIFWEB_MAX_WIDTH", 4096)
    max_concurrent_jobs: int = _env_int("GIFWEB_MAX_JOBS", 2)
    job_ttl_hours: int = _env_int("GIFWEB_JOB_TTL_HOURS", 24)
    cleanup_interval_minutes: int = _env_int("GIFWEB_CLEANUP_MINUTES", 30)

    @property
    def state_dir(self) -> Path:
        return self.data_dir / "jobs"

    @property
    def preview_dir(self) -> Path:
        return self.upload_dir / "_preview"

    @property
    def preset_file(self) -> Path:
        return self.data_dir / "presets.json"

    @property
    def secret_file(self) -> Path:
        return self.data_dir / "secret.key"

    def ensure_dirs(self) -> None:
        for directory in (self.upload_dir, self.output_dir, self.data_dir,
                          self.state_dir, self.preview_dir, self.log_dir):
            directory.mkdir(parents=True, exist_ok=True)


def find_ffmpeg() -> str:
    """Locate ffmpeg: GIFWEB_FFMPEG / FFMPEG_BIN env, PATH, then imageio-ffmpeg's bundled binary."""
    for env_name in ("GIFWEB_FFMPEG", "FFMPEG_BIN"):
        candidate = os.environ.get(env_name)
        if candidate and Path(candidate).exists():
            return candidate
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # pragma: no cover - depends on environment
        raise RuntimeError(
            "找不到 ffmpeg：请安装 ffmpeg 并加入 PATH，或设置环境变量 GIFWEB_FFMPEG，"
            "或执行 pip install imageio-ffmpeg"
        )
