"""Digital GPIO sensor monitoring for MQ-135 (Gas/Smoke) & HW-484 v0.2 (Sound/Panic)."""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import Deque, Optional

import config

logger = logging.getLogger(__name__)


@dataclass
class SensorSnapshot:
    """Thread-safe snapshot of digital sensor states."""

    mq135_pin: int
    mq135_raw_level: int
    mq135_triggered: bool
    mq135_confirmed: bool
    mq135_active_duration_sec: float

    hw484_pin: int
    hw484_raw_level: int
    hw484_triggered_now: bool
    hw484_pulses_in_window: int
    hw484_window_sec: float
    hw484_panic_level: str  # "CALM", "ELEVATED", "PANIC"
    hw484_last_trigger_utc: Optional[str]

    gpio_backend: str

    def to_dict(self) -> dict:
        return asdict(self)


class SensorMonitor:
    """Polls MQ-135 & HW-484 v0.2 digital output pins on Raspberry Pi 4B."""

    def __init__(
        self,
        mock_mode: bool = False,
        enable_actuators: bool = config.ENABLE_OUTPUT_ACTUATORS,
    ) -> None:
        self.mock_mode = mock_mode
        self.enable_actuators = enable_actuators
        self.gpio_backend = "mock" if mock_mode else "uninitialized"

        self._mq135_dev = None
        self._hw484_dev = None
        self._buzzer_dev = None
        self._alert_led_dev = None
        self._safe_led_dev = None
        self._rpi_gpio = None

        self._lock = threading.Lock()
        self._running = False
        self._thread: Optional[threading.Thread] = None

        # Debounce / pulse tracking state
        self._mq135_active_since: Optional[float] = None
        self._hw484_prev_triggered: bool = False
        self._hw484_pulse_times: Deque[float] = deque()
        self._hw484_last_trigger_utc: Optional[str] = None

        # Mock states (used when --mock is enabled)
        self._mock_mq135_triggered = False
        self._mock_hw484_triggered = False
        self._mock_hw484_pulses = 0

        self._latest_snapshot = self._build_initial_snapshot()

    def _build_initial_snapshot(self) -> SensorSnapshot:
        return SensorSnapshot(
            mq135_pin=config.MQ135_DO_PIN,
            mq135_raw_level=1 if config.MQ135_ACTIVE_LOW else 0,
            mq135_triggered=False,
            mq135_confirmed=False,
            mq135_active_duration_sec=0.0,
            hw484_pin=config.HW484_DO_PIN,
            hw484_raw_level=1 if config.HW484_ACTIVE_LOW else 0,
            hw484_triggered_now=False,
            hw484_pulses_in_window=0,
            hw484_window_sec=config.HW484_WINDOW_SEC,
            hw484_panic_level="CALM",
            hw484_last_trigger_utc=None,
            gpio_backend=self.gpio_backend,
        )

    def start(self) -> None:
        if self._running:
            return

        if not self.mock_mode:
            if not self._try_init_gpiozero():
                if not self._try_init_rpi_gpio():
                    logger.warning(
                        "Neither gpiozero nor RPi.GPIO hardware access succeeded; "
                        "switching sensors to mock mode."
                    )
                    self.mock_mode = True
                    self.gpio_backend = "mock-fallback"

        self._running = True
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()
        logger.info("SensorMonitor started (backend=%s)", self.gpio_backend)

    def _try_init_gpiozero(self) -> bool:
        try:
            from gpiozero import DigitalInputDevice, LED, Buzzer  # type: ignore

            # Enable internal pull-up when active LOW, pull-down when active HIGH
            self._mq135_dev = DigitalInputDevice(
                config.MQ135_DO_PIN, pull_up=config.MQ135_ACTIVE_LOW
            )
            self._hw484_dev = DigitalInputDevice(
                config.HW484_DO_PIN, pull_up=config.HW484_ACTIVE_LOW
            )

            if self.enable_actuators:
                self._buzzer_dev = Buzzer(config.BUZZER_PIN)
                self._alert_led_dev = LED(config.ALERT_LED_PIN)
                if config.SAFE_LED_PIN > 0 and config.SAFE_LED_PIN != config.STATUS_LED_PIN:
                    self._safe_led_dev = LED(config.SAFE_LED_PIN)

            self.gpio_backend = "gpiozero"
            return True
        except Exception as exc:
            logger.info("gpiozero init failed: %s", exc)
            for dev in (self._mq135_dev, self._hw484_dev, self._buzzer_dev, self._alert_led_dev, self._safe_led_dev):
                if dev is not None:
                    try:
                        dev.close()
                    except Exception:
                        pass
            self._mq135_dev = None
            self._hw484_dev = None
            self._buzzer_dev = None
            self._alert_led_dev = None
            self._safe_led_dev = None
            return False

    def _try_init_rpi_gpio(self) -> bool:
        try:
            import RPi.GPIO as GPIO  # type: ignore

            GPIO.setmode(GPIO.BCM)
            GPIO.setwarnings(False)
            GPIO.setup(
                config.MQ135_DO_PIN,
                GPIO.IN,
                pull_up_down=GPIO.PUD_UP if config.MQ135_ACTIVE_LOW else GPIO.PUD_DOWN,
            )
            GPIO.setup(
                config.HW484_DO_PIN,
                GPIO.IN,
                pull_up_down=GPIO.PUD_UP if config.HW484_ACTIVE_LOW else GPIO.PUD_DOWN,
            )

            if self.enable_actuators:
                actuator_pins = [config.BUZZER_PIN, config.ALERT_LED_PIN]
                if config.SAFE_LED_PIN > 0 and config.SAFE_LED_PIN != config.STATUS_LED_PIN:
                    actuator_pins.append(config.SAFE_LED_PIN)
                for pin in actuator_pins:
                    GPIO.setup(pin, GPIO.OUT, initial=GPIO.LOW)

            self._rpi_gpio = GPIO
            self.gpio_backend = "RPi.GPIO"
            return True
        except Exception as exc:
            logger.info("RPi.GPIO init failed: %s", exc)
            self._rpi_gpio = None
            return False

    def _read_raw_pins(self) -> tuple[int, int]:
        """Return raw logic levels (0 or 1) for (mq135_pin, hw484_pin)."""
        if self.mock_mode:
            mq_raw = (0 if self._mock_mq135_triggered else 1) if config.MQ135_ACTIVE_LOW else (1 if self._mock_mq135_triggered else 0)
            hw_raw = (0 if self._mock_hw484_triggered else 1) if config.HW484_ACTIVE_LOW else (1 if self._mock_hw484_triggered else 0)
            return mq_raw, hw_raw

        if self.gpio_backend == "gpiozero" and self._mq135_dev and self._hw484_dev:
            # Read .pin.state (true physical logic level) instead of .value,
            # because gpiozero inverts .value automatically when pull_up=True.
            return (
                int(bool(self._mq135_dev.pin.state)),
                int(bool(self._hw484_dev.pin.state)),
            )

        if self.gpio_backend == "RPi.GPIO" and self._rpi_gpio is not None:
            return (
                int(self._rpi_gpio.input(config.MQ135_DO_PIN)),
                int(self._rpi_gpio.input(config.HW484_DO_PIN)),
            )

        return 0, 0

    def _poll_loop(self) -> None:
        while self._running:
            now = time.time()
            mq_raw, hw_raw = self._read_raw_pins()

            mq_triggered = (mq_raw == 0) if config.MQ135_ACTIVE_LOW else (mq_raw == 1)
            hw_triggered = (hw_raw == 0) if config.HW484_ACTIVE_LOW else (hw_raw == 1)

            # MQ-135 continuous duration tracking (debounce against spurious spikes)
            if mq_triggered:
                if self._mq135_active_since is None:
                    self._mq135_active_since = now
                mq_duration = now - self._mq135_active_since
            else:
                self._mq135_active_since = None
                mq_duration = 0.0
            mq_confirmed = mq_triggered and (mq_duration >= config.MQ135_DEBOUNCE_SEC)

            # HW-484 v0.2 rising-edge pulse counting within sliding window
            if hw_triggered and not self._hw484_prev_triggered:
                self._hw484_pulse_times.append(now)
                self._hw484_last_trigger_utc = datetime.now(timezone.utc).isoformat()
            self._hw484_prev_triggered = hw_triggered

            cutoff = now - config.HW484_WINDOW_SEC
            while self._hw484_pulse_times and self._hw484_pulse_times[0] < cutoff:
                self._hw484_pulse_times.popleft()

            pulses = len(self._hw484_pulse_times)
            if self.mock_mode and self._mock_hw484_pulses > pulses:
                pulses = self._mock_hw484_pulses

            if pulses >= config.HW484_PANIC_PULSES:
                panic_level = "PANIC"
            elif pulses >= config.HW484_WARNING_PULSES:
                panic_level = "ELEVATED"
            else:
                panic_level = "CALM"

            snapshot = SensorSnapshot(
                mq135_pin=config.MQ135_DO_PIN,
                mq135_raw_level=mq_raw,
                mq135_triggered=mq_triggered,
                mq135_confirmed=mq_confirmed,
                mq135_active_duration_sec=round(mq_duration, 2),
                hw484_pin=config.HW484_DO_PIN,
                hw484_raw_level=hw_raw,
                hw484_triggered_now=hw_triggered,
                hw484_pulses_in_window=pulses,
                hw484_window_sec=config.HW484_WINDOW_SEC,
                hw484_panic_level=panic_level,
                hw484_last_trigger_utc=self._hw484_last_trigger_utc,
                gpio_backend=self.gpio_backend,
            )

            with self._lock:
                self._latest_snapshot = snapshot

            time.sleep(config.HW484_POLL_INTERVAL_SEC)

    def get_snapshot(self) -> SensorSnapshot:
        with self._lock:
            return self._latest_snapshot

    def set_mock_state(
        self,
        mq135_triggered: Optional[bool] = None,
        hw484_pulses: Optional[int] = None,
    ) -> None:
        if mq135_triggered is not None:
            self._mock_mq135_triggered = bool(mq135_triggered)
            if self._mock_mq135_triggered and self._mq135_active_since is None:
                # Immediately pass debounce for interactive mock tests
                self._mq135_active_since = time.time() - config.MQ135_DEBOUNCE_SEC
        if hw484_pulses is not None:
            self._mock_hw484_pulses = max(0, int(hw484_pulses))
            self._mock_hw484_triggered = self._mock_hw484_pulses > 0
            if self._mock_hw484_pulses > 0:
                self._hw484_last_trigger_utc = datetime.now(timezone.utc).isoformat()

    def update_actuators(self, status: str) -> None:
        """Drive optional buzzer and Red/Green status LEDs based on system status."""
        if self.mock_mode or not self.enable_actuators:
            return

        is_critical = status in ("STAMPEDE_DETECTED", "FIRE_ALERT", "CRITICAL_EMERGENCY")
        is_warning = status == "WARNING"

        if self.gpio_backend == "gpiozero":
            try:
                if is_critical:
                    self._buzzer_dev.on()
                    self._alert_led_dev.on()
                    if self._safe_led_dev is not None:
                        self._safe_led_dev.off()
                elif is_warning:
                    self._buzzer_dev.off()
                    self._alert_led_dev.on()
                    if self._safe_led_dev is not None:
                        self._safe_led_dev.off()
                else:
                    self._buzzer_dev.off()
                    self._alert_led_dev.off()
                    if self._safe_led_dev is not None:
                        self._safe_led_dev.on()
            except Exception as exc:
                logger.debug("Actuator update skipped: %s", exc)

        elif self.gpio_backend == "RPi.GPIO" and self._rpi_gpio is not None:
            GPIO = self._rpi_gpio
            GPIO.output(config.BUZZER_PIN, GPIO.HIGH if is_critical else GPIO.LOW)
            GPIO.output(config.ALERT_LED_PIN, GPIO.HIGH if (is_critical or is_warning) else GPIO.LOW)
            if config.SAFE_LED_PIN > 0 and config.SAFE_LED_PIN != config.STATUS_LED_PIN:
                GPIO.output(config.SAFE_LED_PIN, GPIO.LOW if (is_critical or is_warning) else GPIO.HIGH)

    def stop(self) -> None:
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=2.0)

        for dev in (self._mq135_dev, self._hw484_dev, self._buzzer_dev, self._alert_led_dev, self._safe_led_dev):
            if dev is not None:
                try:
                    dev.close()
                except Exception:
                    pass

        if self._rpi_gpio is not None:
            try:
                self._rpi_gpio.cleanup()
            except Exception:
                pass
