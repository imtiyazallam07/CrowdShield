"""Raspberry Pi 4B Edge AI & Sensor Runner pushing live data to Render.com."""

from __future__ import annotations

import argparse
import csv
import logging
import os
import signal
import sys
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Deque, Dict, Optional

import cv2
import numpy as np

import config
from camera import CameraStream
from crowd_detector import CSRNetDetector, CrowdInferenceResult
from render_client import RenderClient
from safety_engine import SafetyEngine, SafetyEvaluation
from sensors import SensorMonitor

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("pi-render-sender")


class PiRenderOrchestrator:
    """Captures CSI frames, runs TFLite & GPIO sensors, and pushes to Render."""

    def __init__(
        self,
        mock_mode: bool = False,
        render_url_override: Optional[str] = None,
    ) -> None:
        config.reload_config()
        self.mock_mode = mock_mode
        self.start_time = time.time()

        self.camera = CameraStream(
            source=config.CAMERA_SOURCE,
            camera_index=config.CAMERA_INDEX,
            width=config.CAMERA_CAPTURE_WIDTH,
            height=config.CAMERA_CAPTURE_HEIGHT,
            fps=config.CAMERA_FPS,
            mock_mode=mock_mode,
        )
        self.detector = CSRNetDetector(
            model_path=config.MODEL_PATH,
            input_width=config.INFERENCE_WIDTH,
            input_height=config.INFERENCE_HEIGHT,
            num_threads=config.TFLITE_NUM_THREADS,
        )
        self.sensors = SensorMonitor(mock_mode=mock_mode)
        self.safety_engine = SafetyEngine()
        self.render_client = RenderClient(
            base_url=render_url_override or config.RENDER_URL,
            secret=config.RENDER_SECRET,
            timeout_sec=config.RENDER_TIMEOUT_SEC,
            telemetry_queue_max=config.RENDER_TELEMETRY_QUEUE_MAX,
            frame_queue_max=config.RENDER_FRAME_QUEUE_MAX,
        )

        self._lock = threading.Lock()
        self._running = False
        self._raw_thread: Optional[threading.Thread] = None
        self._worker_thread: Optional[threading.Thread] = None

        self._latest_payload: Dict = {}
        self._last_status = "INITIALIZING"
        self._last_snapshot_ts = 0.0
        self._mock_crowd_override: Optional[float] = None
        self._history: Deque[Dict] = deque(maxlen=config.HISTORY_MAX_POINTS)

        config.LOG_DIR.mkdir(parents=True, exist_ok=True)
        if config.SAVE_ALERT_SNAPSHOTS:
            config.SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
        self._csv_path = config.LOG_DIR / "telemetry.csv"
        self._init_csv()

    def _init_csv(self) -> None:
        if not self._csv_path.exists():
            with open(self._csv_path, "w", newline="", encoding="utf-8") as fh:
                csv.writer(fh).writerow(
                    [
                        "timestamp_utc",
                        "safety_score",
                        "status",
                        "stampede_detected",
                        "fire_alert",
                        "crowd_count",
                        "peak_density",
                        "mq135_triggered",
                        "hw484_pulses",
                    ]
                )

    def start(self) -> None:
        self.camera.start()
        self.sensors.start()
        self.render_client.start()
        self._running = True
        self._raw_thread = threading.Thread(target=self._raw_stream_loop, daemon=True)
        self._raw_thread.start()
        self._worker_thread = threading.Thread(target=self._processing_loop, daemon=True)
        self._worker_thread.start()

    def _raw_stream_loop(self) -> None:
        """Pushes raw CSI frames at RENDER_RAW_STREAM_FPS without blocking 3s AI."""
        cam_seq = -1
        min_period = 1.0 / max(0.5, config.RENDER_RAW_STREAM_FPS)
        last_push_ts = 0.0

        while self._running:
            cam_seq, frame_bgr = self.camera.wait_for_frame(cam_seq, timeout=1.0)
            if frame_bgr is None or not config.RENDER_PUSH_RAW_FRAMES:
                continue

            now = time.time()
            if (now - last_push_ts) < min_period:
                continue
            last_push_ts = now

            ok, raw_buf = cv2.imencode(
                ".jpg", frame_bgr, [cv2.IMWRITE_JPEG_QUALITY, config.JPEG_QUALITY]
            )
            if ok:
                self.render_client.push_raw_frame(raw_buf.tobytes())

    def _processing_loop(self) -> None:
        public_cfg = config.get_public_config()
        while self._running:
            loop_start = time.time()
            frame_bgr = self.camera.get_frame()
            if frame_bgr is None:
                time.sleep(0.1)
                continue

            crowd_res = self.detector.predict(frame_bgr)
            sensor_snap = self.sensors.get_snapshot()
            eval_res = self.safety_engine.evaluate(
                crowd_res,
                sensor_snap,
                mock_crowd_override=self._mock_crowd_override,
            )

            self.sensors.update_actuators(eval_res.status)

            heatmap_bgr = self.detector.render_heatmap_overlay(frame_bgr, crowd_res.density_map)
            self._draw_hud(heatmap_bgr, crowd_res, eval_res)
            heat_ok, heat_buf = cv2.imencode(
                ".jpg", heatmap_bgr, [cv2.IMWRITE_JPEG_QUALITY, config.JPEG_QUALITY]
            )

            display_count = (
                float(self._mock_crowd_override)
                if self._mock_crowd_override is not None
                else round(crowd_res.head_count, 2)
            )

            payload = {
                "timestamp_utc": eval_res.timestamp_utc,
                "safety_score": eval_res.safety_score,
                "risk_level": eval_res.risk_level,
                "status": eval_res.status,
                "stampede_detected": eval_res.stampede_detected,
                "stampede_risk": eval_res.stampede_risk,
                "fire_alert": eval_res.fire_alert,
                "smoke_suspected": eval_res.smoke_suspected,
                "panic_sound_detected": eval_res.panic_sound_detected,
                "crowd_surge_detected": eval_res.crowd_surge_detected,
                "crowd_surge_delta": eval_res.crowd_surge_delta,
                "crowd": {
                    "estimated_count": display_count,
                    "rounded_count": int(round(display_count)),
                    "peak_density": round(crowd_res.peak_density, 4),
                    "mean_density": round(crowd_res.mean_density, 6),
                    "inference_ms": round(crowd_res.inference_ms, 1),
                    "model": config.MODEL_PATH.name,
                    "input_resolution": [config.INFERENCE_WIDTH, config.INFERENCE_HEIGHT],
                },
                "sensors": sensor_snap.to_dict(),
                "score_breakdown": eval_res.score_breakdown,
                "alerts": eval_res.alerts,
                "recommended_action": eval_res.recommended_action,
                "system": {
                    "mock_mode": self.mock_mode,
                    "uptime_sec": round(time.time() - self.start_time, 1),
                    "camera_backend": self.camera.active_backend,
                    "frame_age_sec": self.camera.get_frame_age_sec(),
                    "gpio_backend": sensor_snap.gpio_backend,
                    "tflite_runtime": self.detector.runtime_name,
                    "render": self.render_client.stats(),
                },
            }

            with self._lock:
                self._latest_payload = payload
                status_changed = eval_res.status != self._last_status
                self._last_status = eval_res.status
                self._history.append(payload)

            event_type = "alert" if (status_changed and eval_res.status != "SAFE") else "telemetry"
            self.render_client.push_telemetry(
                event_type=event_type,
                payload=payload,
                heatmap_jpeg=heat_buf.tobytes() if heat_ok else None,
                config_snapshot=public_cfg,
            )

            self._append_csv(payload, crowd_res, sensor_snap)
            if (
                config.SAVE_ALERT_SNAPSHOTS
                and eval_res.status in ("STAMPEDE_DETECTED", "FIRE_ALERT", "CRITICAL_EMERGENCY")
                and (time.time() - self._last_snapshot_ts) >= config.SNAPSHOT_COOLDOWN_SEC
                and heat_ok
            ):
                self._last_snapshot_ts = time.time()
                fname = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S") + f"_{eval_res.status}.jpg"
                (config.SNAPSHOT_DIR / fname).write_bytes(heat_buf.tobytes())

            logger.info(
                "Status=%s | Safety=%.1f | Crowd=%.1f | MQ135=%s | Sound=%s | RenderSent=%d",
                eval_res.status,
                eval_res.safety_score,
                display_count,
                "TRIG" if sensor_snap.mq135_triggered else "CLEAR",
                sensor_snap.hw484_panic_level,
                self.render_client.sent_telemetry,
            )

            elapsed = time.time() - loop_start
            time.sleep(max(0.05, config.INFERENCE_INTERVAL_SEC - elapsed))

    @staticmethod
    def _draw_hud(frame: np.ndarray, crowd: CrowdInferenceResult, eval_res: SafetyEvaluation) -> None:
        color = (
            (50, 205, 50)
            if eval_res.status == "SAFE"
            else (0, 180, 255)
            if eval_res.status == "WARNING"
            else (40, 40, 240)
        )
        cv2.rectangle(frame, (0, 0), (frame.shape[1], 34), (15, 18, 25), -1)
        hud_text = (
            f"{eval_res.status} | Safety: {eval_res.safety_score:.0f}/100 | "
            f"Crowd: {crowd.head_count:.1f}"
        )
        cv2.putText(frame, hud_text, (10, 23), cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2, cv2.LINE_AA)

    def _append_csv(self, payload: Dict, crowd: CrowdInferenceResult, snap) -> None:
        try:
            with open(self._csv_path, "a", newline="", encoding="utf-8") as fh:
                csv.writer(fh).writerow(
                    [
                        payload["timestamp_utc"],
                        payload["safety_score"],
                        payload["status"],
                        payload["stampede_detected"],
                        payload["fire_alert"],
                        payload["crowd"]["estimated_count"],
                        round(crowd.peak_density, 4),
                        snap.mq135_triggered,
                        snap.hw484_pulses_in_window,
                    ]
                )
        except Exception as exc:
            logger.debug("CSV log write skipped: %s", exc)

    def stop(self) -> None:
        self._running = False
        for t in (self._raw_thread, self._worker_thread):
            if t is not None:
                t.join(timeout=2.5)
        self.render_client.stop()
        self.camera.stop()
        self.sensors.stop()


def run_single_image(image_path: str) -> int:
    config.reload_config()
    img_file = Path(image_path)
    if not img_file.is_file():
        print(f"Error: Image file not found: {img_file}", file=sys.stderr)
        return 1
    frame_bgr = cv2.imread(str(img_file))
    if frame_bgr is None:
        print(f"Error: Unable to decode image file: {img_file}", file=sys.stderr)
        return 1

    detector = CSRNetDetector(
        model_path=config.MODEL_PATH,
        input_width=config.INFERENCE_WIDTH,
        input_height=config.INFERENCE_HEIGHT,
        num_threads=config.TFLITE_NUM_THREADS,
    )
    result = detector.predict(frame_bgr)
    orig_h, orig_w = frame_bgr.shape[:2]
    print(f"Image        : {img_file}")
    print(f"Original Size: {orig_w}x{orig_h}")
    print(f"Model Input  : {result.input_shape[1]}x{result.input_shape[0]} ({config.MODEL_PATH.name})")
    print(f"Head Count   : {result.head_count:.2f} (rounded: {result.rounded_count})")
    print(f"Peak Density : {result.peak_density:.4f}")
    print(f"Inference    : {result.inference_ms:.1f} ms")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Raspberry Pi 4B Edge AI & Sensor Runner -> Render.com Cloud Relay"
    )
    parser.add_argument("--config", metavar="FILE", help="Path to config.json.")
    parser.add_argument("--render-url", metavar="URL", help="Override render.url from config.json.")
    parser.add_argument("--img", metavar="FILE", help="Single-image headcount mode (no server/push).")
    parser.add_argument("--mock", action="store_true", help="Use synthetic camera & mock GPIO sensors.")
    args = parser.parse_args()

    if args.config:
        os.environ["STAMPEDE_CONFIG_FILE"] = str(Path(args.config).resolve())
    config.reload_config(args.config)

    if args.img:
        sys.exit(run_single_image(args.img))

    orch = PiRenderOrchestrator(mock_mode=args.mock, render_url_override=args.render_url)
    orch.start()

    def _shutdown(signum, frame):
        logger.info("Stopping Pi Render Sender (signal %s)...", signum)
        orch.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    while True:
        time.sleep(1.0)


if __name__ == "__main__":
    main()
