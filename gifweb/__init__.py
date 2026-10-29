"""Video / image to transparent GIF, WebP and APNG web tool."""
from __future__ import annotations

import logging
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler
from typing import Optional

from flask import Flask
from werkzeug.routing import BaseConverter

from .config import BASE_DIR, OUTPUT_MODE_USES, OUTPUT_MODES, VIDEO_ENGINE, Settings
from .services import device
from .maintenance import run_cleanup, start_cleanup_thread
from .presets import PresetStore
from .store import JobStore
from .util import JOB_ID_RE

__all__ = ["create_app", "Settings"]


class JobIdConverter(BaseConverter):
    regex = r"[0-9a-f]{32}"


@dataclass
class Services:
    settings: Settings
    store: JobStore
    presets: PresetStore
    executor: ThreadPoolExecutor


def _setup_logging(settings: Settings) -> None:
    root = logging.getLogger("gifweb")
    if root.handlers:
        return
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    file_handler = RotatingFileHandler(settings.log_dir / "app.log", maxBytes=2_000_000,
                                       backupCount=3, encoding="utf-8")
    file_handler.setFormatter(fmt)
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(file_handler)
    root.addHandler(console)


def _secret_key(settings: Settings) -> str:
    try:
        return settings.secret_file.read_text(encoding="utf-8").strip()
    except OSError:
        key = secrets.token_hex(32)
        settings.secret_file.write_text(key, encoding="utf-8")
        return key


def create_app(settings: Optional[Settings] = None, *, start_background: bool = True) -> Flask:
    settings = settings or Settings()
    settings.ensure_dirs()
    _setup_logging(settings)

    app = Flask(__name__, static_folder=str(BASE_DIR / "static"), template_folder=str(BASE_DIR / "templates"))
    app.url_map.converters["jobid"] = JobIdConverter
    app.config.update(SECRET_KEY=_secret_key(settings), MAX_CONTENT_LENGTH=settings.max_upload_mb * 1024 * 1024,
                      TEMPLATES_AUTO_RELOAD=True)

    store = JobStore(settings.state_dir)
    restored = store.load()
    services = Services(settings, store, PresetStore(settings.preset_file),
                        ThreadPoolExecutor(max_workers=max(1, settings.max_concurrent_jobs),
                                           thread_name_prefix="gifweb-job"))
    app.extensions["gifweb"] = services
    logging.getLogger(__name__).info("Started; restored %d job(s)", restored)

    app.context_processor(lambda: {"model_choices": device.model_choices(), "output_modes": OUTPUT_MODES,
                                   "output_mode_uses": OUTPUT_MODE_USES,
                                   "default_model": device.default_model(), "video_engine": VIDEO_ENGINE,
                                   "device": device.detect()["device"], "max_upload_mb": settings.max_upload_mb,
                                   "max_frames": settings.max_frames})

    @app.after_request
    def security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    from .routes import frames, jobs, pages, presets

    app.register_blueprint(pages.bp)
    app.register_blueprint(frames.bp)
    app.register_blueprint(presets.bp)
    app.register_blueprint(jobs.bp)

    if start_background:
        run_cleanup(store, settings)
        start_cleanup_thread(store, settings)
        # Probe the GPU now (it loads a small model) so the first page view does not wait for it.
        threading.Thread(target=device.detect, name="gifweb-device", daemon=True).start()
    return app
