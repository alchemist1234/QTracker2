"""Image-processing primitives for the detection pipeline."""

from __future__ import annotations

import logging
import math

import cv2
import numpy as np
from scipy import ndimage

from qtracker.core.params import DetectionParams, DetectionMode

logger = logging.getLogger(__name__)


def to_gray(rgb: np.ndarray) -> np.ndarray:
    if rgb.ndim == 2:
        return rgb if rgb.dtype == np.uint8 else np.clip(rgb, 0, 255).astype(np.uint8)
    if rgb.ndim == 3:
        if rgb.shape[2] == 1:
            return rgb[..., 0]
        if rgb.shape[2] == 3:
            return cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        if rgb.shape[2] == 4:
            return cv2.cvtColor(rgb, cv2.COLOR_RGBA2GRAY)
    raise ValueError(f"不支持的图像形状: {rgb.shape}")


def background_correct(gray: np.ndarray, kernel_size: int) -> np.ndarray:
    background = cv2.GaussianBlur(gray, (kernel_size, kernel_size), 0)
    background = np.maximum(background, 1)
    # Normalize to the image mean (flattens illumination while preserving overall
    # contrast; using 255 would saturate dark backgrounds for bright blobs).
    mean_level = float(gray.mean()) if gray.size else 0.0
    scale = mean_level if mean_level > 0 else 1.0
    corrected = cv2.divide(gray, background, scale=scale)
    return np.clip(corrected, 0, 255).astype(np.uint8)


def segment(
    gray: np.ndarray, params: DetectionParams
) -> tuple[np.ndarray, str]:
    """Return (binary uint8 0/255, mode description)."""
    mode = params.mode
    if mode == DetectionMode.THRESHOLD:
        flag = cv2.THRESH_BINARY_INV if params.invert else cv2.THRESH_BINARY
        _, binary = cv2.threshold(gray, params.threshold, 255, flag)
        return binary, "threshold"
    if mode == DetectionMode.OTSU:
        flag = cv2.THRESH_BINARY_INV if params.invert else cv2.THRESH_BINARY
        _, binary = cv2.threshold(gray, 0, 255, flag | cv2.THRESH_OTSU)
        return binary, "otsu"
    if mode == DetectionMode.ADAPTIVE:
        flag = cv2.THRESH_BINARY_INV if params.invert else cv2.THRESH_BINARY
        binary = cv2.adaptiveThreshold(
            gray,
            255,
            cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
            flag,
            int(params.adaptive_block_size),
            float(params.adaptive_c),
        )
        return binary, "adaptive"
    if mode == DetectionMode.GRADIENT:
        order = int(params.derivative_order)
        ksize = int(params.sobel_kernel_size)
        sobel_x = cv2.Sobel(gray, cv2.CV_32F, dx=order, dy=0, ksize=ksize)
        sobel_y = cv2.Sobel(gray, cv2.CV_32F, dx=0, dy=order, ksize=ksize)
        abs_x = np.abs(sobel_x)
        abs_y = np.abs(sobel_y)
        if abs_x.size:
            abs_x -= float(abs_x.min())
        if abs_y.size:
            abs_y -= float(abs_y.min())
        bin_x = np.where(abs_x > params.sobel_threshold, 255, 0).astype(np.uint8)
        bin_y = np.where(abs_y > params.sobel_threshold, 255, 0).astype(np.uint8)
        binary = cv2.bitwise_or(bin_x, bin_y)
        # Gradient mode finds edges; invert is only meaningful for threshold modes.
        return binary, "gradient"
    raise ValueError(f"未知的检测模式: {mode}")


def morphology(binary: np.ndarray, params: DetectionParams) -> np.ndarray:
    result = binary
    if params.closing_size > 1:
        kernel = np.ones((params.closing_size, params.closing_size), np.uint8)
        result = cv2.morphologyEx(result, cv2.MORPH_CLOSE, kernel)
    if params.opening_size > 1:
        kernel = np.ones((params.opening_size, params.opening_size), np.uint8)
        result = cv2.morphologyEx(result, cv2.MORPH_OPEN, kernel)
    return result


def _split_component(
    mask: np.ndarray, split_radius: float
) -> np.ndarray | None:
    """Split a touching component mask into sub-regions using distance markers.

    Returns an int32 label image (0 = outside, 1..k = sub-regions) or None if
    splitting was not necessary / failed.
    """
    if split_radius <= 0:
        return None
    mask_u8 = (mask.astype(np.uint8) * 255)
    if int(mask_u8.sum()) == 0:
        return None
    # Pad with a zero border so the tight component crop does not inflate
    # distance-transform values near the bounding-box edges.
    padded = np.pad(mask_u8, 1, mode="constant", constant_values=0)
    dist = cv2.distanceTransform(padded, cv2.DIST_L2, 5)[1:-1, 1:-1]
    # Smoothing suppresses discrete-grid plateaus in the distance transform so
    # one round blob does not produce multiple spurious markers.
    dist_smooth = cv2.GaussianBlur(dist, (0, 0), 0.6)
    kernel_size = max(3, int(round(split_radius)) | 1)
    kernel = np.ones((kernel_size, kernel_size), np.uint8)
    dilated = cv2.dilate(dist_smooth, kernel)
    peaks = (
        (dist_smooth >= dilated - 1e-4)
        & (dist >= 0.75 * split_radius)
        & mask
    ).astype(np.uint8)
    num_peaks, peak_labels, _, peak_centroids = cv2.connectedComponentsWithStats(
        peaks, connectivity=8
    )
    candidates: list[tuple[float, int, int]] = []
    for lbl in range(1, num_peaks):
        px = int(round(float(peak_centroids[lbl][0])))
        py = int(round(float(peak_centroids[lbl][1])))
        px = max(0, min(px, mask.shape[1] - 1))
        py = max(0, min(py, mask.shape[0] - 1))
        if not mask[py, px]:
            continue
        candidates.append((float(dist_smooth[py, px]), px, py))
    marker_pixels: list[tuple[int, int]] = []
    if len(candidates) >= 2:
        # Suppress weak peaks that sit too close to a stronger peak (same blob).
        candidates.sort(reverse=True)
        min_sep = max(2.0, 1.2 * float(split_radius))
        min_sep2 = min_sep * min_sep
        kept: list[tuple[float, int, int]] = []
        for height, px, py in candidates:
            if all((px - kx) ** 2 + (py - ky) ** 2 >= min_sep2 for _, kx, ky in kept):
                kept.append((height, px, py))
        marker_pixels = [(px, py) for _, px, py in kept]
    if len(marker_pixels) < 2:
        # Fallback for elongated merged shapes whose distance transform forms a
        # single plateau (e.g. two overlapping flat disks): split along the
        # principal axis when the component is clearly larger than one particle.
        ys, xs = np.nonzero(mask)
        area = float(xs.size)
        ref_area = math.pi * float(split_radius) ** 2
        if area >= 1.45 * ref_area and xs.size >= 4:
            coords = np.column_stack((xs, ys)).astype(np.float64)
            centered = coords - coords.mean(axis=0)
            cov = (centered.T @ centered) / max(1.0, float(len(coords)))
            eigvals, eigvecs = np.linalg.eigh(cov)
            minor = max(float(eigvals[0]), 1e-9)
            major = max(float(eigvals[1]), 1e-9)
            elongation = math.sqrt(major / minor)
            axis = eigvecs[:, 1]
            proj = centered @ axis
            span = float(proj.max() - proj.min()) + 1.0
            count_est = int(round(span / max(1.0, 2.0 * float(split_radius))))
            if elongation >= 1.35 and count_est >= 2:
                count_est = min(count_est, 8)
                lo, hi = float(proj.min()), float(proj.max())
                centers = [lo + (i + 0.5) * (hi - lo) / count_est for i in range(count_est)]
                assign = np.zeros(proj.shape[0], dtype=np.int32)
                for _ in range(5):
                    assign = np.abs(proj[None, :] - np.asarray(centers)[:, None]).argmin(axis=0)
                    new_centers = []
                    for i in range(count_est):
                        sel = proj[assign == i]
                        new_centers.append(float(sel.mean()) if sel.size else centers[i])
                    if np.allclose(new_centers, centers):
                        break
                    centers = new_centers
                marker_pixels = []
                for i in range(count_est):
                    pts = coords[assign == i]
                    if not len(pts):
                        continue
                    centroid = pts.mean(axis=0)
                    idx = int(np.argmin(np.sum((pts - centroid) ** 2, axis=1)))
                    marker_pixels.append((int(pts[idx, 0]), int(pts[idx, 1])))
    if len(marker_pixels) < 2:
        return None
    markers = np.zeros(mask.shape, dtype=np.int32)
    next_label = 1
    used: set[tuple[int, int]] = set()
    for px, py in marker_pixels:
        if (px, py) in used:
            continue
        used.add((px, py))
        markers[py, px] = next_label
        next_label += 1
    if next_label <= 2:
        return None
    seed_mask = markers > 0
    # Marker-based partition: assign every mask pixel to its nearest marker.
    try:
        nearest_indices = ndimage.distance_transform_edt(
            ~seed_mask, return_distances=False, return_indices=True
        )
        nearest_labels = markers[nearest_indices[0], nearest_indices[1]]
        out = np.where(mask, nearest_labels, 0).astype(np.int32)
    except Exception:
        logger.debug("基于标记的分裂失败，保留原连通域")
        return None
    if int(out.max()) < 2:
        return None
    return out


def _centroid_and_intensity(
    gray_crop: np.ndarray,
    mask: np.ndarray,
    origin_x: int,
    origin_y: int,
    subpixel: bool,
) -> tuple[float, float, float]:
    rows, cols = np.nonzero(mask)
    area = float(rows.size)
    values = gray_crop[mask].astype(np.float64)
    intensity = float(values.mean()) if values.size else 0.0
    if subpixel and values.size:
        weights = values - float(values.min())
        weight_sum = float(weights.sum())
        if weight_sum > 0.0:
            cx = float((weights * cols).sum() / weight_sum)
            cy = float((weights * rows).sum() / weight_sum)
            return origin_x + cx, origin_y + cy, intensity
    cx = float(cols.mean()) if cols.size else 0.0
    cy = float(rows.mean()) if rows.size else 0.0
    return origin_x + cx, origin_y + cy, intensity


def detect_components(
    binary: np.ndarray, gray: np.ndarray, params: DetectionParams
) -> tuple[np.ndarray, list[float], list[float], list[float], list[float], dict[str, int]]:
    """Connected components, area filtering, splitting and centroid computation."""
    counts = {
        "components": 0,
        "rejected_area": 0,
        "rejected_too_small": 0,
        "rejected_too_large": 0,
        "rejected_small_max_area": 0,
        "rejected_large_min_area": 0,
        "large_unsplit": 0,
        "split": 0,
        "split_rejected": 0,
        "split_failed": 0,
    }
    if binary.size == 0 or not np.any(binary):
        return binary, [], [], [], [], counts

    num, labels, stats, centroids = cv2.connectedComponentsWithStats(
        binary, connectivity=8
    )
    counts["components"] = max(0, int(num) - 1)
    split_area = float(np.pi * (1.05 * float(params.split_radius)) ** 2)
    xs: list[float] = []
    ys: list[float] = []
    areas: list[float] = []
    intensities: list[float] = []

    for label in range(1, num):
        x, y, w, h, area = (int(v) for v in stats[label])
        area_f = float(area)
        if area_f < params.min_area:
            counts["rejected_area"] += 1
            counts["rejected_too_small"] += 1
            counts["rejected_small_max_area"] = max(
                int(counts["rejected_small_max_area"]), int(area_f)
            )
            continue
        if area_f > params.max_area:
            counts["rejected_area"] += 1
            counts["rejected_too_large"] += 1
            prev_large_min = int(counts["rejected_large_min_area"])
            if prev_large_min <= 0 or area_f < prev_large_min:
                counts["rejected_large_min_area"] = int(area_f)
            continue
        comp_mask = labels[y:y + h, x:x + w] == label
        gray_crop = gray[y:y + h, x:x + w]
        sub_labels = None
        if params.split_enabled and area_f >= split_area:
            sub_labels = _split_component(comp_mask, params.split_radius)
            if sub_labels is None:
                counts["split_failed"] += 1
            else:
                counts["split"] += 1
        if sub_labels is None:
            cx, cy, intensity = _centroid_and_intensity(
                gray_crop, comp_mask, x, y, params.subpixel
            )
            xs.append(cx)
            ys.append(cy)
            areas.append(area_f)
            intensities.append(intensity)
        else:
            for sub_label in range(1, int(sub_labels.max()) + 1):
                sub_mask = sub_labels == sub_label
                sub_area = float(sub_mask.sum())
                if sub_area <= 0:
                    continue
                if sub_area < params.min_area or sub_area > params.max_area:
                    counts["split_rejected"] += 1
                    continue
                cx, cy, intensity = _centroid_and_intensity(
                    gray_crop, sub_mask, x, y, params.subpixel
                )
                xs.append(cx)
                ys.append(cy)
                areas.append(sub_area)
                intensities.append(intensity)

    if xs:
        xs_arr = np.asarray(xs, dtype=np.float32)
        ys_arr = np.asarray(ys, dtype=np.float32)
        areas_arr = np.asarray(areas, dtype=np.float32)
        ints_arr = np.asarray(intensities, dtype=np.float32)
        order = np.lexsort((np.round(xs_arr, 3), np.round(ys_arr, 3)))
        return (
            binary,
            xs_arr[order].tolist(),
            ys_arr[order].tolist(),
            areas_arr[order].tolist(),
            ints_arr[order].tolist(),
            counts,
        )
    return binary, [], [], [], [], counts
