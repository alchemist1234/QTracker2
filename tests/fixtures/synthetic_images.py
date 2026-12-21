"""Synthetic image helpers for detection tests."""

from __future__ import annotations

import numpy as np


def draw_gaussian_blobs(
    shape: tuple[int, int] | tuple[int, int, int],
    centers: list[tuple[float, float]],
    *,
    sigma: float = 2.0,
    amplitude: float = 255.0,
    background: float = 0.0,
    noise_std: float = 0.0,
    gradient: float = 0.0,
    seed: int = 0,
    as_rgb: bool = True,
) -> np.ndarray:
    """Render Gaussian blobs at known subpixel centers into a uint8 image."""
    if len(shape) == 3:
        height, width = int(shape[0]), int(shape[1])
    else:
        height, width = int(shape[0]), int(shape[1])
    rows, cols = np.mgrid[0:height, 0:width].astype(np.float64)
    image = np.full((height, width), float(background), dtype=np.float64)
    if gradient:
        if width > 1:
            image += gradient * (cols / (width - 1))
    for cx, cy in centers:
        dist2 = (cols - float(cx)) ** 2 + (rows - float(cy)) ** 2
        image += float(amplitude) * np.exp(-dist2 / (2.0 * float(sigma) ** 2))
    if noise_std:
        rng = np.random.default_rng(seed)
        image += rng.normal(0.0, float(noise_std), size=image.shape)
    gray = np.clip(np.rint(image), 0, 255).astype(np.uint8)
    if as_rgb:
        return np.repeat(gray[:, :, None], 3, axis=2)
    return gray


def draw_binary_disks(
    shape: tuple[int, int],
    centers: list[tuple[float, float]],
    radius: float,
    *,
    background: int = 0,
    foreground: int = 255,
) -> np.ndarray:
    height, width = shape
    rows, cols = np.mgrid[0:height, 0:width].astype(np.float64)
    mask = np.zeros((height, width), dtype=bool)
    for cx, cy in centers:
        mask |= (cols - cx) ** 2 + (rows - cy) ** 2 <= float(radius) ** 2
    image = np.full((height, width), background, dtype=np.uint8)
    image[mask] = foreground
    return image
