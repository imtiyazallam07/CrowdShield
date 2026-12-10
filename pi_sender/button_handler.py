"""Tactile switch handler on GPIO 24 for shutdown, service restart, reboot, and verbose mode.

Actions:
- 1-time press                     -> Shutdown Raspberry Pi (`systemctl poweroff`)
- 5-time press                     -> Restart service (`systemctl restart stampede-render.service`)
- Long press (3s .. < 10s, release)-> Restart device (`systemctl reboot`)
- Long press (>= 10 seconds)       -> Toggle Verbose mode (DEBUG logging <-> INFO)
"""

from __future__ import annotations

import logging
import subprocess
import threading
import time
from typing import Callable, Optional

import config

logger = logging.getLogger(__name__)


class ButtonActionStateMachine:
    """Debounced multi-tap and dual-threshold long-press recognizer."""

    def __init__(
        self,
        debounce_sec: float = 0.05,
        long_press_sec: float = 3.0,
        verbose_press_sec: float = 10.0,
        multi_tap_window_sec: float = 1.5,
        restart_taps: int = 5,
    ) -> None:
        self.debounce_sec = debounce_sec
        self.long_press_sec = long_press_sec
        self.verbose_press_sec = verbose_press_sec
        self.multi_tap_window_sec = multi_tap_window_sec
        self.restart_taps = restart_taps

        self._raw_state = False
        self._raw_changed_at: Optional[float] = None
        self._debounced_pressed = False

        self._press_start: Optional[float] = None
        self._verbose_fired = False
        self._tap_count = 0
        self._last_tap_at: Optional[float] = None

    def step(self, raw_pressed: bool, now: float) -> Optional[str]:
        """Advance state machine by one sample; returns action name or None."""
        if raw_pressed != self._raw_state:
            self._raw_state = raw_pressed
            self._raw_changed_at = now

        if (
            self._raw_changed_at is not None
            and (now - self._raw_changed_at) >= self.debounce_sec
            and self._raw_state != self._debounced_pressed
        ):
            self._debounced_pressed = self._raw_state
            if self._debounced_pressed:
                self._press_start = now
                self._verbose_fired = False
                logger.info("Tactile switch pressed (GPIO %d)", config.BUTTON_PIN)
            else:
                press_start = self._press_start
                self._press_start = None
                if self._verbose_fired:
                    self._verbose_fired = False
                elif press_start is not None:
                    hold_sec = now - press_start
                    if hold_sec >= self.long_press_sec:
                        self._tap_count = 0
                        self._last_tap_at = None
                        logger.info("Tactile switch released after %.2fs -> reboot", hold_sec)
                        return "reboot"
                    self._tap_count += 1
                    self._last_tap_at = now
                    logger.info(
                        "Tactile switch tap #%d (held %.2fs)",
                        self._tap_count,
                        hold_sec,
                    )
                    if self._tap_count >= self.restart_taps:
                        self._tap_count = 0
                        self._last_tap_at = None
                        return "restart_service"

        # Fire 10s verbose toggle immediately while held down
        if (
            self._debounced_pressed
            and not self._verbose_fired
            and self._press_start is not None
            and (now - self._press_start) >= self.verbose_press_sec
        ):
            self._verbose_fired = True
            self._tap_count = 0
            self._last_tap_at = None
            return "toggle_verbose"

        # Check multi-tap settle timeout when idle
        if (
            not self._debounced_pressed
            and self._tap_count > 0
            and self._last_tap_at is not None
            and (now - self._last_tap_at) >= self.multi_tap_window_sec
        ):
            taps = self._tap_count
            self._tap_count = 0
            self._last_tap_at = None
            if taps == 1:
                return "shutdown"
            logger.info(
                "Ignored %d tactile button tap(s) (1=shutdown, %d=restart service).",
                taps,
                self.restart_taps,
            )

        return None


class ButtonController:
    """Monitors the Raspberry Pi tactile switch on GPIO 24."""

    def __init__(
        self,
        mock_mode: bool = False,
        on_action: Optional[Callable[[str], None]] = None,
        on_toggle_verbose: Optional[Callable[[], bool]] = None,
    ) -> None:
        self.mock_mode = mock_mode
        self.on_action = on_action
        self.on_toggle_verbose = on_toggle_verbose
        self.gpio_backend = "mock" if mock_mode else "uninitialized"

        self._dev = None
        self._rpi_gpio = None
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._sm = ButtonActionStateMachine(
            debounce_sec=config.BUTTON_DEBOUNCE_SEC,
            long_press_sec=config.BUTTON_LONG_PRESS_SEC,
            verbose_press_sec=config.BUTTON_VERBOSE_PRESS_SEC,
            multi_tap_window_sec=config.BUTTON_MULTI_TAP_WINDOW_SEC,
            restart_taps=config.BUTTON_RESTART_TAPS,
        )

    def start(self) -> None:
        if self._running:
            return
        if not self.mock_mode:
            if not self._try_init_gpiozero() and not self._try_init_rpi_gpio():
                logger.warning(
                    "ButtonController could not claim GPIO %d; button listener disabled.",
                    config.BUTTON_PIN,
                )
                return

        self._running = True
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()
        logger.info(
            "ButtonController listening on GPIO %d (backend=%s, active_low=%s)",
            config.BUTTON_PIN,
            self.gpio_backend,
            config.BUTTON_ACTIVE_LOW,
        )

    def _try_init_gpiozero(self) -> bool:
        try:
            from gpiozero import DigitalInputDevice  # type: ignore

            self._dev = DigitalInputDevice(
                config.BUTTON_PIN, pull_up=config.BUTTON_ACTIVE_LOW
            )
            self.gpio_backend = "gpiozero"
            return True
        except Exception as exc:
            logger.info("ButtonController gpiozero init failed: %s", exc)
            self._dev = None
            return False

    def _try_init_rpi_gpio(self) -> bool:
        try:
            import RPi.GPIO as GPIO  # type: ignore

            GPIO.setmode(GPIO.BCM)
            GPIO.setwarnings(False)
            GPIO.setup(
                config.BUTTON_PIN,
                GPIO.IN,
                pull_up_down=GPIO.PUD_UP if config.BUTTON_ACTIVE_LOW else GPIO.PUD_DOWN,
            )
            self._rpi_gpio = GPIO
            self.gpio_backend = "RPi.GPIO"
            return True
        except Exception as exc:
            logger.info("ButtonController RPi.GPIO init failed: %s", exc)
            self._rpi_gpio = None
            return False

    def _is_pressed(self) -> bool:
        if self.mock_mode:
            return False
        if self.gpio_backend == "gpiozero" and self._dev is not None:
            raw = int(bool(self._dev.pin.state))
        elif self.gpio_backend == "RPi.GPIO" and self._rpi_gpio is not None:
            raw = int(self._rpi_gpio.input(config.BUTTON_PIN))
        else:
            return False
        return (raw == 0) if config.BUTTON_ACTIVE_LOW else (raw == 1)

    def _poll_loop(self) -> None:
        while self._running:
            action = self._sm.step(self._is_pressed(), time.monotonic())
            if action is not None:
                self._execute_action(action)
            time.sleep(0.01)

    def _execute_action(self, action: str) -> None:
        if self.on_action is not None:
            self.on_action(action)
            return

        if action == "toggle_verbose":
            if self.on_toggle_verbose is not None:
                new_state = self.on_toggle_verbose()
                logger.warning(
                    "Tactile switch (10s long press): Verbose mode %s.",
                    "ENABLED (DEBUG)" if new_state else "DISABLED (INFO)",
                )
            return

        if self.mock_mode:
            logger.info("[MOCK] Button triggered action: %s", action)
            return

        if action == "shutdown":
            logger.warning("Tactile switch (1x press): Shutting down Raspberry Pi...")
            cmd = ["sudo", "-n", "/usr/bin/systemctl", "poweroff"]
        elif action == "restart_service":
            logger.warning(
                "Tactile switch (5x press): Restarting %s...",
                config.BUTTON_SERVICE_NAME,
            )
            cmd = ["sudo", "-n", "/usr/bin/systemctl", "restart", config.BUTTON_SERVICE_NAME]
        elif action == "reboot":
            logger.warning("Tactile switch (3s long press): Rebooting Raspberry Pi...")
            cmd = ["sudo", "-n", "/usr/bin/systemctl", "reboot"]
        else:
            return

        try:
            subprocess.Popen(cmd)
        except Exception as exc:
            logger.error("Failed to run %s: %s", cmd, exc)

    def stop(self) -> None:
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        if self._dev is not None:
            try:
                self._dev.close()
            except Exception:
                pass
