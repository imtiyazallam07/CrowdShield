"""JSON-backed configuration loader for Raspberry Pi Render Sender."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_DIR = BACKEND_DIR.parent
DEFAULT_CONFIG_FILE = PROJECT_DIR / "config.json"


def _resolve_path(raw_value: str) -> Path:
    path = Path(raw_value)
    return path if path.is_absolute() else (PROJECT_DIR / path)


def _env_override(key: str, current: Any, cast_type: str) -> Any:
    val = os.getenv(key)
    if val is None:
        return current
    if cast_type == "bool":
        return val.strip().lower() == "true"
    if cast_type == "int":
        return int(val)
    if cast_type == "float":
        return float(val)
    return val


def load_config(config_path: Optional[Path | str] = None) -> Dict[str, Any]:
    target = Path(
        config_path
        or os.getenv("STAMPEDE_CONFIG_FILE", str(DEFAULT_CONFIG_FILE))
    )
    if not target.is_file():
        raise FileNotFoundError(f"Configuration JSON file not found: {target}")

    with open(target, "r", encoding="utf-8") as fh:
        raw = json.load(fh)

    render = raw.get("render", {})
    paths = raw.get("paths", {})
    gpio = raw.get("gpio", {})
    camera = raw.get("camera", {})
    safety = raw.get("safety", {})
    server = raw.get("server", {})
    logging_cfg = raw.get("logging", {})

    return {
        "CONFIG_FILE": target,
        # Render Cloud Target
        "RENDER_URL": _env_override("RENDER_URL", str(render.get("url", "")), "str").rstrip("/"),
        "RENDER_SECRET": _env_override("RENDER_SECRET", str(render.get("secret", "")), "str"),
        "RENDER_PUSH_RAW_FRAMES": _env_override("RENDER_PUSH_RAW_FRAMES", bool(render.get("push_raw_frames", True)), "bool"),
        "RENDER_RAW_STREAM_FPS": _env_override("RENDER_RAW_STREAM_FPS", float(render.get("raw_stream_fps", 6)), "float"),
        "RENDER_TIMEOUT_SEC": _env_override("RENDER_TIMEOUT_SEC", float(render.get("timeout_sec", 4.0)), "float"),
        "RENDER_FRAME_QUEUE_MAX": int(render.get("frame_queue_max", 1)),
        "RENDER_TELEMETRY_QUEUE_MAX": int(render.get("telemetry_queue_max", 2)),
        # Paths
        "MODEL_PATH": _resolve_path(_env_override("CSRNET_MODEL_PATH", paths.get("model_path", "model_qnrf_int8.tflite"), "str")),
        "SNAPSHOT_DIR": _resolve_path(_env_override("SNAPSHOT_DIR", paths.get("snapshot_dir", "snapshots"), "str")),
        "LOG_DIR": _resolve_path(_env_override("LOG_DIR", paths.get("log_dir", "logs"), "str")),
        # GPIO
        "MQ135_DO_PIN": _env_override("MQ135_DO_PIN", int(gpio["mq135_do_pin"]), "int"),
        "MQ135_ACTIVE_LOW": _env_override("MQ135_ACTIVE_LOW", bool(gpio["mq135_active_low"]), "bool"),
        "MQ135_DEBOUNCE_SEC": _env_override("MQ135_DEBOUNCE_SEC", float(gpio["mq135_debounce_sec"]), "float"),
        "HW484_DO_PIN": _env_override("HW484_DO_PIN", int(gpio["hw484_do_pin"]), "int"),
        "HW484_ACTIVE_LOW": _env_override("HW484_ACTIVE_LOW", bool(gpio["hw484_active_low"]), "bool"),
        "HW484_POLL_INTERVAL_SEC": _env_override("HW484_POLL_INTERVAL_SEC", float(gpio["hw484_poll_interval_sec"]), "float"),
        "HW484_WINDOW_SEC": _env_override("HW484_WINDOW_SEC", float(gpio["hw484_window_sec"]), "float"),
        "HW484_WARNING_PULSES": _env_override("HW484_WARNING_PULSES", int(gpio["hw484_warning_pulses"]), "int"),
        "HW484_PANIC_PULSES": _env_override("HW484_PANIC_PULSES", int(gpio["hw484_panic_pulses"]), "int"),
        "ENABLE_OUTPUT_ACTUATORS": _env_override("ENABLE_OUTPUT_ACTUATORS", bool(gpio["enable_output_actuators"]), "bool"),
        "BUZZER_PIN": _env_override("BUZZER_PIN", int(gpio["buzzer_pin"]), "int"),
        "ALERT_LED_PIN": _env_override("ALERT_LED_PIN", int(gpio["alert_led_pin"]), "int"),
        "SAFE_LED_PIN": _env_override(
            "SAFE_LED_PIN",
            int(gpio["safe_led_pin"]) if gpio.get("safe_led_pin") not in (None, "", False) else -1,
            "int",
        ),
        "STATUS_LED_PIN": _env_override(
            "STATUS_LED_PIN",
            int(gpio.get("status_led_pin", 25)) if gpio.get("status_led_pin", 25) not in (None, "", False) else -1,
            "int",
        ),
        "STATUS_LED_BLINK_SEC": _env_override("STATUS_LED_BLINK_SEC", float(gpio.get("status_led_blink_sec", 0.5)), "float"),
        "BUTTON_PIN": _env_override("BUTTON_PIN", int(gpio.get("button_pin", 24)), "int"),
        "BUTTON_ACTIVE_LOW": _env_override("BUTTON_ACTIVE_LOW", bool(gpio.get("button_active_low", True)), "bool"),
        "BUTTON_DEBOUNCE_SEC": _env_override("BUTTON_DEBOUNCE_SEC", float(gpio.get("button_debounce_sec", 0.05)), "float"),
        "BUTTON_LONG_PRESS_SEC": _env_override("BUTTON_LONG_PRESS_SEC", float(gpio.get("button_long_press_sec", 3.0)), "float"),
        "BUTTON_VERBOSE_PRESS_SEC": _env_override("BUTTON_VERBOSE_PRESS_SEC", float(gpio.get("button_verbose_press_sec", 10.0)), "float"),
        "BUTTON_MULTI_TAP_WINDOW_SEC": _env_override("BUTTON_MULTI_TAP_WINDOW_SEC", float(gpio.get("button_multi_tap_window_sec", 1.5)), "float"),
        "BUTTON_RESTART_TAPS": _env_override("BUTTON_RESTART_TAPS", int(gpio.get("button_restart_taps", 5)), "int"),
        "BUTTON_SERVICE_NAME": _env_override("BUTTON_SERVICE_NAME", str(gpio.get("button_service_name", "stampede-render.service")), "str"),
        # Camera
        "CAMERA_SOURCE": _env_override("CAMERA_SOURCE", str(camera["source"]), "str"),
        "CAMERA_INDEX": _env_override("CAMERA_INDEX", int(camera["index"]), "int"),
        "CAMERA_CAPTURE_WIDTH": _env_override("CAMERA_CAPTURE_WIDTH", int(camera["capture_width"]), "int"),
        "CAMERA_CAPTURE_HEIGHT": _env_override("CAMERA_CAPTURE_HEIGHT", int(camera["capture_height"]), "int"),
        "STREAM_WIDTH": _env_override("STREAM_WIDTH", int(camera.get("stream_width", 160)), "int"),
        "STREAM_HEIGHT": _env_override("STREAM_HEIGHT", int(camera.get("stream_height", 120)), "int"),
        "CAMERA_FPS": _env_override("CAMERA_FPS", int(camera["fps"]), "int"),
        "DEFAULT_VIDEO_MODE": _env_override("DEFAULT_VIDEO_MODE", str(camera["default_video_mode"]), "str"),
        "INFERENCE_USE_ORIGINAL_RESOLUTION": _env_override("INFERENCE_USE_ORIGINAL_RESOLUTION", bool(camera.get("inference_use_original_resolution", True)), "bool"),
        "INFERENCE_WIDTH": _env_override("INFERENCE_WIDTH", int(camera["inference_width"]), "int"),
        "INFERENCE_HEIGHT": _env_override("INFERENCE_HEIGHT", int(camera["inference_height"]), "int"),
        "INFERENCE_INTERVAL_SEC": _env_override("INFERENCE_INTERVAL_SEC", float(camera["inference_interval_sec"]), "float"),
        "TFLITE_NUM_THREADS": _env_override("TFLITE_NUM_THREADS", int(camera["tflite_num_threads"]), "int"),
        # Safety
        "CROWD_WARNING_COUNT": _env_override("CROWD_WARNING_COUNT", float(safety["crowd_warning_count"]), "float"),
        "CROWD_CRITICAL_COUNT": _env_override("CROWD_CRITICAL_COUNT", float(safety["crowd_critical_count"]), "float"),
        "CROWD_SURGE_WINDOW_SEC": _env_override("CROWD_SURGE_WINDOW_SEC", float(safety["crowd_surge_window_sec"]), "float"),
        "CROWD_SURGE_DELTA": _env_override("CROWD_SURGE_DELTA", float(safety["crowd_surge_delta"]), "float"),
        "PEAK_DENSITY_WARNING": _env_override("PEAK_DENSITY_WARNING", float(safety["peak_density_warning"]), "float"),
        "PEAK_DENSITY_CRITICAL": _env_override("PEAK_DENSITY_CRITICAL", float(safety["peak_density_critical"]), "float"),
        "PENALTY_MAX_CROWD": float(safety["penalty_max_crowd"]),
        "PENALTY_MAX_DENSITY_OR_SURGE": float(safety["penalty_max_density_or_surge"]),
        "PENALTY_MAX_SOUND": float(safety["penalty_max_sound"]),
        "PENALTY_FIRE_CONFIRMED": float(safety["penalty_fire_confirmed"]),
        "PENALTY_FIRE_SUSPECTED": float(safety["penalty_fire_suspected"]),
        # Optional Local Server
        "SERVER_HOST": _env_override("SERVER_HOST", str(server["host"]), "str"),
        "SERVER_PORT": _env_override("SERVER_PORT", int(server["port"]), "int"),
        "JPEG_QUALITY": _env_override("JPEG_QUALITY", int(server["jpeg_quality"]), "int"),
        "HISTORY_MAX_POINTS": _env_override("HISTORY_MAX_POINTS", int(server["history_max_points"]), "int"),
        "ALERT_HISTORY_MAX": _env_override("ALERT_HISTORY_MAX", int(server["alert_history_max"]), "int"),
        "SAVE_ALERT_SNAPSHOTS": _env_override("SAVE_ALERT_SNAPSHOTS", bool(server["save_alert_snapshots"]), "bool"),
        "SNAPSHOT_COOLDOWN_SEC": _env_override("SNAPSHOT_COOLDOWN_SEC", float(server["snapshot_cooldown_sec"]), "float"),
        # Logging
        "LOG_FILE": _resolve_path(_env_override("STAMPEDE_LOG_FILE", str(logging_cfg.get("file", "logs.txt")), "str")),
        "LOG_MAX_BYTES": int(logging_cfg.get("max_bytes", 10 * 1024 * 1024)),
        "LOG_BACKUP_COUNT": int(logging_cfg.get("backup_count", 0)),
        "VERBOSE_LOGGING": _env_override("VERBOSE_LOGGING", bool(logging_cfg.get("verbose", False)), "bool"),
    }


def reload_config(config_path: Optional[Path | str] = None) -> Dict[str, Any]:
    values = load_config(config_path)
    module = sys.modules[__name__]
    for key, val in values.items():
        setattr(module, key, val)
    return values


def get_public_config() -> Dict[str, Any]:
    with open(getattr(sys.modules[__name__], "CONFIG_FILE", DEFAULT_CONFIG_FILE), "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if isinstance(data.get("render"), dict) and data["render"].get("secret"):
        data["render"]["secret"] = "***"
    return data


def set_verbose_logging(enabled: bool) -> None:
    """Persist logging.verbose in config.json and update module flag."""
    cfg_path = Path(getattr(sys.modules[__name__], "CONFIG_FILE", DEFAULT_CONFIG_FILE))
    with open(cfg_path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    data.setdefault("logging", {})["verbose"] = bool(enabled)
    tmp_path = cfg_path.with_suffix(".json.tmp")
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")
    os.replace(tmp_path, cfg_path)
    setattr(sys.modules[__name__], "VERBOSE_LOGGING", bool(enabled))


reload_config()
