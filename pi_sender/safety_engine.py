"""Sensor fusion, stampede/fire detection rules, and Safety Score calculation."""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Deque, Dict, List, Tuple

import config
from crowd_detector import CrowdInferenceResult
from sensors import SensorSnapshot


@dataclass
class SafetyEvaluation:
    """Complete evaluated safety state returned as JSON to the PC frontend."""

    timestamp_utc: str
    safety_score: float
    risk_level: str
    status: str
    stampede_detected: bool
    stampede_risk: bool
    fire_alert: bool
    smoke_suspected: bool
    panic_sound_detected: bool
    crowd_surge_detected: bool
    crowd_surge_delta: float
    alerts: List[Dict[str, str]]
    recommended_action: str
    score_breakdown: Dict[str, float]


class SafetyEngine:
    """Combines CSRNet crowd density, MQ-135 gas/smoke, and HW-484 v0.2 sound."""

    def __init__(self) -> None:
        self._crowd_history: Deque[Tuple[float, float]] = deque()

    def evaluate(
        self,
        crowd: CrowdInferenceResult,
        sensors: SensorSnapshot,
        mock_crowd_override: float | None = None,
    ) -> SafetyEvaluation:
        now = time.time()
        head_count = float(mock_crowd_override) if mock_crowd_override is not None else crowd.head_count

        # Track crowd history for surge detection
        self._crowd_history.append((now, head_count))
        surge_cutoff = now - config.CROWD_SURGE_WINDOW_SEC
        while self._crowd_history and self._crowd_history[0][0] < surge_cutoff:
            self._crowd_history.popleft()

        if len(self._crowd_history) >= 2:
            earliest_count = self._crowd_history[0][1]
            crowd_surge_delta = round(head_count - earliest_count, 2)
        else:
            crowd_surge_delta = 0.0

        crowd_surge_detected = crowd_surge_delta >= config.CROWD_SURGE_DELTA

        # ------------------------------------------------------------------
        # 1. Penalty Calculations (Score starts at 100.0)
        # ------------------------------------------------------------------
        crowd_ratio = min(1.0, head_count / max(1.0, config.CROWD_CRITICAL_COUNT))
        crowd_penalty = round(crowd_ratio * config.PENALTY_MAX_CROWD, 1)

        density_ratio = min(1.0, crowd.peak_density / max(0.01, config.PEAK_DENSITY_CRITICAL))
        surge_bonus = 0.35 if crowd_surge_detected else 0.0
        density_surge_penalty = round(
            min(1.0, density_ratio + surge_bonus) * config.PENALTY_MAX_DENSITY_OR_SURGE, 1
        )

        sound_ratio = min(
            1.0,
            sensors.hw484_pulses_in_window / max(1, config.HW484_PANIC_PULSES),
        )
        sound_penalty = round(sound_ratio * config.PENALTY_MAX_SOUND, 1)

        if sensors.mq135_confirmed:
            fire_penalty = config.PENALTY_FIRE_CONFIRMED
        elif sensors.mq135_triggered:
            fire_penalty = config.PENALTY_FIRE_SUSPECTED
        else:
            fire_penalty = 0.0

        total_penalty = crowd_penalty + density_surge_penalty + sound_penalty + fire_penalty
        safety_score = round(max(0.0, min(100.0, 100.0 - total_penalty)), 1)

        # ------------------------------------------------------------------
        # 2. Alert Classification
        # ------------------------------------------------------------------
        fire_alert = sensors.mq135_confirmed
        smoke_suspected = sensors.mq135_triggered and not sensors.mq135_confirmed
        panic_sound_detected = sensors.hw484_panic_level == "PANIC"

        stampede_detected = (
            head_count >= config.CROWD_CRITICAL_COUNT
            or (
                head_count >= config.CROWD_WARNING_COUNT
                and (
                    panic_sound_detected
                    or crowd_surge_detected
                    or crowd.peak_density >= config.PEAK_DENSITY_CRITICAL
                )
            )
        )

        stampede_risk = (
            not stampede_detected
            and (
                head_count >= config.CROWD_WARNING_COUNT
                or crowd_surge_detected
                or crowd.peak_density >= config.PEAK_DENSITY_WARNING
                or panic_sound_detected
            )
        )

        alerts: List[Dict[str, str]] = []
        if fire_alert:
            alerts.append(
                {
                    "type": "FIRE_ALERT",
                    "severity": "CRITICAL",
                    "message": (
                        f"MQ-135 detected sustained smoke/hazardous gas "
                        f"({sensors.mq135_active_duration_sec:.1f}s)."
                    ),
                }
            )
        elif smoke_suspected:
            alerts.append(
                {
                    "type": "SMOKE_SUSPECTED",
                    "severity": "WARNING",
                    "message": "MQ-135 digital output triggered; confirming smoke persistence.",
                }
            )

        if stampede_detected:
            alerts.append(
                {
                    "type": "STAMPEDE_DETECTED",
                    "severity": "CRITICAL",
                    "message": (
                        f"High crowd load ({head_count:.1f} est. heads) with "
                        f"surge/density/panic conditions."
                    ),
                }
            )
        elif stampede_risk:
            alerts.append(
                {
                    "type": "STAMPEDE_RISK",
                    "severity": "WARNING",
                    "message": (
                        f"Elevated crowd activity ({head_count:.1f} est. heads, "
                        f"sound={sensors.hw484_panic_level})."
                    ),
                }
            )

        if panic_sound_detected:
            alerts.append(
                {
                    "type": "PANIC_NOISE",
                    "severity": "WARNING",
                    "message": (
                        f"HW-484 v0.2 detected {sensors.hw484_pulses_in_window} loud "
                        f"pulses in the last {sensors.hw484_window_sec:.0f}s."
                    ),
                }
            )

        # Overall status & risk level
        if fire_alert and stampede_detected:
            status = "CRITICAL_EMERGENCY"
            risk_level = "CRITICAL"
            recommended_action = (
                "EVACUATE IMMEDIATELY: Trigger emergency exits, cut power/HVAC if safe, "
                "and dispatch fire & crowd control teams."
            )
        elif fire_alert:
            status = "FIRE_ALERT"
            risk_level = "CRITICAL"
            recommended_action = (
                "FIRE / SMOKE ALERT: Activate fire alarm, verify zone visually, "
                "and begin orderly evacuation."
            )
        elif stampede_detected:
            status = "STAMPEDE_DETECTED"
            risk_level = "CRITICAL"
            recommended_action = (
                "STAMPEDE DETECTED: Open overflow barriers/exits immediately and deploy "
                "crowd-dispersal announcements."
            )
        elif stampede_risk or smoke_suspected or safety_score < 70.0:
            status = "WARNING"
            risk_level = "ELEVATED"
            recommended_action = (
                "Monitor zone closely, prepare crowd control stewards, and inspect sensor zone."
            )
        else:
            status = "SAFE"
            risk_level = "LOW"
            recommended_action = "Normal operations. Continue automated monitoring."

        return SafetyEvaluation(
            timestamp_utc=datetime.now(timezone.utc).isoformat(),
            safety_score=safety_score,
            risk_level=risk_level,
            status=status,
            stampede_detected=stampede_detected,
            stampede_risk=stampede_risk,
            fire_alert=fire_alert,
            smoke_suspected=smoke_suspected,
            panic_sound_detected=panic_sound_detected,
            crowd_surge_detected=crowd_surge_detected,
            crowd_surge_delta=crowd_surge_delta,
            alerts=alerts,
            recommended_action=recommended_action,
            score_breakdown={
                "base_score": 100.0,
                "crowd_penalty": crowd_penalty,
                "density_surge_penalty": density_surge_penalty,
                "sound_panic_penalty": sound_penalty,
                "fire_gas_penalty": fire_penalty,
            },
        )
