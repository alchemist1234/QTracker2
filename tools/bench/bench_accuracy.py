"""Accuracy benchmark: detection recall/precision/RMSE on synthetic truth scenes."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from qtracker.core.detection import DetectionPipeline
from qtracker.core.params import DetectionMode, DetectionParams


def _gaussian_scene(height=256, width=256, seed=42, amplitude=160.0, noise=8.0, sigma=2.0):
    rng = np.random.default_rng(seed)
    image = np.full((height, width), 20.0, dtype=np.float64)
    centers = []
    xs_grid = np.linspace(32.0, width - 32.0, 4)
    ys_grid = np.linspace(32.0, height - 32.0, 4)
    for y in ys_grid:
        for x in xs_grid:
            cx = x + rng.uniform(-2.0, 2.0)
            cy = y + rng.uniform(-2.0, 2.0)
            centers.append((cx, cy))
    yy, xx = np.mgrid[0:height, 0:width]
    for cx, cy in centers:
        image += amplitude * np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2.0 * sigma**2))
    image += rng.normal(0.0, noise, image.shape)
    return np.clip(np.rint(image), 0, 255).astype(np.uint8), centers


def _match(xs, ys, truth, tol=2.0):
    det_points = np.column_stack([xs, ys]) if len(xs) else np.empty((0, 2))
    used_det: set[int] = set()
    used_truth: set[int] = set()
    squared_errors: list[float] = []
    for ti, (tx, ty) in enumerate(truth):
        best = None
        for di, (dx, dy) in enumerate(det_points):
            if di in used_det:
                continue
            dist = float(np.hypot(dx - tx, dy - ty))
            if best is None or dist < best[0]:
                best = (dist, di)
        if best is not None and best[0] <= tol:
            used_det.add(best[1])
            used_truth.add(ti)
            squared_errors.append(best[0] ** 2)
    tp = len(used_truth)
    recall = tp / len(truth) if truth else 0.0
    precision = tp / len(det_points) if len(det_points) else 0.0
    rmse = float(np.sqrt(np.mean(squared_errors))) if squared_errors else None
    return recall, precision, rmse


def main() -> int:
    parser = argparse.ArgumentParser(description="QTracker detection accuracy benchmark")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    scenes = []
    bright_img, bright_centers = _gaussian_scene()
    scenes.append(
        (
            "bright_gaussian_16",
            bright_img,
            bright_centers,
            DetectionParams(mode=DetectionMode.THRESHOLD, threshold=60, min_area=5, max_area=500, subpixel=True),
        )
    )
    dark_img, dark_centers = _gaussian_scene(seed=43)
    dark_img = (255 - dark_img.astype(np.int32)).astype(np.uint8)
    scenes.append(
        (
            "dark_gaussian_16",
            dark_img,
            dark_centers,
            DetectionParams(
                mode=DetectionMode.THRESHOLD,
                threshold=120,
                invert=True,
                min_area=5,
                max_area=500,
                subpixel=True,
            ),
        )
    )
    noisy_img, noisy_centers = _gaussian_scene(seed=44, noise=18.0)
    scenes.append(
        (
            "noisy_gaussian_16",
            noisy_img,
            noisy_centers,
            DetectionParams(mode=DetectionMode.THRESHOLD, threshold=80, min_area=5, max_area=500, subpixel=True),
        )
    )
    results = []
    for scene_name, image, centers, params in scenes:
        det = DetectionPipeline(params).detect(image, 0)
        recall, precision, rmse = _match(det.xs, det.ys, centers)
        results.append(
            {
                "scene": scene_name,
                "n_truth": len(centers),
                "detections": len(det),
                "recall": round(recall, 4),
                "precision": round(precision, 4),
                "centroid_rmse_px": round(rmse, 4) if rmse is not None else None,
            }
        )
    payload = {"schema_version": 1, "scenes": results}
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    print(text)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
