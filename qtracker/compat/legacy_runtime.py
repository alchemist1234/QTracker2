"""Legacy Settings -> core AnalysisParams runtime bridge (used by the v3.2 old UI)."""

from __future__ import annotations

import logging
from fractions import Fraction

from qtracker.core.errors import CoreValidationError
from qtracker.core.models import FrameRange, VideoMeta
from qtracker.core.params import (
    AnalysisParams,
    BilateralParams,
    DetectionMode,
    DetectionParams,
    TrackingParams,
)

logger = logging.getLogger(__name__)


def _odd(value: int, minimum: int) -> int:
    value = int(value)
    if value <= 0:
        return 0
    if value < minimum:
        value = minimum if minimum % 2 == 1 else minimum + 1
    elif value % 2 == 0:
        value -= 1
    return value


def _resolve_frame_range(start_frame: int, stop_frame: int, frame_count: int) -> FrameRange:
    warnings: list[str] = []
    start = int(start_frame) if start_frame is not None else 1
    if start < 1:
        warnings.append("起始帧无效，已按第 1 帧处理")
        start = 1
    stop = int(stop_frame) if stop_frame is not None else 0
    if stop <= 0:
        stop = frame_count
    elif stop > frame_count:
        warnings.append(f"结束帧 {stop} 超出视频总帧数 {frame_count}，已截断")
        stop = frame_count
    if start > frame_count:
        warnings.append(f"起始帧 {start} 超出视频总帧数 {frame_count}，已重置为第 1 帧")
        start = 1
    if start > stop:
        warnings.append(f"起始帧 {start} 大于结束帧 {stop}，已调整为仅读取第 {stop} 帧")
        start = stop
    for warning in warnings:
        logger.warning("帧范围调整: %s", warning)
    return FrameRange(start - 1, stop)


def build_analysis_params(settings, meta: VideoMeta) -> AnalysisParams:
    """Build a validated AnalysisParams snapshot from legacy Settings."""
    from src.settings.default_settings import SettingKey

    if meta.frame_count is None:
        raise CoreValidationError("视频帧数尚未就绪，请稍候再开始分析")

    def int_value(key, default=0):
        try:
            return int(settings.int_value(key))
        except Exception:
            return default

    def float_value(key, default=0.0):
        try:
            return float(settings.float_value(key))
        except Exception:
            return default

    def bool_value(key, default=False):
        try:
            return bool(settings.boolean_value(key))
        except Exception:
            return default

    median_raw = int_value(SettingKey.median_blur, 1)
    median_blur = 0 if median_raw <= 1 else _odd(median_raw, 3)
    gaussian_raw = int_value(SettingKey.gaussian_blur, 3)
    gaussian_blur = 0 if gaussian_raw <= 0 else _odd(gaussian_raw, 1)
    opening_raw = int_value(SettingKey.opening_size, 1)
    opening_size = 0 if opening_raw <= 1 else _odd(opening_raw, 3)
    closing_raw = int_value(SettingKey.closing_size, 1)
    closing_size = 0 if closing_raw <= 1 else _odd(closing_raw, 3)

    apply_hist_eq = bool_value(SettingKey.apply_hist_eq, False)
    adaptive_limit = int_value(SettingKey.adaptive_hist_limit, 0)
    clahe_clip = float(adaptive_limit) if adaptive_limit > 0 else None

    bilateral_raw = int_value(SettingKey.bilateral_size, 6)
    if bilateral_raw > 0:
        diameter = _odd(bilateral_raw, 1)
        if diameter < 1:
            diameter = 1
        sigma_color = max(1, int_value(SettingKey.bilateral_color, 75))
        sigma_space = max(1, int_value(SettingKey.bilateral_space, 75))
        bilateral = BilateralParams(
            diameter=diameter, sigma_color=sigma_color, sigma_space=sigma_space, enabled=True
        )
    else:
        bilateral = None

    search_radius = float_value(SettingKey.search_radius, 40.0)
    if search_radius <= 0:
        search_radius = 40.0
    min_area = float_value(SettingKey.minimum_area_for_detection, 30.0)
    max_area = float_value(SettingKey.maximum_area_for_detection, 3000.0)
    if min_area < 0 or max_area <= 0 or min_area >= max_area:
        min_area, max_area = 30.0, 3000.0
    memory_frames = int_value(SettingKey.memory_frames, 40)
    if memory_frames < 0:
        memory_frames = 40
    threshold = max(0, min(255, int_value(SettingKey.threshold, 175)))
    derivative_order = int_value(SettingKey.derivative_order, 1)
    if derivative_order not in (1, 2):
        derivative_order = 1
    kernel_raw = int_value(SettingKey.kernel_size, 5)
    sobel_kernel_size = _odd(kernel_raw, 3)
    if sobel_kernel_size < 3:
        sobel_kernel_size = 3
    sobel_threshold = float(kernel_raw if kernel_raw >= 0 else 5)
    split_enabled = bool_value(SettingKey.split_circular_particles, False)
    split_radius = float_value(SettingKey.split_radius, 10.0)
    if split_radius <= 0:
        split_radius = 10.0

    frame_range = _resolve_frame_range(
        int_value(SettingKey.start_frame, 1),
        int_value(SettingKey.stop_frame, 0),
        int(meta.frame_count),
    )

    detection = DetectionParams(
        mode=DetectionMode.GRADIENT,
        threshold=threshold,
        invert=False,
        apply_hist_eq=apply_hist_eq,
        clahe_clip=clahe_clip,
        gaussian_blur=gaussian_blur,
        median_blur=median_blur,
        bilateral=bilateral,
        background_correction=False,
        background_kernel=51,
        opening_size=opening_size,
        closing_size=closing_size,
        min_area=min_area,
        max_area=max_area,
        split_enabled=split_enabled,
        split_radius=split_radius,
        subpixel=True,
        adaptive_block_size=31,
        adaptive_c=2.0,
        sobel_kernel_size=sobel_kernel_size,
        sobel_threshold=sobel_threshold,
        derivative_order=derivative_order,
    )
    tracking = TrackingParams(
        search_radius_px=search_radius,
        max_missing_frames=memory_frames,
        min_confirm_frames=1,
        prediction="constant_velocity",
        adaptive_gate=False,
        appearance_weight=0.0,
    )
    params = AnalysisParams(
        detection=detection, tracking=tracking, frame_range=frame_range, roi=None
    )
    params.validate_for_meta(meta)
    return params
