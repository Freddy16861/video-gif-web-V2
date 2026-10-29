"""Runtime configuration. Every value can be overridden with a GIFWEB_* env var."""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".flv", ".wmv", ".webm", ".m4v", ".gif"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".tiff", ".bmp"}

# Tracks the subject across frames (SAM 2 + MatAnyone 2, needs PyTorch + an NVIDIA GPU).
VIDEO_ENGINE = "sam2-matanyone2"

# (value, label, help) shown in the UI; help is the plain-language "what is it, when to use it" line.
# Every value except VIDEO_ENGINE is a per-frame rembg model.
MODEL_CHOICES = [
    (VIDEO_ENGINE, "视频抠图（推荐）",
     "先认准你要的主体，再整段跟着它抠：每一帧都是同一个人或物，不会突然缺手缺腿，边缘也不闪。"
     "抠人效果最好，头发丝也能抠出来。需要 NVIDIA 显卡，第一次使用要下载约 1 GB 模型。"),
    ("birefnet-general-lite", "精细单帧抠图",
     "每一帧单独抠，适合单张图片、商品和物体照片。用在视频上，个别帧可能缺一块或认错主体，边缘可能闪。"
     "有显卡时很快，没有显卡时每帧要几秒。"),
    ("isnet-general-use", "快速单帧抠图",
     "最快，没有显卡也能用（每帧约半秒）。背景干净、主体清楚时够用；背景复杂时边缘会粗糙。"),
    ("isnet-anime", "动漫 / 插画",
     "专门抠动漫、卡通和插画角色，线条和色块的边缘更干净。真人拍摄的画面不要用它。逐帧抠，视频里可能闪。"),
]
MODEL_NAMES = {value for value, _label, _help in MODEL_CHOICES}
REMBG_MODELS = MODEL_NAMES - {VIDEO_ENGINE}

# output_mode -> (label, file extension)
OUTPUT_MODES = {
    "gif": ("GIF 动图（兼容性最好）", ".gif"),
    "webp": ("WebP 动图（透明背景、边缘平滑、体积小）", ".webp"),
    "apng": ("APNG 动图（透明背景、边缘平滑、无损）", ".png"),
    "png": ("PNG 序列（ZIP）", ".zip"),
}
# output_mode -> where the file can be used, shown under the format picker
OUTPUT_MODE_USES = {
    "gif": "PPT、微信 / QQ 表情、网页和大多数剪辑软件都能直接播放。背景透明，但每个像素只能全透明或不透明，边缘会有锯齿。",
    "webp": "适合网页和聊天发送，体积最小、边缘平滑。PPT 和大多数剪辑软件不能播放它的动画。",
    "apng": "适合网页和浏览器，无损、边缘平滑。PPT 和剪辑软件通常只显示第一帧，不会动。",
    "png": "适合剪辑软件（Premiere、达芬奇、Final Cut、剪映等）：解压后把第一张按“图像序列”导入，就是一段带透明通道的视频，边缘平滑、无损。",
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
