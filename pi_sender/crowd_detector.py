"""CSRNet v3 TFLite crowd density & head count inference engine."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple

import cv2
import numpy as np

logger = logging.getLogger(__name__)

# ImageNet normalization constants used during CSRNet PyTorch training
IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


def _load_tflite_interpreter(model_path: str, num_threads: int):
    """Load a TFLite Interpreter using the lightest runtime available on Pi 4B."""
    errors = []
    for loader_name in ("tflite_runtime.interpreter", "ai_edge_litert.interpreter", "tensorflow.lite"):
        try:
            if loader_name == "tflite_runtime.interpreter":
                from tflite_runtime.interpreter import Interpreter  # type: ignore
            elif loader_name == "ai_edge_litert.interpreter":
                from ai_edge_litert.interpreter import Interpreter  # type: ignore
            else:
                from tensorflow.lite.python.interpreter import Interpreter  # type: ignore

            try:
                interp = Interpreter(model_path=model_path, num_threads=num_threads)
            except TypeError:
                interp = Interpreter(model_path=model_path)
            logger.info("Loaded TFLite interpreter via %s (threads=%d)", loader_name, num_threads)
            return interp, loader_name
        except Exception as exc:  # pragma: no cover - runtime fallback chain
            errors.append(f"{loader_name}: {exc}")

    raise RuntimeError(
        "No TFLite runtime available. Install 'tflite-runtime' (recommended on Raspberry Pi) "
        f"or 'tensorflow'. Details: {'; '.join(errors)}"
    )


@dataclass
class CrowdInferenceResult:
    """Output of a single CSRNet inference pass."""

    head_count: float
    rounded_count: int
    peak_density: float
    mean_density: float
    inference_ms: float
    density_map: np.ndarray
    input_shape: Tuple[int, int]


class CSRNetDetector:
    """Runs CSRNet v3 TFLite inference (NHWC [1, H, W, 3] -> [1, H/8, W/8, 1])."""

    def __init__(
        self,
        model_path: Path | str,
        input_width: int = 320,
        input_height: int = 240,
        num_threads: int = 4,
    ) -> None:
        self.model_path = Path(model_path)
        if not self.model_path.exists():
            raise FileNotFoundError(f"CSRNet model not found at: {self.model_path}")

        self.input_width = int(input_width)
        self.input_height = int(input_height)
        self.interpreter, self.runtime_name = _load_tflite_interpreter(
            str(self.model_path), num_threads=num_threads
        )

        self.input_details = self.interpreter.get_input_details()
        self.output_details = self.interpreter.get_output_details()
        self._allocated_hw: Optional[Tuple[int, int]] = None
        if self.input_height > 0 and self.input_width > 0:
            self._ensure_input_shape(self.input_height, self.input_width)

    def _ensure_input_shape(self, height: int, width: int) -> None:
        """Resize the dynamic NHWC tensor only when dimensions change."""
        if self._allocated_hw == (height, width):
            return
        input_idx = self.input_details[0]["index"]
        self.interpreter.resize_tensor_input(input_idx, [1, height, width, 3])
        self.interpreter.allocate_tensors()
        self.input_details = self.interpreter.get_input_details()
        self.output_details = self.interpreter.get_output_details()
        self._allocated_hw = (height, width)
        logger.info("Allocated CSRNet input tensor for NHWC [1, %d, %d, 3]", height, width)

    @staticmethod
    def preprocess_bgr(frame_bgr: np.ndarray, width: int, height: int) -> np.ndarray:
        """Convert BGR frame to RGB (resizing only if needed), normalize, return NHWC."""
        if frame_bgr.shape[1] != width or frame_bgr.shape[0] != height:
            resized = cv2.resize(frame_bgr, (width, height), interpolation=cv2.INTER_AREA)
        else:
            resized = frame_bgr
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        normalized = (rgb - IMAGENET_MEAN) / IMAGENET_STD
        return np.expand_dims(normalized, axis=0).astype(np.float32)

    def predict(self, frame_bgr: np.ndarray) -> CrowdInferenceResult:
        """Run CSRNet inference on a BGR image and return crowd count & density map."""
        t0 = time.perf_counter()
        target_w = self.input_width if self.input_width > 0 else frame_bgr.shape[1]
        target_h = self.input_height if self.input_height > 0 else frame_bgr.shape[0]
        self._ensure_input_shape(target_h, target_w)
        tensor_in = self.preprocess_bgr(frame_bgr, target_w, target_h)

        self.interpreter.set_tensor(self.input_details[0]["index"], tensor_in)
        self.interpreter.invoke()

        raw_out = self.interpreter.get_tensor(self.output_details[0]["index"])
        density_map = np.squeeze(raw_out).astype(np.float32)
        if density_map.ndim != 2:
            density_map = np.reshape(density_map, density_map.shape[-2:])

        # Keep consistent with notebook sum while guarding negative noise
        head_count = max(0.0, float(np.sum(density_map)))
        peak_density = max(0.0, float(np.max(density_map)))
        mean_density = max(0.0, float(np.mean(density_map)))
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        return CrowdInferenceResult(
            head_count=head_count,
            rounded_count=int(round(head_count)),
            peak_density=peak_density,
            mean_density=mean_density,
            inference_ms=elapsed_ms,
            density_map=density_map,
            input_shape=(target_h, target_w),
        )

    @staticmethod
    def render_heatmap_overlay(
        frame_bgr: np.ndarray,
        density_map: np.ndarray,
        alpha: float = 0.45,
    ) -> np.ndarray:
        """Blend CSRNet density map as a JET heatmap over the camera frame."""
        h, w = frame_bgr.shape[:2]
        positive = np.maximum(density_map, 0.0)
        max_val = float(np.max(positive))
        if max_val > 1e-6:
            norm = (positive / max_val * 255.0).astype(np.uint8)
        else:
            norm = np.zeros_like(positive, dtype=np.uint8)

        upscaled = cv2.resize(norm, (w, h), interpolation=cv2.INTER_CUBIC)
        colored = cv2.applyColorMap(upscaled, cv2.COLORMAP_JET)
        return cv2.addWeighted(frame_bgr, 1.0 - alpha, colored, alpha, 0)
