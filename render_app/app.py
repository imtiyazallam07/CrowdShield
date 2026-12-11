"""Render Cloud Backend & Frontend Server for the Stampede & Fire Alert System.

Receives live telemetry, alerts, and camera frames pushed from the Raspberry Pi 4B
and serves the CrowdShield (index.html) and Developer (dev.html) dashboards.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Deque, Dict, Optional

from flask import Flask, Response, jsonify, request, send_from_directory

BASE_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BASE_DIR / "frontend"
SHARED_SECRET = os.getenv("WEBHOOK_SECRET", os.getenv("RENDER_SECRET", "")).strip()


class RenderStateStore:
    """Thread-safe in-memory store for Raspberry Pi pushed telemetry and video frames."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._update_cond = threading.Condition(self._lock)
        self._update_seq = 0

        self._raw_lock = threading.Lock()
        self._raw_cond = threading.Condition(self._raw_lock)
        self._raw_seq = 0

        self._latest_raw_jpeg: Optional[bytes] = None
        self._latest_heatmap_jpeg: Optional[bytes] = None
        self._latest_status: Dict = self._initial_status()
        self._latest_config: Dict = {}
        self._history: Deque[Dict] = deque(maxlen=120)
        self._alerts: Deque[Dict] = deque(maxlen=100)
        self._last_alert_ts: Optional[str] = None
        self._last_ingest_ts: float = 0.0
        self._ingest_count: int = 0
        self._frame_count: int = 0

    @staticmethod
    def _initial_status() -> Dict:
        return {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "safety_score": 100.0,
            "risk_level": "LOW",
            "status": "WAITING",
            "waiting": True,
            "stampede_detected": False,
            "stampede_risk": False,
            "fire_alert": False,
            "smoke_suspected": False,
            "panic_sound_detected": False,
            "crowd_surge_detected": False,
            "crowd_surge_delta": 0.0,
            "crowd": {
                "estimated_count": 0.0,
                "rounded_count": 0,
                "peak_density": 0.0,
                "mean_density": 0.0,
                "inference_ms": 0.0,
                "model": "waiting-for-pi",
                "input_resolution": [320, 240],
            },
            "sensors": {
                "mq135_pin": 17,
                "mq135_raw_level": 1,
                "mq135_triggered": False,
                "mq135_confirmed": False,
                "mq135_active_duration_sec": 0.0,
                "hw484_pin": 23,
                "hw484_raw_level": 0,
                "hw484_triggered_now": False,
                "hw484_pulses_in_window": 0,
                "hw484_window_sec": 10.0,
                "hw484_panic_level": "CALM",
                "hw484_last_trigger_utc": None,
                "gpio_backend": "waiting-for-pi",
            },
            "score_breakdown": {
                "base_score": 100.0,
                "crowd_penalty": 0.0,
                "density_surge_penalty": 0.0,
                "sound_panic_penalty": 0.0,
                "fire_gas_penalty": 0.0,
            },
            "alerts": [],
            "recommended_action": "Waiting for Raspberry Pi 4B to push live readings.",
            "system": {
                "mock_mode": False,
                "uptime_sec": 0.0,
                "camera_backend": "waiting-for-pi",
                "gpio_backend": "waiting-for-pi",
                "tflite_runtime": "remote-pi",
            },
        }

    def ingest_telemetry(self, envelope: Dict) -> None:
        data = envelope.get("data") or envelope
        if isinstance(envelope.get("config"), dict):
            self._latest_config = envelope["config"]

        # Optional embedded frames (base64 JPEG)
        frame_b64 = envelope.get("frame_jpeg_b64")
        frame_mode = envelope.get("frame_mode", "heatmap")
        raw_b64 = envelope.get("raw_frame_jpeg_b64")
        heat_b64 = envelope.get("heatmap_frame_jpeg_b64")

        if isinstance(raw_b64, str) and raw_b64:
            self._set_frame("raw", base64.b64decode(raw_b64))
        if isinstance(heat_b64, str) and heat_b64:
            self._set_frame("heatmap", base64.b64decode(heat_b64))
        if isinstance(frame_b64, str) and frame_b64:
            self._set_frame(frame_mode, base64.b64decode(frame_b64))

        with self._lock:
            data = dict(data)
            data["waiting"] = False
            self._latest_status = data
            self._last_ingest_ts = time.time()
            self._ingest_count += 1

            crowd = data.get("crowd") or {}
            sensors = data.get("sensors") or {}
            self._history.append(
                {
                    "timestamp_utc": data.get("timestamp_utc"),
                    "safety_score": data.get("safety_score", 100.0),
                    "crowd_count": crowd.get("estimated_count", 0.0),
                    "status": data.get("status", "SAFE"),
                    "mq135_triggered": sensors.get("mq135_triggered", False),
                    "hw484_pulses": sensors.get("hw484_pulses_in_window", 0),
                }
            )

            ts = data.get("timestamp_utc")
            alerts = data.get("alerts") or []
            if alerts and ts != self._last_alert_ts:
                self._last_alert_ts = ts
                for alert in alerts:
                    self._alerts.appendleft(
                        {
                            "timestamp_utc": ts,
                            "safety_score": data.get("safety_score"),
                            "status": data.get("status"),
                            **alert,
                        }
                    )

            self._update_seq += 1
            self._update_cond.notify_all()

    def _set_frame(self, mode: str, jpg_bytes: bytes) -> None:
        if mode == "raw":
            with self._raw_lock:
                self._latest_raw_jpeg = jpg_bytes
                self._raw_seq += 1
                self._frame_count += 1
                self._raw_cond.notify_all()
        else:
            with self._lock:
                self._latest_heatmap_jpeg = jpg_bytes
                self._frame_count += 1
                self._update_seq += 1
                self._update_cond.notify_all()

    def ingest_raw_bytes(self, mode: str, jpg_bytes: bytes) -> None:
        self._set_frame("raw" if mode == "raw" else "heatmap", jpg_bytes)

    def get_status(self) -> Dict:
        with self._lock:
            return self._latest_status

    def get_history(self, limit: int = 60) -> list:
        with self._lock:
            items = list(self._history)
        return items[-max(1, min(limit, 120)) :]

    def get_alerts(self, limit: int = 25) -> list:
        with self._lock:
            items = list(self._alerts)
        return items[: max(1, min(limit, 100))]

    def get_jpeg(self, mode: str = "raw") -> Optional[bytes]:
        if mode == "raw":
            with self._raw_lock:
                if self._latest_raw_jpeg is not None:
                    return self._latest_raw_jpeg
        with self._lock:
            if self._latest_heatmap_jpeg is not None:
                return self._latest_heatmap_jpeg
        with self._raw_lock:
            return self._latest_raw_jpeg

    def wait_for_raw_frame(self, last_seq: int, timeout: float = 2.0) -> tuple[int, bool]:
        with self._raw_lock:
            if self._raw_seq == last_seq:
                self._raw_cond.wait(timeout=timeout)
            return self._raw_seq, (self._raw_seq != last_seq)

    def wait_for_update(self, last_seq: int, timeout: float = 15.0) -> tuple[int, bool]:
        with self._lock:
            if self._update_seq == last_seq:
                self._update_cond.wait(timeout=timeout)
            return self._update_seq, (self._update_seq != last_seq)

    def health(self) -> Dict:
        with self._lock:
            age = round(time.time() - self._last_ingest_ts, 2) if self._last_ingest_ts else None
            return {
                "ok": True,
                "service": "render-relay",
                "pi_connected": age is not None and age < 15.0,
                "last_pi_push_age_sec": age,
                "ingest_count": self._ingest_count,
                "frame_count": self._frame_count,
                "status": self._latest_status.get("status"),
            }


def _authorized(body_bytes: bytes) -> bool:
    if not SHARED_SECRET:
        return True
    token = request.headers.get("X-Pi-Token", "").strip()
    if token and hmac.compare_digest(token, SHARED_SECRET):
        return True
    sig = request.headers.get("X-Webhook-Signature", "").strip()
    expected = "sha256=" + hmac.new(
        SHARED_SECRET.encode("utf-8"), body_bytes, hashlib.sha256
    ).hexdigest()
    return bool(sig) and hmac.compare_digest(expected, sig)


store = RenderStateStore()
app = Flask(__name__, static_folder=None)


@app.after_request
def add_cors_headers(response: Response) -> Response:
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Pi-Token, X-Webhook-Signature"
    return response


# ---------------- Frontend Routes (CrowdShield + Dev UI) ----------------
@app.route("/", methods=["GET"])
def serve_index():
    return send_from_directory(FRONTEND_DIR, "index.html")


@app.route("/dev.html", methods=["GET"])
def serve_dev():
    return send_from_directory(FRONTEND_DIR, "dev.html")


@app.route("/<path:filename>", methods=["GET"])
def serve_static(filename: str):
    target = FRONTEND_DIR / filename
    if target.is_file():
        return send_from_directory(FRONTEND_DIR, filename)
    return jsonify({"error": "Not found"}), 404


# ---------------- Raspberry Pi Ingest Endpoints ----------------
@app.route("/api/ingest", methods=["POST", "OPTIONS"])
@app.route("/webhook", methods=["POST", "OPTIONS"])
def ingest_telemetry():
    if request.method == "OPTIONS":
        return ("", 204)
    body_bytes = request.get_data()
    if not _authorized(body_bytes):
        return jsonify({"error": "Unauthorized"}), 401
    try:
        envelope = json.loads(body_bytes.decode("utf-8"))
    except Exception as exc:
        return jsonify({"error": f"Invalid JSON: {exc}"}), 400
    store.ingest_telemetry(envelope)
    return jsonify({"ok": True})


@app.route("/api/ingest_frame", methods=["POST", "OPTIONS"])
def ingest_frame():
    if request.method == "OPTIONS":
        return ("", 204)
    body_bytes = request.get_data()
    if not _authorized(body_bytes):
        return jsonify({"error": "Unauthorized"}), 401
    if not body_bytes:
        return jsonify({"error": "Empty frame payload"}), 400
    mode = request.args.get("mode", default="raw")
    store.ingest_raw_bytes(mode, body_bytes)
    return jsonify({"ok": True, "bytes": len(body_bytes)})


# ---------------- Frontend Data & Video API Routes ----------------
@app.route("/api/receiver_info", methods=["GET"])
def receiver_info():
    return jsonify({"render_mode": True, "receiver_mode": False})


@app.route("/api/health", methods=["GET"])
def health():
    return jsonify(store.health())


@app.route("/api/status", methods=["GET"])
def api_status():
    return jsonify(store.get_status())


@app.route("/api/history", methods=["GET"])
def api_history():
    limit = request.args.get("limit", default=60, type=int)
    return jsonify({"history": store.get_history(limit)})


@app.route("/api/alerts", methods=["GET"])
def api_alerts():
    limit = request.args.get("limit", default=25, type=int)
    return jsonify({"alerts": store.get_alerts(limit)})


@app.route("/api/config", methods=["GET"])
def api_config():
    return jsonify(store._latest_config or {"mode": "render-cloud-relay"})


@app.route("/api/snapshot", methods=["GET"])
def api_snapshot():
    mode = request.args.get("mode", default="raw")
    jpg = store.get_jpeg(mode=mode)
    if jpg is None:
        return jsonify({"error": "Waiting for Raspberry Pi camera frame"}), 503
    return Response(jpg, mimetype="image/jpeg", headers={"Cache-Control": "no-store"})


@app.route("/api/stream", methods=["GET"])
def api_stream():
    def generate():
        last_seq = -1
        # Send immediate initial snapshot
        init_bundle = {
            "status_data": store.get_status(),
            "history": store.get_history(60),
            "alerts": store.get_alerts(25),
        }
        yield f"data: {json.dumps(init_bundle, separators=(',', ':'))}\n\n"

        while True:
            seq, changed = store.wait_for_update(last_seq, timeout=15.0)
            if changed:
                last_seq = seq
                bundle = {
                    "status_data": store.get_status(),
                    "history": store.get_history(60),
                    "alerts": store.get_alerts(25),
                }
                yield f"data: {json.dumps(bundle, separators=(',', ':'))}\n\n"
            else:
                yield ": keepalive\n\n"

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.route("/video_feed", methods=["GET"])
def video_feed():
    mode = request.args.get("mode", default="raw")

    def generate():
        last_seq = -1
        initial = store.get_jpeg(mode=mode)
        if initial is not None:
            yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + initial + b"\r\n"

        while True:
            if mode == "raw":
                seq, changed = store.wait_for_raw_frame(last_seq, timeout=5.0)
            else:
                seq, changed = store.wait_for_update(last_seq, timeout=5.0)
            if changed:
                last_seq = seq
                jpg = store.get_jpeg(mode=mode)
                if jpg is not None:
                    yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpg + b"\r\n"

    return Response(
        generate(),
        mimetype="multipart/x-mixed-replace; boundary=frame",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


if __name__ == "__main__":
    port = int(os.getenv("PORT", "10000"))
    app.run(host="0.0.0.0", port=port, threaded=True, use_reloader=False)
