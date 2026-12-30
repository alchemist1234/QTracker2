"""Shared dataclasses and helpers for auto-tuning."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

import numpy as np

from qtracker.core.errors import CoreValidationError
from qtracker.core.models import ROI
from qtracker.core.params import AnalysisParams


def _odd(value: int | float, minimum: int = 3, maximum: int = 999) -> int:
    v = int(round(float(value)))
    v = max(int(minimum), min(int(maximum), v))
    if v % 2 == 0:
        v = v + 1 if v < maximum else max(minimum, v - 1)
    return v


def _crop_gray(frame: np.ndarray, roi: ROI | None) -> tuple[np.ndarray, int, int]:
    if not isinstance(frame, np.ndarray):
        raise CoreValidationError("autotune 输入必须是 numpy 数组")
    from qtracker.core.image_utils import normalize_to_uint8

    h, w = frame.shape[:2]
    if roi is not None:
        x0 = max(0, min(int(roi.x), w - 1))
        y0 = max(0, min(int(roi.y), h - 1))
        x1 = max(x0 + 1, min(int(roi.x1), w))
        y1 = max(y0 + 1, min(int(roi.y1), h))
        sub = frame[y0:y1, x0:x1]
        return normalize_to_uint8(sub)[0], x0, y0
    return normalize_to_uint8(frame)[0], 0, 0


@dataclass(frozen=True)
class ImageProfile:
    width: int
    height: int
    polarity: Literal["bright_on_dark", "dark_on_bright"]
    background_median: float
    noise_sigma: float
    illumination_nonuniformity: float
    estimated_radius_px: float
    snr_estimate: float
    salt_pepper_ratio: float = 0.0
    touching_fraction: float = 0.0
    component_radius_px: float = 0.0
    estimated_count: float = 0.0


@dataclass(frozen=True)
class SampleBox:
    """User-picked region on canvas (image pixel coordinates)."""

    x: int
    y: int
    w: int
    h: int
    is_positive: bool = True

    @classmethod
    def from_point(cls, cx: float, cy: float, half_size: int = 18, *, is_positive: bool = True) -> SampleBox:
        hs = max(6, int(half_size))
        return cls(
            x=max(0, int(round(cx)) - hs),
            y=max(0, int(round(cy)) - hs),
            w=2 * hs + 1,
            h=2 * hs + 1,
            is_positive=bool(is_positive),
        )


@dataclass(frozen=True)
class SemanticAnalysisConfig:
    """Simplified 5-group semantic configuration for non-expert users."""

    polarity: Literal["auto", "bright_on_dark", "dark_on_bright"] = "auto"
    diameter_min_px: float = 4.0
    diameter_max_px: float = 35.0
    sensitivity: float = 50.0
    uneven_lighting: bool = False
    denoise: bool = True
    split_touching: bool = False
    motion_profile: Literal["slow", "medium", "fast"] = "medium"
    allow_blinking: bool = True


@dataclass(frozen=True)
class DiagnosticHint:
    code: str
    severity: Literal["info", "warning", "error"]
    message: str
    action_label: str | None = None
    suggested_params: AnalysisParams | None = None


@dataclass(frozen=True)
class AutoTuneResult:
    params: AnalysisParams
    semantic: SemanticAnalysisConfig
    profile: ImageProfile
    score: float
    summary: str
    elapsed_ms: float
    preview_count: int = 0
    hints: tuple[DiagnosticHint, ...] = field(default_factory=tuple)
