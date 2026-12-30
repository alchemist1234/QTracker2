"""Intensity normalization helpers shared by video sources and detection."""

from __future__ import annotations

import numpy as np

from qtracker.core.errors import CoreValidationError


def _gray_2d(image: np.ndarray) -> np.ndarray:
    if image.ndim == 2:
        return image
    if image.ndim == 3:
        if image.shape[2] == 1:
            return image[:, :, 0]
        if image.shape[2] in (3, 4):
            rgb = image[:, :, :3].astype(np.float32)
            return (0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]).astype(
                np.float32
            )
    raise CoreValidationError(f"不支持的图像形状: {image.shape}")


def normalize_to_uint8(image: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return (display_uint8_gray, raw_gray) preserving raw values for centroids.

    The uint8 path returns the original array unchanged so existing 8-bit
    detection output remains byte-for-byte identical.
    """
    if not isinstance(image, np.ndarray):
        raise CoreValidationError("图像必须是 numpy 数组")
    if image.ndim not in (2, 3):
        raise CoreValidationError(f"不支持的图像形状: {image.shape}")
    if image.dtype == np.uint8:
        if image.ndim == 2:
            gray = image
        elif image.shape[2] == 1:
            gray = image[:, :, 0]
        elif image.shape[2] in (3, 4):
            import cv2

            code = cv2.COLOR_RGB2GRAY if image.shape[2] == 3 else cv2.COLOR_RGBA2GRAY
            gray = cv2.cvtColor(image, code)
        else:
            raise CoreValidationError(f"不支持的图像形状: {image.shape}")
        return gray, gray
    raw = image if image.ndim == 2 else _gray_2d(image)
    if raw.dtype not in (np.uint16, np.float32, np.float64):
        raise CoreValidationError(
            f"不支持的数据类型: {raw.dtype}（支持 uint8/uint16/float32/float64）"
        )
    values = raw.astype(np.float32, copy=False)
    if values.size == 0:
        empty = np.empty(values.shape, dtype=np.uint8)
        return empty, raw
    flat = values.reshape(-1)
    stride = max(1, int(flat.size // 200_000))
    sample = flat[::stride]
    if raw.dtype.kind == "f":
        sample = sample[np.isfinite(sample)]
        if sample.size == 0:
            empty = np.zeros(values.shape, dtype=np.uint8)
            cleaned = np.zeros_like(raw)
            return empty, cleaned
    else:
        sample = sample.astype(np.float32, copy=False)
    lo, hi = np.percentile(sample, [1.0, 99.9])
    lo = float(lo)
    hi = float(hi)
    if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
        finite = flat[np.isfinite(flat)] if raw.dtype.kind == "f" else flat
        if finite.size == 0:
            empty = np.zeros(values.shape, dtype=np.uint8)
            return empty, np.zeros_like(raw)
        lo = float(np.nanmin(finite))
        hi = float(np.nanmax(finite))
    if hi <= lo:
        gray = np.zeros(raw.shape, dtype=np.uint8)
    else:
        scaled = values - lo
        scaled *= 255.0 / (hi - lo)
        np.nan_to_num(scaled, copy=False, nan=0.0, posinf=255.0, neginf=0.0)
        np.clip(scaled, 0.0, 255.0, out=scaled)
        gray = scaled.astype(np.uint8)
    if raw.dtype.kind == "f" and not np.isfinite(raw).all():
        raw = np.nan_to_num(raw, nan=0.0, posinf=hi, neginf=lo)
    return np.ascontiguousarray(gray), raw
