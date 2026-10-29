"""Saved parameter presets."""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from ..i18n import msg, reason, tr
from . import svc

bp = Blueprint("presets", __name__)


@bp.get("/api/presets")
def list_presets():
    return jsonify(svc().presets.list())


@bp.post("/api/presets")
def save_preset():
    body = request.get_json(silent=True) or {}
    try:
        saved = svc().presets.save(body.get("name", ""), body.get("values") or {})
    except ValueError as exc:
        return jsonify({"error": tr(reason(exc))}), 400
    return jsonify({"name": body["name"].strip(), "values": saved})


@bp.delete("/api/presets")
def delete_preset():
    name = request.args.get("name", "")
    if not svc().presets.delete(name):
        return jsonify({"error": tr(msg("err.preset_missing"))}), 404
    return jsonify({"ok": True})
