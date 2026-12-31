"""Detection pipeline public API."""

from __future__ import annotations

import logging
import threading
import time

import cv2
import numpy as np

from qtracker.core.detection.blobs import (
    background_correct,
    detect_components,
    morphology,
    segment,
    to_gray,
)
from qtracker.core.detection.result import (
    DetectionFrame,
    DetectionPreview,
)
from qtracker.core.errors import CoreValidationError
from qtracker.core.models import ROI
from qtracker.core.params import DetectionMode, DetectionParams

logger = logging.getLogger(__name__)


class DetectionPipeline:
    """Thread-local detection pipeline built from an immutable parameter snapshot."""

    def __init__(self, params: DetectionParams):
        if not isinstance(params, DetectionParams):
            raise CoreValidationError("DetectionPipeline 需要 DetectionParams")
        self.params = params.model_copy(deep=True)
        self._local = threading.local()

    def _get_clahe(self, clip_limit: float):
        clahe = getattr(self._local, "clahe", None)
        clahe_clip = getattr(self._local, "clahe_clip", None)
        if clahe is None or clahe_clip != clip_limit:
            clahe = cv2.createCLAHE(clipLimit=float(clip_limit), tileGridSize=(8, 8))
            self._local.clahe = clahe
            self._local.clahe_clip = clip_limit
        return clahe

    def _prepare_gray(
        self,
        frame_rgb: np.ndarray,
        params: DetectionParams,
        roi: ROI | None,
        normalized_gray: np.ndarray | None = None,
    ):
        if not isinstance(frame_rgb, np.ndarray):
            raise CoreValidationError("检测输入必须是 numpy 图像数组")
        if frame_rgb.ndim not in (2, 3):
            raise CoreValidationError(f"不支持的图像形状: {frame_rgb.shape}")
        height, width = frame_rgb.shape[:2]
        if roi is not None:
            if roi.x < 0 or roi.y < 0 or roi.x1 > width or roi.y1 > height:
                raise CoreValidationError(f"ROI {roi.to_list()} 超出图像画面 {width}x{height}")
            region = frame_rgb[roi.y : roi.y1, roi.x : roi.x1]
            origin_x, origin_y = roi.x, roi.y
        else:
            region = frame_rgb
            origin_x, origin_y = 0, 0
        if region.dtype == np.uint8:
            gray = to_gray(region)
            raw_gray = gray
        else:
            from qtracker.core.image_utils import normalize_to_uint8

            if normalized_gray is not None and normalized_gray.dtype != np.uint8:
                raise CoreValidationError(f"normalized_gray 必须是 uint8，当前为 {normalized_gray.dtype}")
            if (
                normalized_gray is not None
                and normalized_gray.ndim == 2
                and normalized_gray.shape[:2] != (height, width)
            ):
                raise CoreValidationError(
                    f"normalized_gray 形状 {normalized_gray.shape} 与画面 {width}x{height} 不一致"
                )
            if (
                normalized_gray is not None
                and normalized_gray.ndim == 2
                and roi is None
                and region.ndim == 2
                and normalized_gray.shape == region.shape
            ):
                gray = np.ascontiguousarray(normalized_gray, dtype=np.uint8)
                raw_gray = region
            else:
                gray, raw_gray = normalize_to_uint8(region)
        if params.background_correction:
            gray = background_correct(gray, int(params.background_kernel))
        if params.apply_hist_eq:
            gray = cv2.equalizeHist(gray)
        if params.clahe_clip is not None and params.clahe_clip > 0:
            gray = self._get_clahe(float(params.clahe_clip)).apply(gray)
        bilateral = params.bilateral
        if bilateral is not None and bilateral.enabled and bilateral.diameter > 0:
            gray = cv2.bilateralFilter(
                gray,
                int(bilateral.diameter),
                int(bilateral.sigma_color),
                int(bilateral.sigma_space),
            )
        if params.median_blur > 1:
            gray = cv2.medianBlur(gray, int(params.median_blur))
        if params.gaussian_blur > 1:
            gray = cv2.GaussianBlur(gray, (int(params.gaussian_blur), int(params.gaussian_blur)), 0)
        return gray, raw_gray, origin_x, origin_y

    def _detect_internal(
        self,
        frame_rgb: np.ndarray,
        frame_index: int,
        roi: ROI | None,
        normalized_gray: np.ndarray | None = None,
    ) -> tuple[DetectionFrame, np.ndarray | None, dict[str, int], np.ndarray]:
        params = self.params
        gray, raw_gray, origin_x, origin_y = self._prepare_gray(frame_rgb, params, roi, normalized_gray=normalized_gray)
        binary, _ = segment(gray, params)
        binary = morphology(binary, params)
        centroid_raw = raw_gray if raw_gray.dtype != np.uint8 else None
        binary, xs, ys, areas, intensities, counts = detect_components(binary, gray, params, raw_gray=centroid_raw)
        if origin_x:
            xs = xs + np.float32(origin_x)
        if origin_y:
            ys = ys + np.float32(origin_y)
        confidences = None
        if len(intensities) and frame_rgb.dtype == np.uint8 and params.mode == DetectionMode.THRESHOLD:
            values = np.asarray(intensities, dtype=np.float64)
            threshold = float(params.threshold)
            if params.invert:
                span = max(threshold, 1.0)
                confidences = np.clip((threshold - values) / span, 0.0, 1.0).astype(np.float32)
            else:
                span = max(255.0 - threshold, 1.0)
                confidences = np.clip((values - threshold) / span, 0.0, 1.0).astype(np.float32)
        detections = DetectionFrame(
            frame=int(frame_index),
            xs=xs,
            ys=ys,
            areas=areas,
            intensities=intensities,
            confidences=confidences,
        )
        return detections, binary, counts, raw_gray

    def detect(
        self,
        frame_rgb: np.ndarray,
        frame_index: int,
        *,
        roi: ROI | None = None,
        normalized_gray: np.ndarray | None = None,
    ) -> DetectionFrame:
        if roi is not None and not isinstance(roi, ROI):
            raise CoreValidationError("roi 必须是 ROI 实例")
        detections, _, _, _ = self._detect_internal(frame_rgb, frame_index, roi, normalized_gray=normalized_gray)
        return detections

    def preview(
        self,
        frame_rgb: np.ndarray,
        frame_index: int,
        *,
        roi: ROI | None = None,
        diagnose: bool = True,
        normalized_gray: np.ndarray | None = None,
    ) -> DetectionPreview:
        if roi is not None and not isinstance(roi, ROI):
            raise CoreValidationError("roi 必须是 ROI 实例")
        started = time.perf_counter()
        detections, binary, counts, raw_gray = self._detect_internal(
            frame_rgb, frame_index, roi, normalized_gray=normalized_gray
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        preview = DetectionPreview(
            frame=int(frame_index),
            detections=detections,
            mask=binary,
            roi=roi,
            elapsed_ms=elapsed_ms,
            counts=counts,
        )
        if not diagnose:
            return preview
        try:
            from qtracker.core.detection.autotune import diagnose_preview
            from qtracker.core.params import AnalysisParams

            preview.diagnostics = diagnose_preview(preview, AnalysisParams(detection=self.params), raw_gray)
        except Exception as exc:
            logger.warning("预览诊断生成失败: %s", exc)
            preview.diagnostics = []
        return preview
