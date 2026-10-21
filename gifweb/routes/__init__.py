"""HTTP routes."""
from __future__ import annotations

from flask import current_app


def svc():
    """The Services bundle (settings, job store, presets, executor) for the current app."""
    return current_app.extensions["gifweb"]
