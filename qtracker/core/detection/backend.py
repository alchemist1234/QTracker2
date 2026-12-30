"""Pluggable detection backend protocol and default OpenCV adapter."""

from __future__ import annotations

from typing import Protocol

import numpy as np

from qtracker.core.detection.pipeline import DetectionPipeline
from qtracker.core.detection.result import DetectionFrame, DetectionPreview
from qtracker.core.errors import CoreValidationError
from qtracker.core.models import ROI
from qtracker.core.params import DetectionParams


class DetectionBackend(Protocol):
    name: str
    supports_mask: bool
    deterministic: bool

    def detect(self, image: np.ndarray, frame_index: int, *, roi: ROI | None = None) -> DetectionFrame: ...

    def preview(self, image: np.ndarray, frame_index: int, *, roi: ROI | None = None) -> DetectionPreview: ...

    def close(self) -> None: ...


class OpenCVDetectionBackend:
    """Default backend delegating to the existing OpenCV DetectionPipeline."""

    name = "opencv"
    supports_mask = True
    deterministic = True

    def __init__(self, params: DetectionParams):
        if not isinstance(params, DetectionParams):
            raise CoreValidationError("OpenCVDetectionBackend 需要 DetectionParams")
        self._pipeline = DetectionPipeline(params)

    def detect(self, image: np.ndarray, frame_index: int, *, roi: ROI | None = None) -> DetectionFrame:
        return self._pipeline.detect(image, frame_index, roi=roi)

    def preview(self, image: np.ndarray, frame_index: int, *, roi: ROI | None = None) -> DetectionPreview:
        return self._pipeline.preview(image, frame_index, roi=roi)

    def close(self) -> None:
        return None


def create_detection_backend(
    params: DetectionParams,
    *,
    backend: str = "opencv",
    model_path: str | None = None,
    manifest_path: str | None = None,
) -> DetectionBackend:
    """Create a detection backend; ONNX is optional and never loaded by default."""
    if backend == "opencv":
        return OpenCVDetectionBackend(params)
    if backend == "auto":
        if model_path or manifest_path:
            backend = "onnx"
        else:
            return OpenCVDetectionBackend(params)
    if backend == "onnx":
        from qtracker.core.detection.onnx_backend import OnnxDetectionBackend

        return OnnxDetectionBackend(params, model_path=model_path, manifest_path=manifest_path)
    raise CoreValidationError(f"不支持的检测后端: {backend!r}")
