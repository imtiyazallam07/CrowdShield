"""Service and Render connectivity status LED controller on BCM GPIO 25.

States:
- Service stopped               -> LED OFF
- Service running, Offline      -> LED Blinking
- Service running, Online       -> LED Constant ON
"""

from __future__ import annotations

import logging
import threading
from typing import Optional

import config

logger = logging.getLogger(__name__)


class StatusLedController:
    """Drives the physical status LED reflecting service + Render connectivity state."""

    def __init__(
        self,
        pin: Optional[int] = None,
        blink_interval_sec: Optional[float] = None,
        mock_mode: bool = False,
    ) -> None:
        self.pin = config.STATUS_LED_PIN if pin is None else int(pin)
        raw_blink = (
            config.STATUS_LED_BLINK_SEC
            if blink_interval_sec is None
            else float(blink_interval_sec)
        )
        self.blink_interval_sec = max(0.1, raw_blink)
        self.mock_mode = mock_mode
        self.gpio_backend = "mock" if mock_mode else "uninitialized"

        self._dev = None
        self._rpi_gpio = None
        self._lock = threading.Lock()
        self._wake_event = threading.Event()
        self._running = False
        self._online = False
        self._led_on = False
        self._thread: Optional[threading.Thread] = None

    @property
    def current_led_on(self) -> bool:
        with self._lock:
            return self._led_on

    @property
    def mode(self) -> str:
        with self._lock:
            if not self._running:
                return "off"
            return "on" if self._online else "blinking"

    def start(self) -> None:
        if self._running:
            return
        if self.pin <= 0:
            logger.info("StatusLedController disabled (status_led_pin=%d).", self.pin)
            return

        if not self.mock_mode:
            if not self._try_init_gpiozero() and not self._try_init_rpi_gpio():
                logger.warning(
                    "StatusLedController could not claim GPIO %d; status LED disabled.",
                    self.pin,
                )
                return

        with self._lock:
            self._running = True
            self._online = False
            self._led_on = True
        self._wake_event.clear()
        self._write_hw(True)

        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        logger.info(
            "StatusLedController started on GPIO %d (backend=%s, state=blinking)",
            self.pin,
            self.gpio_backend,
        )

    def _try_init_gpiozero(self) -> bool:
        try:
            from gpiozero import LED  # type: ignore

            self._dev = LED(self.pin, initial_value=False)
            self.gpio_backend = "gpiozero"
            return True
        except Exception as exc:
            logger.info("StatusLedController gpiozero init failed: %s", exc)
            self._dev = None
            return False

    def _try_init_rpi_gpio(self) -> bool:
        try:
            import RPi.GPIO as GPIO  # type: ignore

            GPIO.setmode(GPIO.BCM)
            GPIO.setwarnings(False)
            GPIO.setup(self.pin, GPIO.OUT, initial=GPIO.LOW)
            self._rpi_gpio = GPIO
            self.gpio_backend = "RPi.GPIO"
            return True
        except Exception as exc:
            logger.info("StatusLedController RPi.GPIO init failed: %s", exc)
            self._rpi_gpio = None
            return False

    def set_online(self, online: bool) -> None:
        """Update Render connectivity status (True=Constant ON, False=Blinking)."""
        target = bool(online)
        changed = False
        with self._lock:
            if self._online != target:
                self._online = target
                changed = True
                if target:
                    self._led_on = True
            running = self._running

        if running and changed:
            if target:
                self._write_hw(True)
            self._wake_event.set()
            logger.debug(
                "Status LED state -> %s (GPIO %d)",
                "ON (online)" if target else "BLINKING (offline)",
                self.pin,
            )

    def _write_hw(self, on: bool) -> None:
        if self.mock_mode:
            return
        try:
            if self.gpio_backend == "gpiozero" and self._dev is not None:
                if on:
                    self._dev.on()
                else:
                    self._dev.off()
            elif self.gpio_backend == "RPi.GPIO" and self._rpi_gpio is not None:
                self._rpi_gpio.output(
                    self.pin,
                    self._rpi_gpio.HIGH if on else self._rpi_gpio.LOW,
                )
        except Exception as exc:
            logger.debug("Status LED write failed on GPIO %d: %s", self.pin, exc)

    def _run_loop(self) -> None:
        while True:
            with self._lock:
                running = self._running
                online = self._online
                current = self._led_on

            if not running:
                break

            if online:
                if not current:
                    with self._lock:
                        self._led_on = True
                    self._write_hw(True)
                self._wake_event.wait(timeout=1.0)
                self._wake_event.clear()
                continue

            # Offline while service is running -> toggle LED at blink interval
            woke = self._wake_event.wait(timeout=self.blink_interval_sec)
            self._wake_event.clear()
            if woke:
                continue

            with self._lock:
                if not self._running or self._online:
                    continue
                next_state = not self._led_on
                self._led_on = next_state
            self._write_hw(next_state)

    def stop(self) -> None:
        with self._lock:
            self._running = False
            self._online = False
            self._led_on = False
        self._wake_event.set()

        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

        self._write_hw(False)

        if self._dev is not None:
            try:
                self._dev.off()
                self._dev.close()
            except Exception:
                pass
            self._dev = None

        if self._rpi_gpio is not None:
            try:
                self._rpi_gpio.output(self.pin, self._rpi_gpio.LOW)
                self._rpi_gpio.cleanup(self.pin)
            except Exception:
                pass
            self._rpi_gpio = None
