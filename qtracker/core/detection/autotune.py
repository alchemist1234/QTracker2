"""Intelligent parameter auto-tuning, sample inference, semantic compilation and preview diagnostics."""

from __future__ import annotations

import math
import time
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

import cv2
import numpy as np
from scipy.spatial import cKDTree

from qtracker.core.detection.blobs import background_correct
from qtracker.core.detection.pipeline import DetectionPipeline
from qtracker.core.detection.result import DetectionFrame, DetectionPreview
from qtracker.core.errors import CoreValidationError
from qtracker.core.models import ROI
from qtracker.core.params import (
    AnalysisParams,
    DetectionMode,
    DetectionParams,
    TrackingParams,
)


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


_PROFILE_MAX_DIM = 640
_NOISE_SAMPLE_DIM = 256


def _estimate_noise_sigma(gray: np.ndarray) -> tuple[float, float]:
    """Immerkaer fast noise estimation + impulse (salt/pepper) ratio."""
    if gray.size < 16:
        return 1.0, 0.0
    h, w = gray.shape[:2]
    if h > _NOISE_SAMPLE_DIM or w > _NOISE_SAMPLE_DIM:
        ch = min(h, _NOISE_SAMPLE_DIM)
        cw = min(w, _NOISE_SAMPLE_DIM)
        y0 = max(0, (h - ch) // 2)
        x0 = max(0, (w - cw) // 2)
        sample = gray[y0 : y0 + ch, x0 : x0 + cw]
    else:
        sample = gray
    g = sample.astype(np.float32)
    kernel = np.array([[1, -2, 1], [-2, 4, -2], [1, -2, 1]], dtype=np.float32)
    resp = cv2.filter2D(g, cv2.CV_32F, kernel, borderType=cv2.BORDER_REFLECT)
    # Robust MAD version of Immerkaer's operator (resistant to particle edges)
    med = float(np.median(np.abs(resp)))
    sigma = float(med / (0.6745 * 6.0))
    # Impulse noise check: difference between pixel and 3x3 median
    med3 = cv2.medianBlur(sample, 3)
    diff = np.abs(g - med3.astype(np.float32))
    sp_thresh = max(25.0, sigma * 4.5)
    sp_ratio = float(np.mean(diff > sp_thresh))
    return max(0.2, sigma), sp_ratio


def _downsample_for_profile(gray: np.ndarray) -> tuple[np.ndarray, float, float]:
    h, w = gray.shape[:2]
    max_dim = max(h, w)
    if max_dim <= _PROFILE_MAX_DIM:
        return gray, 1.0, 1.0
    ratio = float(_PROFILE_MAX_DIM) / float(max_dim)
    nw = max(8, int(round(w * ratio)))
    nh = max(8, int(round(h * ratio)))
    work = cv2.resize(gray, (nw, nh), interpolation=cv2.INTER_AREA)
    return work, float(w) / float(nw), float(h) / float(nh)


def _dog_fallback_radius(smooth: np.ndarray, scale_avg: float) -> float:
    sigmas = (1.0, 1.8, 3.2, 5.6, 10.0)
    best_sigma = 2.0
    best_score = -1.0
    for s in sigmas:
        s1 = max(0.6, s * 0.8)
        s2 = s * 1.25
        g1 = cv2.GaussianBlur(smooth, (0, 0), s1)
        g2 = cv2.GaussianBlur(smooth, (0, 0), s2)
        dog = np.maximum(0.0, g1 - g2)
        # Do not multiply by sqrt(s): that systematically biased estimates
        # toward large scales for small high-SNR particles.
        score = float(_quantiles(dog, [99.5])[0])
        if score > best_score:
            best_score = score
            best_sigma = s
    return float(best_sigma * math.sqrt(2.0) * scale_avg)


def _quantiles(values: np.ndarray, qs: Sequence[float]) -> np.ndarray:
    """Approximate quantiles on a deterministic stride sample (keeps autotune fast)."""
    arr = np.asarray(values)
    target = 32768
    if arr.ndim == 2 and arr.size > target:
        step = max(1, int(math.ceil(math.sqrt(arr.size / float(target)))))
        sample = arr[::step, ::step]
    elif arr.ndim != 2 and arr.size > target:
        step = max(1, int(math.ceil(arr.size / float(target))))
        sample = arr[::step]
    else:
        sample = arr
    return np.percentile(sample, qs)


def _acf_sigma(signed_residual: np.ndarray) -> float | None:
    """Estimate Gaussian-like blob sigma from background-plus-noise autocorrelation."""
    a = np.asarray(signed_residual, dtype=np.float32)
    h, w = a.shape[:2]
    if h < 8 or w < 8:
        return None
    if h > 256:
        a = a[:: max(1, int(math.ceil(h / 256.0))), :]
    if a.shape[0] < 8:
        return None
    c0 = float(np.mean(a * a))
    if c0 <= 0.0:
        return None
    c1 = float(np.mean(a[:, :-1] * a[:, 1:]))
    c2 = float(np.mean(a[:, :-2] * a[:, 2:]))
    if c1 <= 0.0 or c2 <= 0.0 or c1 <= c2:
        return None
    # Require a meaningful correlated-signal fraction so white-noise-only frames
    # do not produce a bogus scale.
    if c1 / c0 < 0.002:
        return None
    ratio = c1 / c2
    if ratio <= 1.0001:
        return None
    sigma = math.sqrt(3.0 / (4.0 * math.log(ratio)))
    if not math.isfinite(sigma) or sigma <= 0.2 or sigma > 100.0:
        return None
    return float(sigma)


def _estimate_scale_and_touching(
    residual: np.ndarray,
    noise_work_sigma: float,
    scale_x: float = 1.0,
    scale_y: float = 1.0,
    acf_sigma_work: float | None = None,
) -> tuple[float, float, float, float, float]:
    """Estimate characteristic blob radius, SNR and touching fraction.

    Uses half-maximum component size for robust subpixel/pixel scale estimation:
    raw residual at high SNR (no smoothing bias) and lightly smoothed residual at
    low SNR (noise suppression). Distance-transform peaks guard merged pairs.
    """
    h, w = residual.shape[:2]
    scale_avg = 0.5 * (scale_x + scale_y)
    area_scale = scale_x * scale_y
    if h < 8 or w < 8:
        return 4.0, 5.0, 0.0, 4.0, 0.0
    smooth = cv2.GaussianBlur(residual, (3, 3), 0)
    qs = _quantiles(smooth, [25.0, 75.0, 99.7, 99.9])
    smooth_iqr = float(qs[1] - qs[0]) / 1.349
    smooth_noise = max(smooth_iqr, float(noise_work_sigma) * 0.38, 1.0)
    peak_smooth = max(float(qs[2]), float(qs[3]))
    snr = peak_smooth / smooth_noise
    raw_peak = float(_quantiles(residual, [99.9])[0])
    snr_raw = raw_peak / max(float(noise_work_sigma), 1e-6)

    if snr_raw >= 12.0:
        shape = residual
        shape_noise = max(float(noise_work_sigma), 1.0)
        thresh_val = max(shape_noise * 2.8, raw_peak * 0.25, 4.0)
        use_smooth_peak = False
    else:
        shape = smooth
        shape_noise = smooth_noise
        thresh_val = max(shape_noise * 2.8, peak_smooth * 0.32, 4.0)
        use_smooth_peak = True

    binary = (shape >= thresh_val).astype(np.uint8)
    if cv2.countNonZero(binary) > 0:
        num, labels, stats, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
        radii: list[float] = []
        valid_labels: list[int] = []
        areas_work: list[float] = []
        touching_count = 0
        max_area_frac = 0.15 * h * w
        if num > 1:
            label_ids = np.arange(1, num, dtype=np.int32)
            areas_all = stats[1:, cv2.CC_STAT_AREA].astype(np.float64)
            area_keep = (areas_all >= 2.0) & (areas_all <= max_area_frac)
            kept_labels = label_ids[area_keep].tolist()
            min_peak = max(shape_noise * 2.8, thresh_val * 0.5) if use_smooth_peak else thresh_val * 0.5
            for lbl in kept_labels:
                area_work = float(stats[lbl, cv2.CC_STAT_AREA])
                x, y, bw, bh = (int(v) for v in stats[lbl, :4])
                crop = shape[y : y + bh, x : x + bw]
                comp = labels[y : y + bh, x : x + bw] == lbl
                vals = crop[comp]
                if vals.size == 0:
                    continue
                peak_local = float(vals.max())
                if peak_local < min_peak or peak_local <= 0.0:
                    continue
                half = comp & (crop >= 0.5 * peak_local)
                half_area = float(half.sum())
                if half_area < 2.0:
                    continue
                radius = math.sqrt(half_area / math.pi) * scale_avg
                radii.append(radius)
                valid_labels.append(lbl)
                areas_work.append(area_work)
                if snr >= 8.0 and area_work >= 6.0 and min(bw, bh) >= 3:
                    aspect = max(bw, bh) / max(1, min(bw, bh))
                    fill = area_work / max(1.0, float(bw * bh))
                    if aspect >= 1.28 or fill < 0.50:
                        touching_count += 1
        if radii:
            arr = np.asarray(radii, dtype=np.float64)
            areas_orig = np.asarray(areas_work, dtype=np.float64) * area_scale
            med_area = float(np.median(areas_orig))
            valid_blobs = len(radii)
            large_blobs = 0
            if valid_blobs >= 3:
                large_blobs = int(np.sum((areas_orig >= 1.55 * med_area) & (areas_orig <= 4.0 * med_area)))
            # Distance-transform peaks detect merged components and estimate the
            # local single-particle radius even when several blobs overlap.
            valid_mask = np.isin(labels, valid_labels).astype(np.uint8)
            dist = cv2.distanceTransform(valid_mask, cv2.DIST_L2, 5)
            dilated = cv2.dilate(dist, np.ones((3, 3), np.uint8))
            peak_mask = ((dist >= dilated - 1e-6) & (dist > 0.0)).astype(np.uint8)
            n_peaks, peak_labels, _, peak_centroids = cv2.connectedComponentsWithStats(peak_mask, connectivity=8)
            peak_radii: list[float] = []
            peaks_per_component: dict[int, int] = {}
            for pk in range(1, n_peaks):
                px = int(round(float(peak_centroids[pk][0])))
                py = int(round(float(peak_centroids[pk][1])))
                px = max(0, min(px, peak_labels.shape[1] - 1))
                py = max(0, min(py, peak_labels.shape[0] - 1))
                comp = int(labels[py, px])
                if comp <= 0 or comp not in valid_labels:
                    continue
                if float(stats[comp, cv2.CC_STAT_AREA]) < 6.0:
                    continue
                peak_r = float(dist[py, px]) * scale_avg
                if peak_r < 1.2:
                    continue
                peak_radii.append(peak_r)
                peaks_per_component[comp] = peaks_per_component.get(comp, 0) + 1
            merged_components = sum(1 for c in peaks_per_component.values() if c >= 2)
            touching_frac = float(max(large_blobs, touching_count, merged_components)) / max(1, valid_blobs)
            comp_radius = float(np.median(arr))
            est_radius = comp_radius
            peak_radius = None
            if peak_radii and touching_frac >= 0.2:
                peak_radius = float(np.median(peak_radii))
                est_radius = min(est_radius, peak_radius)
            if acf_sigma_work is not None:
                acf_radius = acf_sigma_work * math.sqrt(2.0 * math.log(2.0)) * scale_avg
                if touching_frac >= 0.25:
                    ratio = acf_radius / max(comp_radius, 1e-6)
                    # Gaussian-like overlapping blobs shrink under ACF relative
                    # to the merged component; flat disks do not.
                    if 0.60 <= ratio <= 0.95:
                        est_radius = acf_radius
                elif snr < 8.0:
                    est_radius = min(max(acf_radius, 0.5 * est_radius), 1.6 * est_radius)
            est_radius = float(np.clip(est_radius, 1.2, 60.0))
            return (
                est_radius,
                float(snr),
                float(min(1.0, touching_frac)),
                float(np.clip(comp_radius, 1.2, 60.0)),
                float(valid_blobs),
            )

    dog_radius = _dog_fallback_radius(smooth, scale_avg)
    radius = float(np.clip(dog_radius, 1.5, 60.0))
    return radius, float(snr), 0.0, radius, 0.0


def analyze_image_profile(
    frames_rgb: Sequence[np.ndarray] | np.ndarray,
    roi: ROI | None = None,
) -> ImageProfile:
    """Extract statistical profile (polarity, illumination, noise, scale) from 1..N frames.

    Computation is performed on a working copy whose max dimension is at most
    ``_PROFILE_MAX_DIM``; pixel-scale outputs are mapped back to original units.
    """
    frame_list = [frames_rgb] if isinstance(frames_rgb, np.ndarray) and frames_rgb.ndim in (2, 3) else list(frames_rgb)
    if not frame_list:
        raise CoreValidationError("analyze_image_profile 至少需要一帧图像")

    original_grays = [_crop_gray(f, roi)[0] for f in frame_list[:3]]
    h, w = original_grays[0].shape[:2]
    work_grays: list[np.ndarray] = []
    scale_x = scale_y = 1.0
    for gray in original_grays:
        work, sx, sy = _downsample_for_profile(gray)
        work_grays.append(work)
        scale_x, scale_y = sx, sy
    scale_avg = 0.5 * (scale_x + scale_y)

    # Noise is estimated on the first frame (central crop inside the estimator)
    # and mapped back to original pixels.
    noise_work, sp_ratio = _estimate_noise_sigma(work_grays[0])
    avg_noise = float(max(0.2, noise_work * scale_avg))
    avg_sp = float(sp_ratio)

    bg_medians: list[float] = []
    pos_strengths: list[float] = []
    neg_strengths: list[float] = []
    pos_residuals: list[np.ndarray] = []
    neg_residuals: list[np.ndarray] = []
    pos_signed: list[np.ndarray] = []
    neg_signed: list[np.ndarray] = []
    wh, ww = work_grays[0].shape[:2]
    bg_k = _odd(max(15, min(61, min(wh, ww) // 4)), minimum=15, maximum=255)
    kernel3 = np.ones((3, 3), np.uint8)
    for gray in work_grays:
        bg_med = float(_quantiles(gray, [50.0])[0])
        bg_medians.append(bg_med)
        bg_field = cv2.GaussianBlur(gray, (bg_k, bg_k), 0).astype(np.float32)
        diff = gray.astype(np.float32) - bg_field
        diff_smooth = cv2.GaussianBlur(diff, (3, 3), 0)
        p50 = float(_quantiles(diff_smooth, [50.0])[0])
        centered = diff_smooth - p50
        pos_peak = float(cv2.morphologyEx(centered, cv2.MORPH_OPEN, kernel3).max())
        neg_peak = float(cv2.morphologyEx(-centered, cv2.MORPH_OPEN, kernel3).max())
        pos_strengths.append(max(0.0, pos_peak))
        neg_strengths.append(max(0.0, neg_peak))
        pos_residuals.append(np.clip(diff, 0.0, 255.0))
        neg_residuals.append(np.clip(-diff, 0.0, 255.0))
        pos_signed.append(diff)
        neg_signed.append(-diff)

    avg_pos = float(np.mean(pos_strengths))
    avg_neg = float(np.mean(neg_strengths))
    avg_bg = float(np.mean(bg_medians))

    if avg_neg > avg_pos * 1.15 or (avg_bg > 155.0 and avg_neg > avg_pos * 0.85):
        polarity: Literal["bright_on_dark", "dark_on_bright"] = "dark_on_bright"
        chosen_residuals = neg_residuals
        chosen_signed = neg_signed
    else:
        polarity = "bright_on_dark"
        chosen_residuals = pos_residuals
        chosen_signed = pos_signed

    # Illumination drift on a coarse grid after clipping extreme foreground tails.
    illum_scores: list[float] = []
    for gray, bg_med in zip(work_grays, bg_medians, strict=False):
        margin = max(20.0, 4.5 * noise_work)
        gray_f = gray.astype(np.float32)
        if polarity == "dark_on_bright":
            clipped = np.maximum(gray_f, float(bg_med) - margin)
        else:
            clipped = np.minimum(gray_f, float(bg_med) + margin)
        ch, cw = clipped.shape[:2]
        if max(ch, cw) > 64:
            ratio = 64.0 / max(ch, cw)
            coarse = cv2.resize(
                clipped,
                (max(4, int(round(cw * ratio))), max(4, int(round(ch * ratio)))),
                interpolation=cv2.INTER_AREA,
            )
        else:
            coarse = clipped
        bg_span = float(np.diff(_quantiles(coarse, [5.0, 95.0]))[0])
        total_span = max(float(np.diff(_quantiles(gray, [1.0, 99.0]))[0]), 10.0)
        illum_ratio = max(bg_span / total_span, bg_span / 80.0)
        illum_scores.append(min(1.0, illum_ratio))
    avg_illum = float(np.max(illum_scores)) if illum_scores else 0.0

    noise_work = avg_noise / scale_avg
    radii: list[float] = []
    snrs: list[float] = []
    touching_fracs: list[float] = []
    comp_radii: list[float] = []
    counts_est: list[float] = []
    for res, signed in zip(chosen_residuals, chosen_signed, strict=False):
        acf_sigma = _acf_sigma(signed)
        r, snr, tfrac, comp_r, count_est = _estimate_scale_and_touching(res, noise_work, scale_x, scale_y, acf_sigma)
        radii.append(r)
        snrs.append(snr)
        touching_fracs.append(tfrac)
        comp_radii.append(comp_r)
        counts_est.append(count_est)

    return ImageProfile(
        width=int(w),
        height=int(h),
        polarity=polarity,
        background_median=round(avg_bg, 2),
        noise_sigma=round(avg_noise, 3),
        illumination_nonuniformity=round(avg_illum, 3),
        estimated_radius_px=round(float(np.median(radii)), 2),
        snr_estimate=round(float(np.median(snrs)), 2),
        salt_pepper_ratio=round(avg_sp, 4),
        touching_fraction=round(float(np.max(touching_fracs)), 3),
        component_radius_px=round(float(np.median(comp_radii)), 2),
        estimated_count=round(float(np.median(counts_est)), 1),
    )


def compile_semantic_to_params(
    semantic: SemanticAnalysisConfig,
    *,
    profile: ImageProfile | None = None,
    base_params: AnalysisParams | None = None,
) -> AnalysisParams:
    """Deterministically compile 5 intuitive semantic controls into standard AnalysisParams."""
    base = base_params.model_copy(deep=True) if base_params is not None else AnalysisParams()
    d_min = max(1.5, float(semantic.diameter_min_px))
    d_max = max(d_min + 1.0, float(semantic.diameter_max_px))
    sens = float(np.clip(semantic.sensitivity, 0.0, 100.0))

    if semantic.polarity == "dark_on_bright":
        invert = True
    elif semantic.polarity == "bright_on_dark":
        invert = False
    elif profile is not None:
        invert = profile.polarity == "dark_on_bright"
    else:
        invert = bool(base.detection.invert)

    # Geometric mean radius for kernel sizing; lower bound for splitting
    r_typ = math.sqrt(d_min * d_max) / 2.0
    r_min = d_min / 2.0
    r_max = d_max / 2.0
    min_area = max(2.0, round(math.pi * (r_min**2) * 0.65, 1))
    split_mult = 3.2 if semantic.split_touching else 1.8
    max_area = max(min_area + 10.0, round(math.pi * (r_max**2) * split_mult, 1))
    split_radius = max(1.5, round(max(r_min * 1.15, min(r_typ, r_max * 0.85)), 1))

    bg_kernel = _odd(max(31, min(251, round(10.0 * r_typ))), minimum=15, maximum=499)
    adaptive_block = _odd(max(15, min(151, round(5.0 * r_typ))), minimum=7, maximum=255)

    # Denoising settings
    if semantic.denoise:
        if profile is not None and (profile.noise_sigma >= 8.0 or profile.salt_pepper_ratio >= 0.01):
            gaussian_blur = 5
            median_blur = 3
            opening_size = 3 if min_area >= 9.0 else 0
        else:
            gaussian_blur = 3
            median_blur = 0
            opening_size = 3 if (profile is not None and profile.noise_sigma >= 4.0 and min_area >= 10.0) else 0
    else:
        gaussian_blur = 0
        median_blur = 0
        opening_size = 0

    # Segmentation mode & sensitivity mapping
    # sensitivity=50 -> neutral; >50 -> more sensitive (lower delta threshold); <50 -> stricter
    delta_norm = (sens - 50.0) / 50.0  # -1.0 (strict) .. +1.0 (sensitive)
    if semantic.uneven_lighting:
        background_correction = True
        if abs(delta_norm) <= 0.15:
            mode = DetectionMode.OTSU
            threshold = 128
            adaptive_c = 2.0
        else:
            mode = DetectionMode.ADAPTIVE
            threshold = int(np.clip(round(128 - delta_norm * 45.0), 15, 240))
            # For adaptive threshold: when invert=False, binary > mean - C (so negative C is stricter);
            # when invert=True, THRESH_BINARY_INV checks pixel < mean - C (so positive C is stricter).
            base_c = -4.0 if not invert else 4.0
            step_c = 5.0 if not invert else -5.0
            adaptive_c = round(base_c + delta_norm * step_c, 2)
    else:
        background_correction = False
        if abs(delta_norm) <= 0.08:
            mode = DetectionMode.OTSU
            threshold = 128
        else:
            mode = DetectionMode.THRESHOLD
            if invert:
                # Dark blobs on bright background: higher threshold includes more dark/gray pixels
                base_t = (profile.background_median - 35.0) if profile is not None else 150.0
                threshold = int(np.clip(round(base_t + delta_norm * 55.0), 10, 245))
            else:
                # Bright blobs on dark background: lower threshold includes dimmer blobs
                base_t = (profile.background_median + 45.0) if profile is not None else 100.0
                threshold = int(np.clip(round(base_t - delta_norm * 55.0), 10, 245))
        adaptive_c = 2.0

    detection = DetectionParams(
        mode=mode,
        threshold=threshold,
        invert=invert,
        apply_hist_eq=False,
        clahe_clip=None,
        gaussian_blur=gaussian_blur,
        median_blur=median_blur,
        bilateral=None,
        background_correction=background_correction,
        background_kernel=bg_kernel,
        opening_size=opening_size,
        closing_size=0,
        min_area=min_area,
        max_area=max_area,
        split_enabled=bool(semantic.split_touching),
        split_radius=split_radius,
        subpixel=True,
        adaptive_block_size=adaptive_block,
        adaptive_c=adaptive_c,
        sobel_kernel_size=base.detection.sobel_kernel_size,
        sobel_threshold=base.detection.sobel_threshold,
        derivative_order=base.detection.derivative_order,
    )

    if semantic.motion_profile == "slow":
        search_radius = max(12.0, round(2.2 * d_max, 1))
        process_noise = 0.3
        prediction: Literal["none", "constant_velocity"] = "constant_velocity"
    elif semantic.motion_profile == "fast":
        search_radius = max(65.0, round(6.5 * d_max, 1))
        process_noise = 3.0
        prediction = "constant_velocity"
    else:
        search_radius = max(35.0, round(4.0 * d_max, 1))
        process_noise = 1.0
        prediction = "constant_velocity"

    max_missing = 30 if semantic.allow_blinking else 5
    min_confirm = 2 if (semantic.denoise and profile is not None and profile.noise_sigma >= 5.0) else 1
    tracking = TrackingParams(
        search_radius_px=search_radius,
        max_missing_frames=max_missing,
        min_confirm_frames=min_confirm,
        prediction=prediction,
        process_noise=process_noise,
        measurement_noise=max(0.5, round(0.15 * r_typ, 2)),
        adaptive_gate=base.tracking.adaptive_gate and prediction == "constant_velocity",
        appearance_weight=base.tracking.appearance_weight,
        stitch_tracklets=base.tracking.stitch_tracklets,
        stitch_max_gap_frames=base.tracking.stitch_max_gap_frames,
    )
    return AnalysisParams(
        schema_version=base.schema_version,
        detection=detection,
        tracking=tracking,
        roi=base.roi,
        frame_range=base.frame_range,
    )


def extract_semantic_from_params(params: AnalysisParams) -> tuple[SemanticAnalysisConfig, bool]:
    """Project full AnalysisParams onto SemanticAnalysisConfig and report whether expert tweaks exist."""
    d = params.detection
    t = params.tracking
    polarity: Literal["auto", "bright_on_dark", "dark_on_bright"] = "dark_on_bright" if d.invert else "bright_on_dark"
    # Invert area formulas: min_area = pi * (d_min/2)^2 * 0.65
    d_min = round(2.0 * math.sqrt(max(1.0, float(d.min_area)) / (math.pi * 0.65)), 1)
    split_mult = 3.2 if d.split_enabled else 1.8
    d_max = round(2.0 * math.sqrt(max(float(d.min_area) + 4.0, float(d.max_area)) / (math.pi * split_mult)), 1)
    d_min = max(1.5, min(d_min, 500.0))
    d_max = max(d_min + 1.0, min(d_max, 1000.0))

    if d.mode == DetectionMode.OTSU:
        sensitivity = 50.0
    elif d.mode == DetectionMode.THRESHOLD:
        if d.invert:
            sensitivity = float(np.clip(50.0 + (d.threshold - 150.0) / 55.0 * 50.0, 0.0, 100.0))
        else:
            sensitivity = float(np.clip(50.0 + (100.0 - d.threshold) / 55.0 * 50.0, 0.0, 100.0))
    elif d.mode == DetectionMode.ADAPTIVE:
        base_c = -4.0 if not d.invert else 4.0
        step_c = 5.0 if not d.invert else -5.0
        sensitivity = float(np.clip(50.0 + ((d.adaptive_c - base_c) / step_c) * 50.0, 0.0, 100.0))
    else:
        sensitivity = 50.0

    uneven_lighting = bool(
        d.background_correction or d.mode == DetectionMode.ADAPTIVE or (d.clahe_clip and d.clahe_clip > 0)
    )
    denoise = bool(
        d.gaussian_blur > 1 or d.median_blur > 1 or d.opening_size > 1 or (d.bilateral and d.bilateral.enabled)
    )
    split_touching = bool(d.split_enabled)

    if t.search_radius_px <= max(22.0, 2.8 * d_max):
        motion: Literal["slow", "medium", "fast"] = "slow"
    elif t.search_radius_px >= max(60.0, 5.5 * d_max):
        motion = "fast"
    else:
        motion = "medium"
    allow_blinking = bool(t.max_missing_frames >= 12)

    semantic = SemanticAnalysisConfig(
        polarity=polarity,
        diameter_min_px=round(d_min, 1),
        diameter_max_px=round(d_max, 1),
        sensitivity=round(sensitivity, 1),
        uneven_lighting=uneven_lighting,
        denoise=denoise,
        split_touching=split_touching,
        motion_profile=motion,
        allow_blinking=allow_blinking,
    )
    recompiled = compile_semantic_to_params(semantic, base_params=params)
    rd = recompiled.detection
    is_custom = (
        d.mode == DetectionMode.GRADIENT
        or bool(d.bilateral and d.bilateral.enabled)
        or d.apply_hist_eq
        or d.closing_size > 1
        or not d.subpixel
        or (d.split_enabled and abs(d.split_radius - rd.split_radius) > max(2.5, 0.35 * rd.split_radius))
    )
    return semantic, bool(is_custom)


def infer_params_from_samples(
    frame_rgb: np.ndarray,
    samples: Sequence[SampleBox],
    *,
    roi: ROI | None = None,
    base_params: AnalysisParams | None = None,
) -> AutoTuneResult:
    """Infer optimal detection & tracking parameters from 1..K user-picked sample boxes."""
    started = time.perf_counter()
    if not samples:
        raise CoreValidationError("至少需要框选一个粒子样本")
    from qtracker.core.image_utils import normalize_to_uint8

    if roi is not None and frame_rgb.dtype != np.uint8:
        h_full, w_full = frame_rgb.shape[:2]
        x0 = max(0, min(int(roi.x), w_full - 1))
        y0 = max(0, min(int(roi.y), h_full - 1))
        x1 = max(x0 + 1, min(int(roi.x1), w_full))
        y1 = max(y0 + 1, min(int(roi.y1), h_full))
        roi_gray, _ = normalize_to_uint8(frame_rgb[y0:y1, x0:x1])
        gray_full = np.full((h_full, w_full), int(np.median(roi_gray)), dtype=np.uint8)
        gray_full[y0:y1, x0:x1] = roi_gray
    else:
        gray_full, _ = normalize_to_uint8(frame_rgb)
    h, w = gray_full.shape[:2]
    profile = analyze_image_profile([frame_rgb], roi=roi)

    pos_samples = [s for s in samples if s.is_positive]
    neg_samples = [s for s in samples if not s.is_positive]
    if not pos_samples:
        pos_samples = list(samples)

    polarities: list[bool] = []
    measured_areas: list[float] = []
    measured_radii: list[float] = []
    local_thresholds: list[float] = []
    local_bg_medians: list[float] = []

    for box in pos_samples:
        bx0 = max(0, min(int(box.x), w - 2))
        by0 = max(0, min(int(box.y), h - 2))
        bx1 = max(bx0 + 2, min(int(box.x + box.w), w))
        by1 = max(by0 + 2, min(int(box.y + box.h), h))
        bw = bx1 - bx0
        bh = by1 - by0
        # Expand an outer ring around the box to sample local background
        pad = max(6, int(round(0.45 * max(bw, bh))))
        rx0 = max(0, bx0 - pad)
        ry0 = max(0, by0 - pad)
        rx1 = min(w, bx1 + pad)
        ry1 = min(h, by1 + pad)

        patch_outer = gray_full[ry0:ry1, rx0:rx1].astype(np.float32)
        ring_mask = np.ones(patch_outer.shape, dtype=bool)
        ring_mask[(by0 - ry0) : (by1 - ry0), (bx0 - rx0) : (bx1 - rx0)] = False
        patch_inner = gray_full[by0:by1, bx0:bx1].astype(np.float32)

        ring_vals = patch_outer[ring_mask] if np.any(ring_mask) else patch_outer.reshape(-1)
        bg_med = float(np.median(ring_vals))
        local_bg_medians.append(bg_med)

        # Compare inner upper/lower quantiles against local background median
        p90 = float(np.percentile(patch_inner, 92))
        p10 = float(np.percentile(patch_inner, 8))
        pos_contrast = max(0.0, p90 - bg_med)
        neg_contrast = max(0.0, bg_med - p10)
        is_dark_blob = neg_contrast > pos_contrast * 1.1
        polarities.append(is_dark_blob)

        # Segment the target blob inside the inner patch
        if is_dark_blob:
            diff_patch = np.clip(bg_med - patch_inner, 0.0, 255.0)
            peak_val = float(np.percentile(diff_patch, 96))
            half_t = max(4.0, 0.42 * peak_val)
            local_mask = (diff_patch >= half_t).astype(np.uint8) * 255
            local_thresholds.append(float(bg_med - half_t))
        else:
            diff_patch = np.clip(patch_inner - bg_med, 0.0, 255.0)
            peak_val = float(np.percentile(diff_patch, 96))
            half_t = max(4.0, 0.42 * peak_val)
            local_mask = (diff_patch >= half_t).astype(np.uint8) * 255
            local_thresholds.append(float(bg_med + half_t))

        num, labels, stats, centroids = cv2.connectedComponentsWithStats(local_mask, connectivity=8)
        best_area = 0.0
        best_dist = 1e9
        icx, icy = bw / 2.0, bh / 2.0
        for lbl in range(1, num):
            a = float(stats[lbl, cv2.CC_STAT_AREA])
            if a < 2.0:
                continue
            cx, cy = float(centroids[lbl][0]), float(centroids[lbl][1])
            dist = math.hypot(cx - icx, cy - icy) - 0.1 * math.sqrt(a)
            if dist < best_dist:
                best_dist = dist
                best_area = a
        if best_area <= 0.0:
            best_area = max(4.0, float(bw * bh) * 0.2)
        measured_areas.append(best_area)
        measured_radii.append(math.sqrt(best_area / math.pi))

    invert = sum(1 for p in polarities if p) > len(polarities) / 2.0
    a_min_sample = float(min(measured_areas))
    a_max_sample = float(max(measured_areas))
    r_med = float(np.median(measured_radii))

    # Tight area bounds around the picked sample sizes so mixed-size scenes isolate the chosen class
    min_area = max(2.0, round(0.42 * a_min_sample, 1))
    max_area = max(min_area + 6.0, round(2.15 * a_max_sample, 1))

    # If negative samples were provided, check their area/contrast to tighten thresholds or area bounds
    for nbox in neg_samples:
        nx0 = max(0, min(int(nbox.x), w - 2))
        ny0 = max(0, min(int(nbox.y), h - 2))
        nx1 = max(nx0 + 2, min(int(nbox.x + nbox.w), w))
        ny1 = max(ny0 + 2, min(int(nbox.y + nbox.h), h))
        npatch = gray_full[ny0:ny1, nx0:nx1].astype(np.float32)
        bg_med = float(np.mean(local_bg_medians)) if local_bg_medians else profile.background_median
        ndiff = np.clip((bg_med - npatch) if invert else (npatch - bg_med), 0.0, 255.0)
        n_area = float(np.sum(ndiff > max(6.0, 0.35 * float(np.max(ndiff)))))
        if n_area < a_min_sample * 0.75:
            min_area = max(min_area, round(min(a_min_sample * 0.8, n_area * 1.35), 1))
        elif n_area > a_max_sample * 1.35:
            max_area = min(max_area, round(max(a_max_sample * 1.25, n_area * 0.75), 1))

    bg_spread = (max(local_bg_medians) - min(local_bg_medians)) if len(local_bg_medians) >= 2 else 0.0
    uneven = bool(profile.illumination_nonuniformity >= 0.22 or bg_spread > 20.0)
    bg_kernel = _odd(max(31, round(10.0 * r_med)), minimum=15, maximum=255)

    # Determine optimal threshold on the prepared grayscale image
    work_gray = _crop_gray(frame_rgb, roi)[0]
    if uneven:
        work_gray = background_correct(work_gray, bg_kernel)
    if profile.noise_sigma >= 3.5:
        work_gray = cv2.GaussianBlur(work_gray, (3, 3), 0)

    # Measure sample contrast on work_gray directly
    ox = roi.x if roi is not None else 0
    oy = roi.y if roi is not None else 0
    wh, ww = work_gray.shape[:2]
    sample_thresh_vals: list[float] = []
    for box in pos_samples:
        bx0 = max(0, min(int(box.x - ox), ww - 2))
        by0 = max(0, min(int(box.y - oy), wh - 2))
        bx1 = max(bx0 + 2, min(int(box.x + box.w - ox), ww))
        by1 = max(by0 + 2, min(int(box.y + box.h - oy), wh))
        patch = work_gray[by0:by1, bx0:bx1].astype(np.float32)
        bg_v = float(np.median(work_gray))
        if invert:
            p_peak = float(np.percentile(patch, 8))
            sample_thresh_vals.append(bg_v - 0.45 * (bg_v - p_peak))
        else:
            p_peak = float(np.percentile(patch, 92))
            sample_thresh_vals.append(bg_v + 0.45 * (p_peak - bg_v))

    threshold_val = int(np.clip(round(float(np.median(sample_thresh_vals))), 8, 248))

    detection = DetectionParams(
        mode=DetectionMode.THRESHOLD,
        threshold=threshold_val,
        invert=invert,
        apply_hist_eq=False,
        clahe_clip=None,
        gaussian_blur=3 if profile.noise_sigma >= 1.5 else 0,
        median_blur=3 if profile.salt_pepper_ratio >= 0.01 else 0,
        bilateral=None,
        background_correction=uneven,
        background_kernel=bg_kernel,
        opening_size=0,
        closing_size=0,
        min_area=min_area,
        max_area=max_area,
        split_enabled=bool(profile.touching_fraction >= 0.18),
        split_radius=max(1.5, round(0.95 * r_med, 1)),
        subpixel=True,
        adaptive_block_size=_odd(max(15, round(5.0 * r_med))),
        adaptive_c=2.0,
    )
    d_est = 2.0 * r_med
    base = base_params.model_copy(deep=True) if base_params is not None else AnalysisParams()
    tracking = TrackingParams(
        search_radius_px=max(20.0, round(4.5 * d_est, 1)),
        max_missing_frames=25,
        min_confirm_frames=2 if profile.noise_sigma >= 6.0 else 1,
        prediction="constant_velocity",
        process_noise=1.0,
        measurement_noise=max(0.5, round(0.15 * r_med, 2)),
        adaptive_gate=base.tracking.adaptive_gate,
        appearance_weight=base.tracking.appearance_weight,
        stitch_tracklets=base.tracking.stitch_tracklets,
        stitch_max_gap_frames=base.tracking.stitch_max_gap_frames,
    )
    params = AnalysisParams(
        schema_version=base.schema_version,
        detection=detection,
        tracking=tracking,
        roi=roi if roi is not None else base.roi,
        frame_range=base.frame_range,
    )
    semantic, _ = extract_semantic_from_params(params)
    preview = DetectionPipeline(detection).preview(frame_rgb, 0, roi=roi)
    hints = diagnose_preview(preview, params, work_gray)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    pol_text = "亮背景暗色粒子" if invert else "暗背景亮色粒子"
    summary = (
        f"已根据样本锁定：{pol_text}，直径约 {2.0 * math.sqrt(min_area / math.pi):.1f}~"
        f"{2.0 * math.sqrt(max_area / math.pi):.1f} px（面积 {min_area:.0f}~{max_area:.0f} px²），"
        f"当前帧检出 {len(preview.detections)} 个目标"
    )
    return AutoTuneResult(
        params=params,
        semantic=semantic,
        profile=profile,
        score=0.9,
        summary=summary,
        elapsed_ms=elapsed_ms,
        preview_count=len(preview.detections),
        hints=tuple(hints),
    )


def _evaluate_candidate_frames(
    det_params: DetectionParams,
    frames_rgb: Sequence[np.ndarray],
    frame_indices: Sequence[int] | None,
    roi: ROI | None,
) -> tuple[list[DetectionFrame], list[dict[str, int]], list[float]]:
    """Run a candidate on given frames, preserving true frame indices when available."""
    pipeline = DetectionPipeline(det_params)
    det_frames: list[DetectionFrame] = []
    counts_list: list[dict[str, int]] = []
    fg_ratios: list[float] = []
    indices = list(frame_indices) if frame_indices is not None else list(range(len(frames_rgb)))
    if len(indices) < len(frames_rgb):
        indices.extend(range(len(indices), len(frames_rgb)))
    for idx, frame in zip(indices, frames_rgb, strict=False):
        prev = pipeline.preview(frame, int(idx), roi=roi, diagnose=False)
        det_frames.append(prev.detections)
        counts_list.append(prev.counts)
        if roi is not None:
            region_size = max(1, int(roi.w) * int(roi.h))
        else:
            region_size = max(1, int(frame.shape[0]) * int(frame.shape[1]))
        fg_ratios.append(float(prev.counts.get("foreground_pixels", 0)) / float(region_size))
    return det_frames, counts_list, fg_ratios


def _score_detections(
    det_params: DetectionParams,
    det_frames: Sequence[DetectionFrame],
    counts_list: Sequence[dict[str, int]],
    fg_ratios: Sequence[float],
    profile: ImageProfile,
) -> float:
    """Score candidate detections with unsupervised quality metric Q."""
    counts_per_frame = [len(d) for d in det_frames]
    mean_count = float(np.mean(counts_per_frame)) if counts_per_frame else 0.0
    max_fg_ratio = float(np.max(fg_ratios)) if fg_ratios else 0.0

    # Extreme failure penalty
    if mean_count < 0.5 or max_fg_ratio > 0.35 or mean_count > 2500:
        return 0.0

    # 1. Rejection / noise ratio score: good thresholds don't generate massive
    # rejected/fragmented components or repeated split failures.
    total_valid = sum(counts_per_frame)
    total_small_rej = sum(c.get("rejected_too_small", 0) for c in counts_list)
    total_large_rej = sum(c.get("rejected_too_large", 0) for c in counts_list)
    total_split_failed = sum(c.get("split_failed", 0) for c in counts_list)
    cleanliness = total_valid / max(
        1.0,
        total_valid + 1.2 * total_small_rej + 1.8 * total_large_rej + 0.8 * total_split_failed,
    )

    # 2. Size cohesion score: areas should cluster around expected scale, not pile up on min_area
    all_areas = np.concatenate([d.areas for d in det_frames if len(d) > 0])
    if all_areas.size == 0:
        return 0.0
    med_area = float(np.median(all_areas))
    if profile.noise_sigma >= 8.0:
        r_expected = max(profile.estimated_radius_px, 2.3)
    elif profile.noise_sigma >= 4.0:
        r_expected = max(profile.estimated_radius_px, 2.0)
    else:
        r_expected = max(profile.estimated_radius_px, 1.0)
    # Threshold masks typically cover the lower-contrast Gaussian wings; using
    # ~1.8x the half-maximum area avoids preferring over-tight masks that bias
    # subpixel localization on high-SNR frames.
    area_target_factor = 1.8 if profile.noise_sigma < 4.0 else 1.0
    expected_area = math.pi * (r_expected**2) * area_target_factor
    scale_match = math.exp(-abs(math.log(max(2.0, med_area) / max(2.0, expected_area))) * 0.45)

    # Check pile-up right at min_area (classic sign of noise leakage)
    near_min_frac = float(np.mean(all_areas <= det_params.min_area * 1.25))
    size_cohesion = (1.0 - 0.65 * near_min_frac) * scale_match

    # 3. Temporal stability across sampled frames
    if len(counts_per_frame) >= 2:
        diffs = [abs(a - b) / max(a, b, 1) for a, b in zip(counts_per_frame[:-1], counts_per_frame[1:], strict=False)]
        temporal_score = max(0.0, 1.0 - float(np.mean(diffs)))
    else:
        temporal_score = 0.85

    # 4. Foreground fraction sanity
    fg_penalty = 0.0 if max_fg_ratio <= 0.12 else (max_fg_ratio - 0.12) * 2.5

    # 5. Failed split attempts on oversized components usually mean close
    # particles are still merged; penalize such candidates. A touching profile
    # with zero successful splits is also penalized (under-splitting).
    split_penalty = 0.0
    total_splits = sum(max(0, int(c.get("split", 0))) for c in counts_list)
    if det_params.split_enabled:
        total_components = sum(max(0, int(c.get("components", 0))) for c in counts_list)
        if total_components > 0 and total_split_failed > 0:
            split_penalty = 0.20 * (total_split_failed / total_components)
    if profile.touching_fraction >= 0.25 and det_params.split_enabled and total_splits == 0:
        split_penalty += 0.30

    # 6. Contrast over background/noise: suppresses low-threshold noise floors
    # that look clean by component counts but sit barely above the background.
    all_intervals = np.concatenate([d.intensities for d in det_frames if len(d) > 0])
    median_intensity = float(np.median(all_intervals)) if all_intervals.size else 0.0
    noise_scale = max(1.0, float(profile.noise_sigma) * 1.2)
    contrast_score = float(np.clip(abs(median_intensity - float(profile.background_median)) / noise_scale, 0.0, 1.0))

    q = (
        0.30 * cleanliness
        + 0.26 * size_cohesion
        + 0.14 * temporal_score
        + 0.30 * contrast_score
        - fg_penalty
        - split_penalty
    )
    return float(np.clip(q, 0.0, 1.0))


def _score_candidate(
    det_params: DetectionParams,
    frames_rgb: Sequence[np.ndarray],
    roi: ROI | None,
    profile: ImageProfile,
    frame_indices: Sequence[int] | None = None,
) -> tuple[float, list[DetectionFrame], list[dict[str, int]]]:
    """Evaluate a candidate DetectionParams across sampled frames using unsupervised quality metric Q."""
    det_frames, counts_list, fg_ratios = _evaluate_candidate_frames(det_params, frames_rgb, frame_indices, roi)
    q = _score_detections(det_params, det_frames, counts_list, fg_ratios, profile)
    return q, det_frames, counts_list


def _estimate_tracking_from_detections(
    det_frames: Sequence[DetectionFrame],
    profile: ImageProfile,
) -> TrackingParams:
    """Estimate tracking parameters from frame-to-frame nearest-neighbor displacements."""
    r = max(1.5, profile.estimated_radius_px)
    displacements: list[float] = []
    inter_particle_dists: list[float] = []

    for d in det_frames:
        if len(d) >= 2:
            pts = np.column_stack((d.xs, d.ys))
            tree = cKDTree(pts)
            dists, _ = tree.query(pts, k=min(2, len(pts)))
            if dists.ndim == 2 and dists.shape[1] >= 2:
                inter_particle_dists.extend(dists[:, 1].tolist())

    for d_prev, d_cur in zip(det_frames[:-1], det_frames[1:], strict=False):
        if len(d_prev) == 0 or len(d_cur) == 0:
            continue
        frame_gap = max(1, abs(int(d_cur.frame) - int(d_prev.frame)))
        if frame_gap > 5:
            continue
        pts_prev = np.column_stack((d_prev.xs, d_prev.ys))
        pts_cur = np.column_stack((d_cur.xs, d_cur.ys))
        tree = cKDTree(pts_cur)
        dists, _ = tree.query(pts_prev, k=1)
        per_frame = np.asarray(dists, dtype=np.float64) / float(frame_gap)
        valid = per_frame[per_frame <= max(profile.width, profile.height) * 0.25]
        if valid.size:
            displacements.extend(valid.tolist())

    if displacements:
        d95 = float(np.percentile(displacements, 95))
        search_radius = max(15.0, 2.5 * d95, 3.5 * r)
    else:
        search_radius = max(25.0, 6.0 * r)

    if inter_particle_dists:
        med_inter = float(np.median(inter_particle_dists))
        search_radius = min(search_radius, max(15.0, 1.25 * med_inter))

    search_radius = float(np.clip(round(search_radius, 1), 10.0, max(30.0, min(profile.width, profile.height) / 3.0)))
    high_noise = profile.noise_sigma >= 4.5 or profile.salt_pepper_ratio >= 0.008
    min_confirm = 2 if high_noise else 1

    return TrackingParams(
        search_radius_px=search_radius,
        max_missing_frames=25,
        min_confirm_frames=min_confirm,
        prediction="constant_velocity",
        process_noise=1.0,
        measurement_noise=max(0.5, round(0.15 * r, 2)),
    )


def autotune_parameters(
    frames_rgb: Sequence[np.ndarray] | np.ndarray,
    *,
    roi: ROI | None = None,
    samples: Sequence[SampleBox] | None = None,
    base_params: AnalysisParams | None = None,
    frame_indices: Sequence[int] | None = None,
) -> AutoTuneResult:
    """Automatically infer optimal detection & tracking parameters from sampled video frames.

    High-resolution frames (>1280 px) are downscaled for fast candidate evaluation and
    resulting geometry parameters are scaled back to original pixel units.
    """
    frame_list = [frames_rgb] if isinstance(frames_rgb, np.ndarray) and frames_rgb.ndim in (2, 3) else list(frames_rgb)
    if not frame_list:
        raise CoreValidationError("autotune_parameters 至少需要一帧图像")
    if any(not isinstance(f, np.ndarray) for f in frame_list):
        raise CoreValidationError("autotune 输入必须全部是 numpy 数组")
    if not samples and any(f.dtype != np.uint8 for f in frame_list):
        from qtracker.core.image_utils import normalize_to_uint8

        normalized: list[np.ndarray] = []
        for frame in frame_list:
            if roi is not None:
                h, w = frame.shape[:2]
                x0 = max(0, min(int(roi.x), w - 1))
                y0 = max(0, min(int(roi.y), h - 1))
                x1 = max(x0 + 1, min(int(roi.x1), w))
                y1 = max(y0 + 1, min(int(roi.y1), h))
                gray, _ = normalize_to_uint8(frame[y0:y1, x0:x1])
                full = np.full((h, w), int(np.median(gray)), dtype=np.uint8)
                full[y0:y1, x0:x1] = gray
                normalized.append(full)
            else:
                normalized.append(normalize_to_uint8(frame)[0])
        frame_list = normalized

    # Sample-driven inference operates on small local boxes and is already fast.
    if samples:
        return _autotune_native(
            frame_list,
            roi=roi,
            samples=samples,
            base_params=base_params,
            frame_indices=frame_indices,
        )

    # Determine effective working image size (ROI crop if provided)
    if roi is not None:
        ref = frame_list[0]
        h_full, w_full = ref.shape[:2]
        work_w = max(1, min(int(roi.w), w_full - int(roi.x)))
        work_h = max(1, min(int(roi.h), h_full - int(roi.y)))
    else:
        work_h, work_w = frame_list[0].shape[:2]
    max_dim = max(work_w, work_h)
    downscale = int(math.ceil(max_dim / 640.0)) if max_dim > 640 else 1
    if downscale <= 1:
        return _autotune_native(
            frame_list,
            roi=roi,
            samples=None,
            base_params=base_params,
            frame_indices=frame_indices,
        )

    scaled_frames: list[np.ndarray] = []
    for frame in frame_list:
        crop = frame[int(roi.y) : int(roi.y1), int(roi.x) : int(roi.x1)] if roi is not None else frame
        ch, cw = crop.shape[:2]
        nw = max(8, int(round(cw / downscale)))
        nh = max(8, int(round(ch / downscale)))
        scaled_frames.append(cv2.resize(crop, (nw, nh), interpolation=cv2.INTER_AREA))

    native = _autotune_native(
        scaled_frames,
        roi=None,
        samples=None,
        base_params=base_params,
        frame_indices=frame_indices,
    )
    d = native.params.detection
    t = native.params.tracking
    k = float(downscale)

    def scale_kernel(value: int, *, allow_zero: bool = False) -> int:
        if allow_zero and value <= 1:
            return 0
        return _odd(max(3, int(round(value * k))))

    scaled_detection = d.model_copy(
        update={
            "min_area": max(2.0, round(d.min_area * k * k, 1)),
            "max_area": max(
                max(2.0, round(d.min_area * k * k, 1)) + 10.0,
                round(d.max_area * k * k, 1),
            ),
            "split_radius": max(1.5, round(d.split_radius * k, 1)),
            "background_kernel": scale_kernel(d.background_kernel),
            "adaptive_block_size": scale_kernel(d.adaptive_block_size),
            "sobel_kernel_size": scale_kernel(d.sobel_kernel_size),
            "gaussian_blur": scale_kernel(d.gaussian_blur, allow_zero=True),
            "median_blur": scale_kernel(d.median_blur, allow_zero=True),
            "opening_size": scale_kernel(d.opening_size, allow_zero=True),
            "closing_size": scale_kernel(d.closing_size, allow_zero=True),
        }
    )
    scaled_tracking = t.model_copy(
        update={
            "search_radius_px": max(10.0, round(t.search_radius_px * k, 1)),
            "measurement_noise": max(0.0001, round(t.measurement_noise * k, 3)),
        }
    )
    scaled_params = native.params.model_copy(
        update={
            "detection": scaled_detection,
            "tracking": scaled_tracking,
            "roi": roi,
        }
    )
    scaled_profile = replace(
        native.profile,
        width=int(work_w),
        height=int(work_h),
        estimated_radius_px=round(native.profile.estimated_radius_px * k, 2),
        component_radius_px=round(native.profile.component_radius_px * k, 2),
    )
    scaled_semantic = replace(
        native.semantic,
        diameter_min_px=round(native.semantic.diameter_min_px * k, 1),
        diameter_max_px=round(native.semantic.diameter_max_px * k, 1),
    )
    # Evaluate final scaled parameters on the original resolution reference frame
    first_index = int(frame_indices[0]) if frame_indices else 0
    preview = DetectionPipeline(scaled_detection).preview(frame_list[0], first_index, roi=roi)
    preview_count = len(preview.detections)
    hints = tuple(preview.diagnostics or ())
    summary = f"智能推荐，当前帧检出 {preview_count} 个目标"
    return AutoTuneResult(
        params=scaled_params,
        semantic=scaled_semantic,
        profile=scaled_profile,
        score=native.score,
        summary=summary,
        elapsed_ms=native.elapsed_ms,
        preview_count=preview_count,
        hints=hints,
    )


def _autotune_native(
    frame_list: list[np.ndarray],
    *,
    roi: ROI | None = None,
    samples: Sequence[SampleBox] | None = None,
    base_params: AnalysisParams | None = None,
    frame_indices: Sequence[int] | None = None,
) -> AutoTuneResult:
    """Native-resolution auto-tuning implementation called by autotune_parameters."""
    started = time.perf_counter()
    if not frame_list:
        raise CoreValidationError("autotune_parameters 至少需要一帧图像")

    if samples:
        return infer_params_from_samples(frame_list[0], samples, roi=roi, base_params=base_params)

    profile = analyze_image_profile(frame_list, roi=roi)
    invert = profile.polarity == "dark_on_bright"
    r = max(1.0, profile.estimated_radius_px)
    uneven = profile.illumination_nonuniformity >= 0.20
    high_noise = profile.noise_sigma >= 4.0
    very_high_noise = profile.noise_sigma >= 8.0 or profile.salt_pepper_ratio >= 0.008
    has_touching = profile.touching_fraction >= 0.25

    r_area = max(r, 2.3 if very_high_noise else (2.0 if high_noise else r))
    min_area = max(1.0, round(math.pi * (r_area**2) * (0.70 if high_noise else 0.38), 1))
    area_mult = 5.5 if (has_touching or high_noise) else 3.2
    max_area = max(min_area + 4.0, round(math.pi * (r_area**2) * area_mult, 1))
    r_split = profile.component_radius_px if profile.component_radius_px > 0 else r
    split_radius = max(2.0, round(r_split * (0.85 if has_touching else 0.92), 1))
    bg_kernel = _odd(max(31, min(251, round(10.0 * r))), minimum=15, maximum=499)
    adaptive_block = _odd(max(15, min(151, round(5.5 * r))), minimum=7, maximum=255)

    g_blur = 5 if very_high_noise else (3 if profile.noise_sigma >= 1.2 else 0)
    m_blur = 3 if very_high_noise else 0
    open_k = 3 if high_noise else 0

    # Prepare one reference gray frame to compute robust statistical threshold
    ref_gray = _crop_gray(frame_list[0], roi)[0]
    work_gray = background_correct(ref_gray, bg_kernel) if uneven else ref_gray.copy()
    if m_blur > 1:
        work_gray = cv2.medianBlur(work_gray, m_blur)
    if g_blur > 1:
        work_gray = cv2.GaussianBlur(work_gray, (g_blur, g_blur), 0)

    w_med = float(np.median(work_gray))
    w_mad = float(np.median(np.abs(work_gray.astype(np.float32) - w_med)))
    w_std = max(1.5, 1.4826 * w_mad)
    k_sigma = 4.2 if high_noise else 3.4
    if invert:
        w_min = float(np.percentile(work_gray, 0.3))
        stat_thresh = int(np.clip(round(min(w_med - k_sigma * w_std, w_med - 0.38 * (w_med - w_min))), 10, 245))
    else:
        w_max = float(np.percentile(work_gray, 99.7))
        stat_thresh = int(np.clip(round(max(w_med + k_sigma * w_std, w_med + 0.38 * (w_max - w_med))), 10, 245))

    common = {
        "invert": invert,
        "apply_hist_eq": False,
        "clahe_clip": None,
        "gaussian_blur": g_blur,
        "median_blur": m_blur,
        "bilateral": None,
        "background_kernel": bg_kernel,
        "opening_size": open_k,
        "closing_size": 0,
        "min_area": min_area,
        "max_area": max_area,
        "split_enabled": has_touching,
        "split_radius": split_radius,
        "subpixel": True,
        "adaptive_block_size": adaptive_block,
    }

    # Contrast thresholds between background and foreground peak help separate
    # close particles whose low-threshold masks would bridge together.
    if invert:
        w_peak = float(np.percentile(work_gray, 0.1))
        contrast_span = max(0.0, w_med - w_peak)
    else:
        w_peak = float(np.percentile(work_gray, 99.9))
        contrast_span = max(0.0, w_peak - w_med)

    contrast_thresholds: list[int] = []
    if contrast_span >= 8.0:
        for frac in (0.45, 0.62, 0.80):
            if invert:
                t = int(np.clip(round(w_med - frac * contrast_span), 10, 245))
            else:
                t = int(np.clip(round(w_med + frac * contrast_span), 10, 245))
            if t != stat_thresh and all(abs(t - existing) > 3 for existing in contrast_thresholds):
                contrast_thresholds.append(t)

    if very_high_noise:
        # Heavy-noise matched-filter candidates: stronger Gaussian blur,
        # optional median suppression and morphological opening, with noise-
        # calibrated thresholds in the smoothed frame's std units. Keep the
        # pool small/cheap (one Otsu fallback).
        candidates = []
        for g_b, m_b, op, k in (
            (7, 0, 3, 2.0),
            (7, 0, 3, 2.4),
            (7, 0, 3, 2.8),
            (5, 3, 3, 2.4),
        ):
            if invert:
                t = int(np.clip(round(w_med - k * w_std), 10, 245))
            else:
                t = int(np.clip(round(w_med + k * w_std), 10, 245))
            if any(
                abs(t - c.threshold) <= 1
                and c.mode == DetectionMode.THRESHOLD
                and c.gaussian_blur == g_b
                and c.median_blur == m_b
                and c.opening_size == op
                for c in candidates
            ):
                continue
            candidates.append(
                DetectionParams(
                    mode=DetectionMode.THRESHOLD,
                    threshold=t,
                    background_correction=uneven,
                    adaptive_c=2.0,
                    **{
                        **common,
                        "gaussian_blur": g_b,
                        "median_blur": m_b,
                        "opening_size": op,
                    },
                )
            )
        candidates.append(
            DetectionParams(
                mode=DetectionMode.OTSU,
                threshold=stat_thresh,
                background_correction=uneven,
                adaptive_c=2.0,
                **common,
            )
        )
    else:
        candidates = [
            # Statistical sigma/contrast threshold (with background correction if uneven)
            DetectionParams(
                mode=DetectionMode.THRESHOLD,
                threshold=stat_thresh,
                background_correction=uneven,
                adaptive_c=2.0,
                **common,
            ),
            # Otsu (with background correction if uneven)
            DetectionParams(
                mode=DetectionMode.OTSU,
                threshold=stat_thresh,
                background_correction=uneven,
                adaptive_c=2.0,
                **common,
            ),
            # Adaptive threshold
            DetectionParams(
                mode=DetectionMode.ADAPTIVE,
                threshold=stat_thresh,
                background_correction=False,
                adaptive_c=(5.0 if invert else -5.0),
                **common,
            ),
        ]
        for t in contrast_thresholds:
            candidates.append(
                DetectionParams(
                    mode=DetectionMode.THRESHOLD,
                    threshold=t,
                    background_correction=uneven,
                    adaptive_c=2.0,
                    **common,
                )
            )

    low_snr_heavy: DetectionParams | None = None
    if very_high_noise:
        heavy_k = 2.4
        if invert:
            heavy_t = int(np.clip(round(w_med - heavy_k * w_std), 10, 245))
        else:
            heavy_t = int(np.clip(round(w_med + heavy_k * w_std), 10, 245))
        low_snr_heavy = DetectionParams(
            mode=DetectionMode.THRESHOLD,
            threshold=heavy_t,
            invert=invert,
            apply_hist_eq=False,
            clahe_clip=None,
            gaussian_blur=7,
            median_blur=0,
            bilateral=None,
            background_correction=uneven,
            background_kernel=bg_kernel,
            opening_size=3,
            closing_size=0,
            min_area=min_area,
            max_area=max_area,
            split_enabled=False,
            split_radius=split_radius,
            subpixel=True,
            adaptive_block_size=adaptive_block,
            adaptive_c=2.0,
        )

    eval_frames = frame_list[:3]
    if frame_indices:
        eval_indices = [int(i) for i in frame_indices[: len(eval_frames)]]
    else:
        eval_indices = list(range(len(eval_frames)))

    # When SNR is extremely low, a noise-calibrated matched-filter hypothesis
    # (heavy smoothing + opening + 2.4 sigma threshold) is more reliable than
    # ranking thresholds by unsupervised scores; use it when it yields detections.
    forced_heavy: tuple[DetectionParams, list[DetectionFrame], list[dict[str, int]], list[float], float] | None = None
    if low_snr_heavy is not None:
        h_dets, h_counts, h_fg = _evaluate_candidate_frames(low_snr_heavy, eval_frames, eval_indices, roi)
        if h_dets and len(h_dets[0]) > 0:
            h_score = _score_detections(low_snr_heavy, h_dets, h_counts, h_fg, profile)
            forced_heavy = (low_snr_heavy, h_dets, h_counts, h_fg, h_score)

    if forced_heavy is not None:
        best_det, best_dets, _h_counts, _h_fg, best_score = forced_heavy
    else:
        # Two-stage search: score all candidates on the reference frame, then
        # verify top-3 on the remaining sampled frames.
        prelim: list[tuple[float, DetectionParams, list[DetectionFrame], list[dict[str, int]], list[float]]] = []
        for cand in candidates:
            dets, counts_list, fg_ratios = _evaluate_candidate_frames(cand, eval_frames[:1], eval_indices[:1], roi)
            score = _score_detections(cand, dets, counts_list, fg_ratios, profile)
            prelim.append((score, cand, dets, counts_list, fg_ratios))
        prelim.sort(key=lambda item: item[0], reverse=True)
        finalists = prelim[:3]

        best_det = candidates[0]
        best_score = -1.0
        best_dets: list[DetectionFrame] = []
        for score, cand, dets0, counts0, fg0 in finalists:
            det_frames = list(dets0)
            counts_all = list(counts0)
            fg_all = list(fg0)
            if len(eval_frames) > 1:
                dets_rest, counts_rest, fg_rest = _evaluate_candidate_frames(
                    cand, eval_frames[1:], eval_indices[1:], roi
                )
                det_frames.extend(dets_rest)
                counts_all.extend(counts_rest)
                fg_all.extend(fg_rest)
                score = _score_detections(cand, det_frames, counts_all, fg_all, profile)
            if score > best_score:
                best_score = score
                best_det = cand
                best_dets = det_frames

    # Post-check: enable/repair splitting when detections look merged or oversized.
    nonempty_areas = [d.areas for d in best_dets if len(d) > 0]
    all_areas = np.concatenate(nonempty_areas) if nonempty_areas else np.empty(0, dtype=np.float32)
    if forced_heavy is None and all_areas.size >= 2 and not best_det.split_enabled:
        med_a = float(np.median(all_areas))
        expected_area = math.pi * (profile.estimated_radius_px**2)
        if np.any(all_areas >= 1.75 * med_a) or med_a >= 1.45 * expected_area:
            single_r = min(
                math.sqrt(float(np.percentile(all_areas, 35)) / math.pi),
                max(1.5, profile.estimated_radius_px),
            )
            split_cand = best_det.model_copy(
                update={
                    "split_enabled": True,
                    "split_radius": max(2.0, round(single_r * 0.92, 1)),
                    "max_area": max(best_det.max_area, round(med_a * 3.5, 1)),
                }
            )
            split_score, split_dets, _ = _score_candidate(
                split_cand, eval_frames, roi, profile, frame_indices=eval_indices
            )
            if sum(len(d) for d in split_dets) > sum(len(d) for d in best_dets):
                best_det = split_cand
                best_dets = split_dets
                best_score = max(best_score, split_score)

    tracking = _estimate_tracking_from_detections(best_dets, profile)
    base = base_params.model_copy(deep=True) if base_params is not None else AnalysisParams()
    params = AnalysisParams(
        schema_version=base.schema_version,
        detection=best_det,
        tracking=tracking,
        roi=roi if roi is not None else base.roi,
        frame_range=base.frame_range,
    )
    semantic, _ = extract_semantic_from_params(params)
    first_index = eval_indices[0] if eval_indices else 0
    preview = DetectionPipeline(best_det).preview(frame_list[0], first_index, roi=roi)
    hints = diagnose_preview(preview, params, work_gray)
    elapsed_ms = (time.perf_counter() - started) * 1000.0

    summary = f"智能推荐，当前帧检出 {len(preview.detections)} 个目标"

    return AutoTuneResult(
        params=params,
        semantic=semantic,
        profile=profile,
        score=round(max(0.0, best_score), 3),
        summary=summary,
        elapsed_ms=elapsed_ms,
        preview_count=len(preview.detections),
        hints=tuple(hints),
    )


def diagnose_preview(
    preview: DetectionPreview,
    params: AnalysisParams,
    gray_frame: np.ndarray | None = None,
) -> list[DiagnosticHint]:
    """Generate actionable, plain-language diagnostic hints from a single-frame preview."""
    hints: list[DiagnosticHint] = []
    d = params.detection
    counts = preview.counts or {}
    n_det = len(preview.detections)
    n_comp = int(counts.get("components", 0))
    rej_small = int(counts.get("rejected_too_small", counts.get("rejected_area", 0)))
    rej_large = int(counts.get("rejected_too_large", 0))
    fg_ratio = 0.0
    if gray_frame is not None and isinstance(gray_frame, np.ndarray) and gray_frame.dtype != np.uint8:
        from qtracker.core.image_utils import normalize_to_uint8

        gray_frame = normalize_to_uint8(gray_frame)[0]
    if preview.mask is not None and preview.mask.size > 0:
        fg_pixels = counts.get("foreground_pixels")
        if fg_pixels is None:
            fg_pixels = int(cv2.countNonZero(preview.mask)) if preview.mask.ndim == 2 else 0
        fg_ratio = float(fg_pixels) / float(preview.mask.size)

    # Case 1: Massive foreground mask saturation (> 30% of image is white)
    if fg_ratio > 0.30:
        fixed_d = d.model_copy(
            update={
                "mode": DetectionMode.OTSU,
                "background_correction": True,
            }
        )
        hints.append(
            DiagnosticHint(
                code="mask_saturated",
                severity="warning",
                message=f"当前分割掩膜覆盖了 {fg_ratio * 100:.0f}% 的画面背景，可能是阈值过松、明暗极性反了或光照不均。",
                action_label="启用背景校正与自动阈值",
                suggested_params=params.model_copy(update={"detection": fixed_d}),
            )
        )
        return hints

    # Case 2: Zero detections
    if n_det == 0:
        if rej_small > 0 and rej_large == 0:
            max_rej_small = int(counts.get("rejected_small_max_area", 0))
            if max_rej_small > 2:
                rec_min = max(2.0, round(max_rej_small * 0.7, 1))
            else:
                rec_min = max(2.0, round(float(d.min_area) * 0.1, 1))
            fixed_d = d.model_copy(update={"min_area": rec_min})
            hints.append(
                DiagnosticHint(
                    code="all_rejected_too_small",
                    severity="warning",
                    message=f"发现了 {rej_small} 个候选区域，但全部因为小于“最小面积 ({d.min_area:g} px²)”被过滤了。",
                    action_label=f"放宽最小面积至 {rec_min:g} px²",
                    suggested_params=params.model_copy(update={"detection": fixed_d}),
                )
            )
        elif rej_large > 0:
            min_rej_large = int(counts.get("rejected_large_min_area", 0))
            if min_rej_large > 0:
                rec_max = max(float(d.max_area) + 10.0, round(min_rej_large * 1.5, 1))
            else:
                rec_max = round(float(d.max_area) * 3.5, 1)
            fixed_d = d.model_copy(update={"max_area": rec_max, "background_correction": True})
            hints.append(
                DiagnosticHint(
                    code="all_rejected_too_large",
                    severity="warning",
                    message=f"发现了 {rej_large} 个大面积候选区域，但均超过“最大面积 ({d.max_area:g} px²)”。",
                    action_label=f"上调最大面积至 {rec_max:g} px²",
                    suggested_params=params.model_copy(update={"detection": fixed_d}),
                )
            )
        elif n_comp == 0:
            # Check if polarity is inverted or threshold is too strict
            if gray_frame is not None and gray_frame.size > 0:
                bg_med = float(np.median(gray_frame))
                likely_dark_blobs = bg_med > 140.0
                if likely_dark_blobs != bool(d.invert):
                    fixed_d = d.model_copy(update={"invert": not d.invert, "mode": DetectionMode.OTSU})
                    hints.append(
                        DiagnosticHint(
                            code="inverted_polarity",
                            severity="warning",
                            message="未检测到任何前景，当前画面与明暗反相设置可能相反。",
                            action_label="切换明暗反相",
                            suggested_params=params.model_copy(update={"detection": fixed_d}),
                        )
                    )
                    return hints
            # Otherwise threshold is too extreme
            new_t = min(240, int(d.threshold + 45)) if d.invert else max(15, int(d.threshold - 45))
            fixed_d = d.model_copy(
                update={
                    "mode": DetectionMode.OTSU if d.mode == DetectionMode.THRESHOLD else d.mode,
                    "threshold": new_t,
                }
            )
            hints.append(
                DiagnosticHint(
                    code="threshold_too_strict",
                    severity="warning",
                    message="未检测到任何粒子，当前分割阈值可能过于严格或明暗反相未开启。",
                    action_label="切换为大津自动阈值 (Otsu)",
                    suggested_params=params.model_copy(update={"detection": fixed_d}),
                )
            )
        return hints

    # Case 3: High background noise fragment count
    if rej_small > max(25, n_det * 8) and d.gaussian_blur < 5:
        fixed_d = d.model_copy(
            update={
                "gaussian_blur": 5,
                "opening_size": max(3, d.opening_size),
            }
        )
        fixed_t = params.tracking.model_copy(update={"min_confirm_frames": max(2, params.tracking.min_confirm_frames)})
        hints.append(
            DiagnosticHint(
                code="noisy_background",
                severity="info",
                message=f"画面存在较多细碎背景噪点（已过滤 {rej_small} 个小碎片），建议增强平滑去噪。",
                action_label="开启去噪平滑",
                suggested_params=params.model_copy(update={"detection": fixed_d, "tracking": fixed_t}),
            )
        )

    # Case 4: Suspected touching blobs when split_enabled is False
    if not d.split_enabled and len(preview.detections.areas) >= 3:
        areas = preview.detections.areas
        med_a = float(np.median(areas))
        touching_n = int(np.sum(areas >= 1.85 * med_a))
        if touching_n >= 1 and med_a >= 8.0:
            est_r = max(2.0, round(math.sqrt(med_a / math.pi) * 0.92, 1))
            fixed_d = d.model_copy(
                update={
                    "split_enabled": True,
                    "split_radius": est_r,
                    "max_area": max(d.max_area, round(med_a * 3.5, 1)),
                }
            )
            hints.append(
                DiagnosticHint(
                    code="touching_blobs",
                    severity="info",
                    message=f"检测到 {touching_n} 处面积显著偏大的团块，疑似重叠/粘连粒子。",
                    action_label=f"开启粘连粒子分裂 (半径 {est_r:g} px)",
                    suggested_params=params.model_copy(update={"detection": fixed_d}),
                )
            )

    return hints
