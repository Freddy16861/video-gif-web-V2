"""User-facing server messages in the UI languages (English default, Simplified Chinese).

Messages are stored as {"key": ..., "vars": {...}} (plain JSON, so job files keep them) and only
turned into text when a response is built, in the language the browser picked (the gifweb-lang
cookie the page sets). A job's progress line therefore follows a language switch on the next poll.
Plain strings (raw library errors) pass through untranslated. Logs are always English.
"""
from __future__ import annotations

from typing import Any

LANG_COOKIE = "gifweb-lang"
DEFAULT_LANG = "en"

MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        # job progress
        "job.queued": "Queued",
        "job.preparing": "Preparing source frames",
        "job.smoothing": "Smoothing over time",
        "job.cropping": "Cropping",
        "job.ready": "Ready, please review",
        "job.cancelled": "Cancelled",
        "job.cancelling": "Cancelling…",
        "job.failed": "Failed",
        "job.loading_video_model": "Loading the video matting model",
        "job.video_tracking": "Video matting: tracking subject {percent}%",
        "job.video_refining": "Video matting: refining edges {percent}%",
        "job.matting_progress": "Matting {done}/{total}",
        "job.loading_model": "Loading the matting model",
        "job.skip_matting": "Skipping background removal",
        "job.exporting": "Exporting",
        "job.done": "Done, ready to download",
        "job.finalizing": "Creating the final file",
        "job.finalize_failed": "Could not create the file, please try again",
        "job.generated": "File created, ready to download",
        "job.interrupted": "Service restarted, job interrupted",
        # errors
        "err.failed": "Processing failed: {reason}",
        "err.restarted": "The service restarted while processing. Please upload again.",
        "err.no_file": "Please choose a file first",
        "err.unsupported": "Unsupported file format",
        "err.too_large": "The file is over the {limit} MB limit",
        "err.preview_failed": "Preview failed: {reason}",
        "err.job_missing": "This job does not exist or has expired",
        "err.job_busy": "The job is still processing and cannot be deleted yet",
        "err.not_cancellable": "The job has finished or is writing its file and cannot be cancelled",
        "err.file_missing": "The file does not exist or has expired",
        "err.frames_not_ready": "Frames are not ready yet",
        "err.no_frames": "There are no frames to export",
        "err.frame_files_missing": "Frame files are missing",
        "err.job_dir_missing": "The job is missing its folder: {key}",
        "err.invalid_value": "{label} is not valid",
        "err.invalid_number": "Parameter {name} is not a valid number",
        "err.invalid_int": "Not a valid whole number: {value}",
        "err.preset_name": "Preset names must be 1–40 characters",
        "err.preset_limit": "You can save at most {max} presets",
        "err.preset_missing": "This preset does not exist",
        "err.ffmpeg_invalid": "Cannot read this file: it may be damaged or not a supported video / image format.",
        "err.ffmpeg_moov": "Cannot read this file: the video was not saved completely (its header is missing). Export it again and retry.",
        "err.ffmpeg_missing_file": "The file to process was not found. Please upload it again.",
        "err.ffmpeg_no_stream": "The file contains no usable video picture.",
        "err.ffmpeg_generic": "Video processing failed; details are in logs/app.log.",
        "err.ffmpeg_no_frames": "No frames could be extracted from the video. Check that the file is not damaged.",
        "err.video_needs_gpu": "Video matting needs an NVIDIA GPU and PyTorch (see the install steps in the README)",
        "err.video_model_load": "Could not load the video matting models (the first use downloads about 1 GB): {reason}",
        "err.video_no_subject": "No subject found in the first frame. Click the subject you want to keep in the preview",
        "err.rembg_mismatch": "The installed rembg does not support {model} (it loaded {loaded} instead). Please upgrade rembg",
        "err.model_load": "Could not load the matting model {model} (the first use downloads it): {reason}",
        "label.threshold": "Transparency threshold",
        "label.colors": "Color count",
    },
    "zh-CN": {
        "job.queued": "排队中",
        "job.preparing": "正在准备源帧",
        "job.smoothing": "时序平滑中",
        "job.cropping": "正在裁剪",
        "job.ready": "已就绪，请预览",
        "job.cancelled": "已取消",
        "job.cancelling": "正在取消…",
        "job.failed": "处理失败",
        "job.loading_video_model": "正在加载视频抠图模型",
        "job.video_tracking": "视频抠图：追踪主体 {percent}%",
        "job.video_refining": "视频抠图：细化边缘 {percent}%",
        "job.matting_progress": "抠图 {done}/{total}",
        "job.loading_model": "正在加载抠图模型并抠图",
        "job.skip_matting": "跳过抠图",
        "job.exporting": "正在导出",
        "job.done": "完成，可以下载了",
        "job.finalizing": "正在生成最终文件",
        "job.finalize_failed": "生成失败，请重试",
        "job.generated": "已生成，可以下载了",
        "job.interrupted": "服务重启，任务已中断",
        "err.failed": "处理失败：{reason}",
        "err.restarted": "服务在处理过程中重启，请重新上传。",
        "err.no_file": "请先选择文件",
        "err.unsupported": "不支持的文件格式",
        "err.too_large": "文件超过 {limit} MB 上限",
        "err.preview_failed": "预览失败：{reason}",
        "err.job_missing": "任务不存在或已过期",
        "err.job_busy": "任务仍在处理，暂时不能删除",
        "err.not_cancellable": "任务已结束或正在写出文件，无法取消",
        "err.file_missing": "文件不存在或已过期",
        "err.frames_not_ready": "帧尚未准备好",
        "err.no_frames": "没有可导出的帧",
        "err.frame_files_missing": "帧文件丢失",
        "err.job_dir_missing": "任务缺少目录：{key}",
        "err.invalid_value": "{label}无效",
        "err.invalid_number": "参数 {name} 不是有效数字",
        "err.invalid_int": "无效的整数：{value}",
        "err.preset_name": "预设名称需为 1-40 个字符",
        "err.preset_limit": "预设最多保存 {max} 个",
        "err.preset_missing": "预设不存在",
        "err.ffmpeg_invalid": "无法读取这个文件：文件可能已损坏，或不是受支持的视频 / 图片格式。",
        "err.ffmpeg_moov": "无法读取这个文件：视频没有完整保存（缺少文件头），请重新导出后再试。",
        "err.ffmpeg_missing_file": "找不到要处理的文件，请重新上传。",
        "err.ffmpeg_no_stream": "文件里没有可用的视频画面。",
        "err.ffmpeg_generic": "视频处理失败，详细原因已记录在 logs/app.log。",
        "err.ffmpeg_no_frames": "没有从视频中解出任何帧，请确认文件是否损坏",
        "err.video_needs_gpu": "视频抠图需要 NVIDIA 显卡和 PyTorch（见 README 安装步骤）",
        "err.video_model_load": "视频抠图模型加载失败（首次使用需要联网下载约 1 GB）：{reason}",
        "err.video_no_subject": "第一帧没有找到主体，请在预览里点一下要保留的主体",
        "err.rembg_mismatch": "当前安装的 rembg 不支持 {model}（实际加载了 {loaded}），请升级 rembg",
        "err.model_load": "抠图模型 {model} 加载失败（首次使用需要联网下载）：{reason}",
        "label.threshold": "透明阈值",
        "label.colors": "颜色数",
    },
}


def msg(key: str, **values: Any) -> dict:
    """A translatable message; store it, raise it (as the exception's argument) or send it."""
    return {"key": key, "vars": values}


def is_msg(value: Any) -> bool:
    return isinstance(value, dict) and "key" in value


def reason(exc: BaseException) -> Any:
    """The message an exception was raised with: a msg() dict, or its plain text."""
    first = exc.args[0] if exc.args else None
    return first if is_msg(first) else str(exc)


def request_lang() -> str:
    try:
        from flask import has_request_context, request
    except ImportError:  # pragma: no cover
        return DEFAULT_LANG
    if not has_request_context():
        return DEFAULT_LANG
    lang = request.cookies.get(LANG_COOKIE, DEFAULT_LANG)
    return lang if lang in MESSAGES else DEFAULT_LANG


def tr(value: Any, lang: str | None = None) -> Any:
    """Render a msg() (nested ones too) as text; anything else is returned unchanged."""
    if not is_msg(value):
        return value
    lang = lang or request_lang()
    template = MESSAGES[lang].get(value["key"]) or MESSAGES[DEFAULT_LANG].get(value["key"], value["key"])
    values = {k: tr(v, lang) for k, v in (value.get("vars") or {}).items()}
    try:
        return template.format(**values)
    except (KeyError, IndexError):
        return template
