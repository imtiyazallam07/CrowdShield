"""Non-blocking Render Cloud Relay Client with HTTP Keep-Alive & offline retry."""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import logging
import queue
import ssl
import threading
from datetime import datetime, timezone
from typing import Callable, Dict, Optional
from urllib.parse import urlparse

logger = logging.getLogger(__name__)


class RenderClient:
    """Pushes telemetry + heatmap frames and raw video frames to Render.com.

    Uses persistent per-thread HTTP/HTTPS Keep-Alive connections so raw frame
    uploads do not repeat TCP+TLS handshakes on every frame.
    """

    def __init__(
        self,
        base_url: str,
        secret: str = "",
        timeout_sec: float = 10.0,
        telemetry_queue_max: int = 2,
        frame_queue_max: int = 1,
        retry_interval_sec: float = 3.0,
        on_status_change: Optional[Callable[[bool], None]] = None,
    ) -> None:
        self.base_url = (base_url or "").strip().rstrip("/")
        self.secret = secret or ""
        self.timeout_sec = timeout_sec
        self.retry_interval_sec = retry_interval_sec

        parsed = urlparse(self.base_url)
        self._scheme = parsed.scheme.lower()
        self._host = parsed.hostname or ""
        self._port = parsed.port or (443 if self._scheme == "https" else 80)
        self._base_path = parsed.path.rstrip("/")
        self._ssl_ctx = ssl.create_default_context() if self._scheme == "https" else None

        self._telemetry_q: queue.Queue = queue.Queue(maxsize=max(1, telemetry_queue_max))
        self._frame_q: queue.Queue = queue.Queue(maxsize=max(1, frame_queue_max))
        self._running = False
        self._stop_event = threading.Event()
        self._online: Optional[bool] = None
        self._on_status_change = on_status_change
        self._t_thread: Optional[threading.Thread] = None
        self._f_thread: Optional[threading.Thread] = None
        self._thread_local = threading.local()

        self.sent_telemetry = 0
        self.sent_frames = 0
        self.failed_count = 0
        self.last_error: Optional[str] = None
        self.last_sent_utc: Optional[str] = None

    def is_configured(self) -> bool:
        return (
            bool(self.base_url)
            and self._scheme in ("http", "https")
            and bool(self._host)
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
        self._stop_event.clear()
        self._running = True
        self._t_thread = threading.Thread(target=self._telemetry_loop, daemon=True)
        self._f_thread = threading.Thread(target=self._frame_loop, daemon=True)
        self._t_thread.start()
        self._f_thread.start()
        logger.info("RenderClient started (keep-alive) -> target %s", self.base_url)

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

    def _notify_status(self, online: bool) -> None:
        if self._on_status_change is not None:
            try:
                self._on_status_change(online)
            except Exception as exc:
                logger.debug("Status change callback error: %s", exc)

    def _mark_online(self) -> None:
        if self._online is not True:
            self._online = True
            self._notify_status(True)
            logger.info("Connected to Render server at %s", self.base_url)

    def _mark_offline(self, reason: str) -> None:
        if self._online is not False:
            self._online = False
            self._notify_status(False)
            logger.warning(
                "No internet / Render unreachable (%s). Waiting for connection...",
                reason,
            )

    def _get_conn(self) -> http.client.HTTPConnection:
        conn = getattr(self._thread_local, "conn", None)
        if conn is None:
            if self._scheme == "https":
                conn = http.client.HTTPSConnection(
                    self._host,
                    self._port,
                    timeout=self.timeout_sec,
                    context=self._ssl_ctx,
                )
            else:
                conn = http.client.HTTPConnection(
                    self._host,
                    self._port,
                    timeout=self.timeout_sec,
                )
            self._thread_local.conn = conn
        return conn

    def _reset_conn(self) -> None:
        conn = getattr(self._thread_local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
            self._thread_local.conn = None

    def _post(
        self,
        path: str,
        body_bytes: bytes,
        content_type: str,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> bool:
        headers = {
            "Content-Type": content_type,
            "Connection": "keep-alive",
            "Content-Length": str(len(body_bytes)),
        }
        if extra_headers:
            headers.update(extra_headers)
        if self.secret:
            sig = hmac.new(self.secret.encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()
            headers["X-Webhook-Signature"] = f"sha256={sig}"
            headers["X-Pi-Token"] = self.secret

        full_path = f"{self._base_path}{path}"
        for attempt in range(2):
            conn = self._get_conn()
            try:
                conn.request("POST", full_path, body=body_bytes, headers=headers)
                resp = conn.getresponse()
                resp.read()  # Drain body so keep-alive socket stays reusable
                if 200 <= resp.status < 300:
                    self.last_sent_utc = datetime.now(timezone.utc).isoformat()
                    self.last_error = None
                    self._mark_online()
                    logger.debug("Render POST %s -> HTTP %d (%d B)", path, resp.status, len(body_bytes))
                    return True
                self.failed_count += 1
                self.last_error = f"HTTP {resp.status} on {path}"
                self._mark_offline(self.last_error)
                return False
            except (http.client.RemoteDisconnected, BrokenPipeError, ConnectionResetError) as exc:
                self._reset_conn()
                if attempt == 0:
                    continue
                self.failed_count += 1
                self.last_error = f"{path}: {exc}"
                self._mark_offline(str(exc))
                return False
            except (http.client.HTTPException, TimeoutError, OSError) as exc:
                self._reset_conn()
                self.failed_count += 1
                self.last_error = f"{path}: {exc}"
                self._mark_offline(str(exc))
                return False

        return False

    def _telemetry_loop(self) -> None:
        try:
            while self._running:
                try:
                    envelope = self._telemetry_q.get(timeout=0.5)
                except queue.Empty:
                    continue

                while self._running:
                    while not self._telemetry_q.empty():
                        try:
                            envelope = self._telemetry_q.get_nowait()
                        except queue.Empty:
                            break

                    body = json.dumps(envelope, separators=(",", ":")).encode("utf-8")
                    if self._post(
                        "/api/ingest",
                        body,
                        "application/json",
                        {"X-Event-Type": envelope["event_type"]},
                    ):
                        self.sent_telemetry += 1
                        break

                    if self._stop_event.wait(self.retry_interval_sec):
                        break
        finally:
            self._reset_conn()

    def _frame_loop(self) -> None:
        try:
            while self._running:
                try:
                    jpg_bytes = self._frame_q.get(timeout=0.5)
                except queue.Empty:
                    continue

                if self._online is False:
                    self._stop_event.wait(0.5)
                    continue

                if self._post("/api/ingest_frame?mode=raw", jpg_bytes, "image/jpeg"):
                    self.sent_frames += 1
        finally:
            self._reset_conn()

    def stats(self) -> Dict:
        return {
            "render_url": self.base_url,
            "configured": self.is_configured(),
            "online": bool(self._online),
            "sent_telemetry": self.sent_telemetry,
            "sent_frames": self.sent_frames,
            "failed_count": self.failed_count,
            "last_sent_utc": self.last_sent_utc,
            "last_error": self.last_error,
        }

    def stop(self) -> None:
        self._running = False
        self._stop_event.set()
        for t in (self._t_thread, self._f_thread):
            if t is not None:
                t.join(timeout=2.0)
