"""Non-blocking Render Cloud Relay Client for Raspberry Pi 4B."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import queue
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Dict, Optional

logger = logging.getLogger(__name__)


class RenderClient:
    """Pushes telemetry + heatmap frames and raw video frames to Render.com."""

    def __init__(
        self,
        base_url: str,
        secret: str = "",
        timeout_sec: float = 4.0,
        telemetry_queue_max: int = 2,
        frame_queue_max: int = 1,
    ) -> None:
        self.base_url = (base_url or "").strip().rstrip("/")
        self.secret = secret or ""
        self.timeout_sec = timeout_sec

        self._telemetry_q: queue.Queue = queue.Queue(maxsize=max(1, telemetry_queue_max))
        self._frame_q: queue.Queue = queue.Queue(maxsize=max(1, frame_queue_max))
        self._running = False
        self._t_thread: Optional[threading.Thread] = None
        self._f_thread: Optional[threading.Thread] = None

        self.sent_telemetry = 0
        self.sent_frames = 0
        self.failed_count = 0
        self.last_error: Optional[str] = None
        self.last_sent_utc: Optional[str] = None

    def is_configured(self) -> bool:
        return (
            bool(self.base_url)
            and self.base_url.startswith(("http://", "https://"))
            and "YOUR-RENDER-APP" not in self.base_url
        )

    def start(self) -> None:
        if self._running:
            return
        if not self.is_configured():
            logger.warning(
                "Render URL is not configured yet (%s). Set render.url in config.json or pass --render-url.",
                self.base_url,
            )
            return
        self._running = True
        self._t_thread = threading.Thread(target=self._telemetry_loop, daemon=True)
        self._f_thread = threading.Thread(target=self._frame_loop, daemon=True)
        self._t_thread.start()
        self._f_thread.start()
        logger.info("RenderClient started -> pushing to %s", self.base_url)

    def _enqueue_drop_oldest(self, q: queue.Queue, item) -> None:
        while q.full():
            try:
                q.get_nowait()
            except queue.Empty:
                break
        try:
            q.put_nowait(item)
        except queue.Full:
            pass

    def push_telemetry(
        self,
        event_type: str,
        payload: Dict,
        heatmap_jpeg: Optional[bytes] = None,
        config_snapshot: Optional[Dict] = None,
    ) -> None:
        if not self._running:
            return
        envelope = {
            "event_type": event_type,
            "sent_utc": datetime.now(timezone.utc).isoformat(),
            "data": payload,
        }
        if heatmap_jpeg is not None:
            envelope["heatmap_frame_jpeg_b64"] = base64.b64encode(heatmap_jpeg).decode("ascii")
        if config_snapshot is not None:
            envelope["config"] = config_snapshot
        self._enqueue_drop_oldest(self._telemetry_q, envelope)

    def push_raw_frame(self, raw_jpeg: bytes) -> None:
        if not self._running or not raw_jpeg:
            return
        self._enqueue_drop_oldest(self._frame_q, raw_jpeg)

    def _post(self, path: str, body_bytes: bytes, content_type: str, extra_headers: Optional[Dict[str, str]] = None) -> bool:
        headers = {"Content-Type": content_type}
        if extra_headers:
            headers.update(extra_headers)
        if self.secret:
            sig = hmac.new(self.secret.encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()
            headers["X-Webhook-Signature"] = f"sha256={sig}"
            headers["X-Pi-Token"] = self.secret

        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=body_bytes,
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                if 200 <= resp.status < 300:
                    self.last_sent_utc = datetime.now(timezone.utc).isoformat()
                    self.last_error = None
                    return True
                self.failed_count += 1
                self.last_error = f"HTTP {resp.status} on {path}"
                return False
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            self.failed_count += 1
            self.last_error = f"{path}: {exc}"
            logger.debug("Render push error (%s): %s", path, exc)
            return False

    def _telemetry_loop(self) -> None:
        while self._running:
            try:
                envelope = self._telemetry_q.get(timeout=0.5)
            except queue.Empty:
                continue
            body = json.dumps(envelope, separators=(",", ":")).encode("utf-8")
            if self._post("/api/ingest", body, "application/json", {"X-Event-Type": envelope["event_type"]}):
                self.sent_telemetry += 1

    def _frame_loop(self) -> None:
        while self._running:
            try:
                jpg_bytes = self._frame_q.get(timeout=0.5)
            except queue.Empty:
                continue
            if self._post("/api/ingest_frame?mode=raw", jpg_bytes, "image/jpeg"):
                self.sent_frames += 1

    def stats(self) -> Dict:
        return {
            "render_url": self.base_url,
            "configured": self.is_configured(),
            "sent_telemetry": self.sent_telemetry,
            "sent_frames": self.sent_frames,
            "failed_count": self.failed_count,
            "last_sent_utc": self.last_sent_utc,
            "last_error": self.last_error,
        }

    def stop(self) -> None:
        self._running = False
        for t in (self._t_thread, self._f_thread):
            if t is not None:
                t.join(timeout=2.0)
