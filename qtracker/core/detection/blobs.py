"""Image-processing primitives for the detection pipeline."""

from __future__ import annotations

import logging
import math

import cv2
import numpy as np
from scipy import ndimage
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components as sparse_connected_components

from qtracker.core.params import DetectionParams, DetectionMode

logger = logging.getLogger(__name__)

# Sparse foreground labeling is used only for genuinely sparse masks; dense
# masks fall back to OpenCV CCL to keep worst-case cost bounded.
_SPARSE_MAX_PIXELS = 64_000
_SPARSE_MAX_FRACTION = 0.02


def _empty_detection_arrays() -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    empty = np.empty(0, dtype=np.float32)
    return empty, empty.copy(), empty.copy(), empty.copy()


def _finalize_detection_arrays(
    xs: np.ndarray | list[float],
    ys: np.ndarray | list[float],
    areas: np.ndarray | list[float],
    intensities: np.ndarray | list[float],
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    if len(xs) == 0:
        return _empty_detection_arrays()
    xs_arr = np.asarray(xs, dtype=np.float32)
    ys_arr = np.asarray(ys, dtype=np.float32)
    areas_arr = np.asarray(areas, dtype=np.float32)
    ints_arr = np.asarray(intensities, dtype=np.float32)
    order = np.lexsort((np.round(xs_arr, 3), np.round(ys_arr, 3)))
    return xs_arr[order], ys_arr[order], areas_arr[order], ints_arr[order]


def _sparse_connected_labels(
    xs: np.ndarray, ys: np.ndarray, width: int, height: int
) -> tuple[int, np.ndarray]:
    """Label 8-connected foreground pixels using 4 forward-neighbor offsets.

    The returned labels are remapped to raster first-pixel order so that
    component processing order matches OpenCV's label scan order; this keeps
    tie ordering deterministic and equivalent to the dense path.
    """
    n = int(xs.size)
    if n == 0:
        return 0, np.empty(0, dtype=np.int32)
    lin = ys * width + xs
    if n > 1 and not bool(np.all(lin[1:] > lin[:-1])):
        order = np.lexsort((xs, ys))
        xs = xs[order]
        ys = ys[order]
        lin = lin[order]
    rows_parts: list[np.ndarray] = []
    cols_parts: list[np.ndarray] = []
    for dy, dx in ((0, 1), (1, -1), (1, 0), (1, 1)):
        nx = xs + dx
        ny = ys + dy
        valid = (nx >= 0) & (nx < width) & (ny >= 0) & (ny < height)
        idx = np.flatnonzero(valid)
        if idx.size == 0:
            continue
        target = ny[idx] * width + nx[idx]
        pos = np.searchsorted(lin, target)
        np.minimum(pos, n - 1, out=pos)
        equal = lin[pos] == target
        if np.any(equal):
            rows_parts.append(idx[equal])
            cols_parts.append(pos[equal])
    if rows_parts:
        rows = np.concatenate(rows_parts)
        cols = np.concatenate(cols_parts)
        graph = coo_matrix(
            (np.ones(rows.size, dtype=np.int8), (rows, cols)), shape=(n, n)
        )
        n_comp, labels = sparse_connected_components(graph, directed=False)
        n_comp = int(n_comp)
        labels = labels.astype(np.int32, copy=False)
    else:
        n_comp = n
        labels = np.arange(n, dtype=np.int32)
    if n_comp > 1:
        first_idx = np.full(n_comp, n, dtype=np.int64)
        np.minimum.at(first_idx, labels, np.arange(n, dtype=np.int64))
        order = np.argsort(first_idx)
        rank = np.empty(n_comp, dtype=np.int32)
        rank[order] = np.arange(n_comp, dtype=np.int32)
        labels = rank[labels]
    return n_comp, labels


def _detect_components_sparse(
    binary: np.ndarray,
    gray: np.ndarray,
    params: DetectionParams,
    counts: dict[str, int],
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray] | None:
    """Fast path for sparse foreground masks; returns None if not applicable."""
    if (
        binary.dtype != np.uint8
        or binary.ndim != 2
        or gray.ndim != 2
        or gray.dtype not in (np.uint8, np.uint16, np.float32, np.float64)
    ):
        return None
    pts = cv2.findNonZero(binary)
    if pts is None or len(pts) == 0:
        return None
    height, width = binary.shape[:2]
    xs_all = pts[:, 0, 0].astype(np.int64)
    ys_all = pts[:, 0, 1].astype(np.int64)
    n_comp, labels = _sparse_connected_labels(xs_all, ys_all, width, height)
    counts["components"] = int(n_comp)
    areas = np.bincount(labels, minlength=n_comp).astype(np.int64)

    small_mask = areas < params.min_area
    large_mask = areas > params.max_area
    n_small = int(np.count_nonzero(small_mask))
    n_large = int(np.count_nonzero(large_mask))
    counts["rejected_area"] += n_small + n_large
    counts["rejected_too_small"] += n_small
    counts["rejected_too_large"] += n_large
    if n_small:
        counts["rejected_small_max_area"] = int(areas[small_mask].max())
    if n_large:
        counts["rejected_large_min_area"] = int(areas[large_mask].min())
    valid_idx = np.flatnonzero(~(small_mask | large_mask))
    if valid_idx.size == 0:
        return _empty_detection_arrays()

    values_all = gray[ys_all, xs_all].astype(np.float64)
    min_x = np.full(n_comp, width, dtype=np.int64)
    max_x = np.full(n_comp, -1, dtype=np.int64)
    min_y = np.full(n_comp, height, dtype=np.int64)
    max_y = np.full(n_comp, -1, dtype=np.int64)
    np.minimum.at(min_x, labels, xs_all)
    np.maximum.at(max_x, labels, xs_all)
    np.minimum.at(min_y, labels, ys_all)
    np.maximum.at(max_y, labels, ys_all)
    rel_x = xs_all - min_x[labels]
    rel_y = ys_all - min_y[labels]
    sum_lx = np.bincount(labels, weights=rel_x, minlength=n_comp)
    sum_ly = np.bincount(labels, weights=rel_y, minlength=n_comp)
    sum_v = np.bincount(labels, weights=values_all, minlength=n_comp)
    area_f = areas.astype(np.float64)
    cx_v = min_x.astype(np.float64) + sum_lx / area_f
    cy_v = min_y.astype(np.float64) + sum_ly / area_f
    intensity_v = sum_v / area_f
    if params.subpixel:
        min_val = np.full(n_comp, np.inf, dtype=np.float64)
        np.minimum.at(min_val, labels, values_all)
        weights = values_all - min_val[labels]
        wsum = np.bincount(labels, weights=weights, minlength=n_comp)
        wlx = np.bincount(labels, weights=weights * rel_x, minlength=n_comp)
        wly = np.bincount(labels, weights=weights * rel_y, minlength=n_comp)
        nonzero_w = wsum > 0.0
        safe_w = np.where(nonzero_w, wsum, 1.0)
        cx_sub = min_x.astype(np.float64) + wlx / safe_w
        cy_sub = min_y.astype(np.float64) + wly / safe_w
        cx_v = np.where(nonzero_w, cx_sub, cx_v)
        cy_v = np.where(nonzero_w, cy_sub, cy_v)

    split_area = float(np.pi * (1.05 * float(params.split_radius)) ** 2)
    v_areas = areas[valid_idx]
    split_needed = bool(params.split_enabled) and bool(np.any(v_areas >= split_area))
    if not split_needed:
        return _finalize_detection_arrays(
            cx_v[valid_idx],
            cy_v[valid_idx],
            v_areas.astype(np.float64),
            intensity_v[valid_idx],
        )

    # Splitting only applies to components at/above split_area; keep the exact
    # marker/EDT path for those components and use precomputed stats elsewhere.
    order_lab = np.argsort(labels, kind="stable")
    sorted_labels = labels[order_lab]
    starts = np.searchsorted(sorted_labels, np.arange(n_comp), side="left")
    ends = np.searchsorted(sorted_labels, np.arange(n_comp), side="right")
    xs_out: list[float] = []
    ys_out: list[float] = []
    areas_out: list[float] = []
    ints_out: list[float] = []
    for k, comp in enumerate(valid_idx.tolist()):
        area_f_comp = float(v_areas[k])
        if params.split_enabled and area_f_comp >= split_area:
            idx = order_lab[starts[comp] : ends[comp]]
            bx, by = int(min_x[comp]), int(min_y[comp])
            w = int(max_x[comp] - min_x[comp] + 1)
            h = int(max_y[comp] - min_y[comp] + 1)
            comp_mask = np.zeros((h, w), dtype=bool)
            comp_mask[ys_all[idx] - by, xs_all[idx] - bx] = True
            gray_crop = gray[by : by + h, bx : bx + w]
            sub_labels = _split_component(comp_mask, params.split_radius)
            if sub_labels is None:
                counts["split_failed"] += 1
                cx, cy, intensity = _centroid_and_intensity(
                    gray_crop, comp_mask, bx, by, params.subpixel
                )
                xs_out.append(cx)
                ys_out.append(cy)
                areas_out.append(area_f_comp)
                ints_out.append(intensity)
                continue
            counts["split"] += 1
            for sub_label in range(1, int(sub_labels.max()) + 1):
                sub_mask = sub_labels == sub_label
                sub_area = float(sub_mask.sum())
                if sub_area <= 0:
                    continue
                if sub_area < params.min_area or sub_area > params.max_area:
                    counts["split_rejected"] += 1
                    continue
                cx, cy, intensity = _centroid_and_intensity(
                    gray_crop, sub_mask, bx, by, params.subpixel
                )
                xs_out.append(cx)
                ys_out.append(cy)
                areas_out.append(sub_area)
                ints_out.append(intensity)
        else:
            xs_out.append(float(cx_v[comp]))
            ys_out.append(float(cy_v[comp]))
            areas_out.append(area_f_comp)
            ints_out.append(float(intensity_v[comp]))
    return _finalize_detection_arrays(xs_out, ys_out, areas_out, ints_out)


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
            span_count = int(round(span / max(1.0, 2.0 * float(split_radius))))
            area_count = int(math.ceil(area / max(1e-9, ref_area) - 0.25))
            count_est = max(span_count, area_count)
            if elongation >= 1.22 and count_est >= 2:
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
    binary: np.ndarray,
    gray: np.ndarray,
    params: DetectionParams,
    raw_gray: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, dict[str, int]]:
    """Connected components, area filtering, splitting and centroid computation.

    ``gray`` is the normalized uint8 image used for segmentation; centroid
    weighting uses ``raw_gray`` (original intensity values) when provided.
    """
    counts = {
        "components": 0,
        "foreground_pixels": 0,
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
    if binary.size == 0:
        xs, ys, areas, ints = _empty_detection_arrays()
        return binary, xs, ys, areas, ints, counts
    if binary.ndim == 2 and binary.dtype == np.uint8:
        fg_count = int(cv2.countNonZero(binary))
    else:
        fg_count = int(np.count_nonzero(binary))
    counts["foreground_pixels"] = fg_count
    if fg_count == 0:
        xs, ys, areas, ints = _empty_detection_arrays()
        return binary, xs, ys, areas, ints, counts

    source_gray = raw_gray if raw_gray is not None else gray
    use_sparse = (
        binary.ndim == 2
        and binary.dtype == np.uint8
        and source_gray.ndim == 2
        and source_gray.dtype in (np.uint8, np.uint16, np.float32, np.float64)
        and binary.shape == source_gray.shape
        and fg_count <= _SPARSE_MAX_PIXELS
        and fg_count <= max(1, int(binary.size * _SPARSE_MAX_FRACTION))
    )
    if use_sparse:
        sparse_counts = dict(counts)
        try:
            sparse = _detect_components_sparse(binary, source_gray, params, sparse_counts)
        except Exception:
            logger.exception("稀疏前景连通域处理失败，回退通用连通域路径")
            sparse = None
        if sparse is not None:
            xs, ys, areas, ints = sparse
            return binary, xs, ys, areas, ints, sparse_counts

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
        gray_crop = source_gray[y:y + h, x:x + w]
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

    det_xs, det_ys, det_areas, det_ints = _finalize_detection_arrays(
        xs, ys, areas, intensities
    )
    return binary, det_xs, det_ys, det_areas, det_ints, counts
