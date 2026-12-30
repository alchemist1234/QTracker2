"""Detection result data structures."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass
class DetectionFrame:
    """Detected particle centroids for one frame (coordinates in display pixels)."""

    frame: int
    xs: np.ndarray
    ys: np.ndarray
    areas: np.ndarray
    intensities: np.ndarray
    confidences: np.ndarray | None = None

    def __post_init__(self):
        self.xs = np.asarray(self.xs, dtype=np.float32).reshape(-1)
        self.ys = np.asarray(self.ys, dtype=np.float32).reshape(-1)
        self.areas = np.asarray(self.areas, dtype=np.float32).reshape(-1)
        self.intensities = np.asarray(self.intensities, dtype=np.float32).reshape(-1)
        n = len(self.xs)
        if not (len(self.ys) == n and len(self.areas) == n and len(self.intensities) == n):
            raise ValueError("DetectionFrame 数组长度不一致")

        if self.confidences is not None:
            self.confidences = np.asarray(self.confidences, dtype=np.float32).reshape(-1)
            if len(self.confidences) != n:
                raise ValueError("DetectionFrame confidences length mismatch")

    def __len__(self) -> int:
        return int(len(self.xs))


def empty_detection_frame(frame: int) -> DetectionFrame:
    return DetectionFrame(
        frame=frame,
        xs=np.empty(0, dtype=np.float32),
        ys=np.empty(0, dtype=np.float32),
        areas=np.empty(0, dtype=np.float32),
        intensities=np.empty(0, dtype=np.float32),
    )


@dataclass
class DetectionPreview:
    frame: int
    detections: DetectionFrame
    mask: np.ndarray | None
    roi: object | None
    elapsed_ms: float
    counts: dict[str, int] = field(default_factory=dict)
    diagnostics: list[object] = field(default_factory=list)
