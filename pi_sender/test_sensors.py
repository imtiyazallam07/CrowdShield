"""Standalone terminal test script for MQ-135 & HW-484 v0.2 (direct GPIO, no network/webhooks)."""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

# Allow running from either project root or backend/
BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import config
from sensors import SensorMonitor


def _print_header(gpio_backend: str) -> None:
    print("=== Live Sensor Terminal Test (MQ-135 & HW-484 v0.2 — Direct GPIO) ===")
    print(f"GPIO Backend : {gpio_backend}")
    print(
        f"MQ-135  DO   : GPIO {config.MQ135_DO_PIN} "
        f"(active_low={config.MQ135_ACTIVE_LOW}, debounce={config.MQ135_DEBOUNCE_SEC}s)"
    )
    print(
        f"HW-484  DO   : GPIO {config.HW484_DO_PIN} "
        f"(active_low={config.HW484_ACTIVE_LOW}, window={config.HW484_WINDOW_SEC}s)"
    )
    print("Press Ctrl+C to stop.\n")
    header = (
        f"{'Time':<10} | "
        f"{'MQ135 Raw':<9} {'Smoke/Gas':<10} {'Confirmed':<9} {'Dur(s)':<7} | "
        f"{'HW484 Raw':<9} {'SoundNow':<9} {'Pulses':<7} {'Panic':<8}"
    )
    print(header)
    print("-" * len(header))


def _print_row(s: dict, as_json: bool) -> None:
    if as_json:
        print(json.dumps(s), flush=True)
        return
    now_str = datetime.now().strftime("%H:%M:%S")
    mq_trig = "TRIGGERED" if s["mq135_triggered"] else "CLEAR"
    mq_conf = "YES" if s["mq135_confirmed"] else "no"
    hw_trig = "HIGH/TRIG" if s["hw484_triggered_now"] else "quiet"
    print(
        f"{now_str:<10} | "
        f"{s['mq135_raw_level']:<9} {mq_trig:<10} {mq_conf:<9} "
        f"{s['mq135_active_duration_sec']:<7.1f} | "
        f"{s['hw484_raw_level']:<9} {hw_trig:<9} "
        f"{s['hw484_pulses_in_window']:<7} {s['hw484_panic_level']:<8}",
        flush=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Read live digital readings from MQ-135 and HW-484 v0.2 directly to terminal."
    )
    parser.add_argument(
        "--config",
        metavar="FILE",
        help="Path to JSON configuration file (default: config.json).",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=0.25,
        help="Display refresh interval in seconds (default: 0.25). Polling runs at 50 Hz.",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=0.0,
        help="Optional duration in seconds before exiting (0 = run until Ctrl+C).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print each reading as a single-line JSON object.",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Simulate sensors without physical GPIO (for offline testing).",
    )
    args = parser.parse_args()

    config.reload_config(args.config)

    monitor = SensorMonitor(mock_mode=args.mock, enable_actuators=False)
    monitor.start()
    time.sleep(0.05)

    initial = monitor.get_snapshot()
    if not args.mock and initial.gpio_backend not in ("gpiozero", "RPi.GPIO"):
        monitor.stop()
        print(
            f"Error: Could not claim GPIO {config.MQ135_DO_PIN} / GPIO {config.HW484_DO_PIN} "
            f"(backend={initial.gpio_backend}).\n"
            "If backend/app.py is currently running, stop it first (Ctrl+C in its terminal) "
            "so direct GPIO pins are free.",
            file=sys.stderr,
        )
        return 1

    if not args.json:
        _print_header(initial.gpio_backend)

    start_ts = time.time()
    try:
        while True:
            snap_dict = monitor.get_snapshot().to_dict()
            _print_row(snap_dict, args.json)

            if args.duration > 0 and (time.time() - start_ts) >= args.duration:
                break
            time.sleep(max(0.05, args.interval))
    except KeyboardInterrupt:
        if not args.json:
            print("\nStopped by user.")
    finally:
        monitor.stop()

    return 0


if __name__ == "__main__":
    sys.exit(main())
