"""User presets: named bundles of form values saved to data/presets.json."""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from threading import Lock

from .i18n import msg

log = logging.getLogger(__name__)

# Only these form fields may be stored, so a preset can never smuggle in arbitrary data.
ALLOWED_FIELDS = {
    "fps", "width", "start", "duration", "threshold", "colors", "feather", "grow", "model", "output_mode", "workers",
    "crop_left", "crop_right", "crop_top", "crop_bottom", "remove_bg", "pingpong", "optimize",
    "legacy_flow", "smooth",
}
NAME_RE = re.compile(r"^[^\x00-\x1f]{1,40}$")
MAX_PRESETS = 50


class PresetStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = Lock()

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def list(self) -> dict:
        with self._lock:
            return self._read()

    def save(self, name: str, values: dict) -> dict:
        name = (name or "").strip()
        if not NAME_RE.match(name):
            raise ValueError(msg("err.preset_name"))
        clean = {}
        for key, value in (values or {}).items():
            if key in ALLOWED_FIELDS and isinstance(value, (str, int, float, bool)):
                clean[key] = value
        with self._lock:
            data = self._read()
            if name not in data and len(data) >= MAX_PRESETS:
                raise ValueError(msg("err.preset_limit", max=MAX_PRESETS))
            data[name] = clean
            self._write(data)
        return clean

    def delete(self, name: str) -> bool:
        with self._lock:
            data = self._read()
            if name not in data:
                return False
            del data[name]
            self._write(data)
            return True
