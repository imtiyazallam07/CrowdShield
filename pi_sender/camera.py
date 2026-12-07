"""Raspberry Pi 4B CSI camera capture with OpenCV and synthetic mock fallbacks."""

from __future__ import annotations

import logging
import threading
import time
from typing import Optional

import cv2
import numpy as np

logger = logging.getLogger(__name__)


class CameraStream:
    """Thread-safe camera reader targeting Raspberry Pi CSI (Picamera2)."""

    def __init__(
        self,
        source: str = "auto",
        camera_index: int = 0,
        width: int = 640,
        height: int = 480,
        fps: int = 15,
        mock_mode: bool = False,
    ) -> None:
        self.source = source.lower()
        self.camera_index = camera_index
        self.width = width
        self.height = height
        self.fps = fps
        self.mock_mode = mock_mode

        self.active_backend: str = "uninitialized"
        self._picam2 = None
        self._cap = None
        self._lock = threading.Lock()
        self._frame_cond = threading.Condition(self._lock)
        self._frame_seq = 0
        self._latest_frame: Optional[np.ndarray] = None
        self._last_frame_ts: float = 0.0
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._mock_crowd_level = 8

    def start(self) -> None:
        if self._running:
            return

        if not self.mock_mode:
            if self.source in ("csi", "auto") and self._try_init_picamera2():
                self.active_backend = "picamera2-csi"
            elif self.source in ("opencv", "auto") and self._try_init_opencv():
                self.active_backend = "opencv"
            else:
                logger.warning(
                    "No physical camera detected; falling back to synthetic test frames."
                )
                self.active_backend = "synthetic"
        else:
            self.active_backend = "synthetic-mock"

        self._running = True
        self._thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._thread.start()
        logger.info("CameraStream started using backend: %s", self.active_backend)

    def _try_init_picamera2(self) -> bool:
        try:
            from picamera2 import Picamera2  # type: ignore

            picam2 = Picamera2()
            cam_config = picam2.create_video_configuration(
                main={"size": (self.width, self.height), "format": "RGB888"},
                controls={"FrameRate": float(self.fps)},
            )
            picam2.configure(cam_config)
            picam2.start()
            # Warm up sensor auto-exposure
            time.sleep(0.5)
            self._picam2 = picam2
            return True
        except Exception as exc:
            logger.info("Picamera2 CSI init skipped/failed: %s", exc)
            self._picam2 = None
            return False

    def _try_init_opencv(self) -> bool:
        try:
            cap = cv2.VideoCapture(self.camera_index)
            if not cap.isOpened():
                cap.release()
                return False
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
            cap.set(cv2.CAP_PROP_FPS, self.fps)
            ok, _ = cap.read()
            if not ok:
                cap.release()
                return False
            self._cap = cap
            return True
        except Exception as exc:
            logger.info("OpenCV VideoCapture init failed: %s", exc)
            self._cap = None
            return False

    def _capture_loop(self) -> None:
        period = 1.0 / max(1, self.fps)
        tick = 0
        while self._running:
            t0 = time.perf_counter()
            frame_bgr: Optional[np.ndarray] = None
            if self.active_backend == "picamera2-csi" and self._picam2 is not None:
                try:
                    rgb = self._picam2.capture_array()
                    frame_bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                except Exception as exc:
                    logger.error("CSI frame capture error: %s", exc)
            elif self.active_backend == "opencv" and self._cap is not None:
                ok, frame = self._cap.read()
                if ok:
                    frame_bgr = frame
            else:
                frame_bgr = self._generate_synthetic_frame(tick)
                tick += 1

            if frame_bgr is not None:
                with self._lock:
                    self._latest_frame = frame_bgr
                    self._last_frame_ts = time.time()
                    self._frame_seq += 1
                    self._frame_cond.notify_all()

            if self.active_backend != "picamera2-csi":
                elapsed = time.perf_counter() - t0
                remaining = period - elapsed
                if remaining > 0:
                    time.sleep(remaining)

    def _generate_synthetic_frame(self, tick: int) -> np.ndarray:
        """Generate a synthetic CCTV test frame when running in mock/no-camera mode."""
        frame = np.full((self.height, self.width, 3), 28, dtype=np.uint8)
        # Draw subtle floor grid
        for x in range(0, self.width, 40):
            cv2.line(frame, (x, 0), (x, self.height), (42, 46, 54), 1)
        for y in range(0, self.height, 40):
            cv2.line(frame, (0, y), (self.width, y), (42, 46, 54), 1)

        rng = np.random.default_rng(42)
        num_blobs = max(1, self._mock_crowd_level)
        for idx in range(num_blobs):
            cx = int((rng.integers(50, self.width - 50) + tick * ((idx % 5) - 2) * 3) % (self.width - 60) + 30)
            cy = int((rng.integers(60, self.height - 40) + tick * ((idx % 3) - 1) * 2) % (self.height - 60) + 30)
            cv2.circle(frame, (cx, cy - 10), 7, (210, 190, 175), -1)
            cv2.ellipse(frame, (cx, cy + 6), (11, 14), 0, 0, 360, (130, 145, 175), -1)

        cv2.putText(
            frame,
            f"SYNTHETIC TEST FEED ({self.width}x{self.height})",
            (14, 26),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (180, 210, 255),
            1,
            cv2.LINE_AA,
        )
        return frame

    def set_mock_crowd_level(self, count: int) -> None:
        self._mock_crowd_level = max(0, int(count))

    def get_frame(self) -> Optional[np.ndarray]:
        with self._lock:
            if self._latest_frame is None:
                return None
            return self._latest_frame.copy()

    def wait_for_frame(
        self, last_seq: int, timeout: float = 1.0
    ) -> tuple[int, Optional[np.ndarray]]:
        """Wait until a newer camera frame arrives or timeout expires."""
        with self._lock:
            if self._frame_seq == last_seq and self._running:
                self._frame_cond.wait(timeout=timeout)
            if self._frame_seq == last_seq or self._latest_frame is None:
                return self._frame_seq, None
            return self._frame_seq, self._latest_frame.copy()

    def get_frame_age_sec(self) -> float:
        with self._lock:
            if self._last_frame_ts == 0.0:
                return -1.0
            return round(time.time() - self._last_frame_ts, 2)

    def stop(self) -> None:
        self._running = False
        with self._lock:
            self._frame_cond.notify_all()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        if self._picam2 is not None:
            try:
                self._picam2.stop()
            except Exception:
                pass
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception:
                pass
