"""Real-time feed status and manual reconnect routes (issue #156)."""

from typing import Any

from flask import Blueprint, jsonify, request


def create_feed_blueprint(*, manager: Any) -> Blueprint:
    bp = Blueprint("feed", __name__)

    @bp.get("/api/feed/status")
    def api_feed_status() -> Any:
        status = manager.status()
        return jsonify(feeds=status,
                       any_stale=any(f["stale"] for f in status.values()),
                       any_connected=any(f["connected"] for f in status.values()))

    @bp.post("/api/feed/reconnect")
    def api_feed_reconnect() -> Any:
        data = request.get_json(silent=True) or {}
        name = data.get("provider")
        if name is not None:
            if not manager.reconnect(str(name)):
                return jsonify(error="Unknown feed"), 404
        else:
            manager.reconnect()
        return jsonify(reconnecting=True, feeds=manager.status())

    return bp

