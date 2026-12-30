"""P3 recognition-capability regression gates for auto-tuning."""

from __future__ import annotations

import math

import numpy as np
import pytest

from qtracker.core.detection import DetectionPipeline, autotune_parameters
from tests.fixtures.synthetic_images import draw_gaussian_blobs


def _grid_centers(width: int = 512, height: int = 512, count: int = 40) -> list[tuple[float, float]]:
    cols = int(math.ceil(math.sqrt(count)))
    rows = int(math.ceil(count / cols))
    xs = np.linspace(25, width - 25, cols)
    ys = np.linspace(25, height - 25, rows)
    out: list[tuple[float, float]] = []
    for r, y in enumerate(ys):
        for c, x in enumerate(xs):
            if len(out) >= count:
                break
            out.append(
                (
                    float(x + 0.13 * ((r * 7 + c * 3) % 5 - 2)),
                    float(y + 0.11 * ((r * 5 + c * 2) % 5 - 2)),
                )
            )
    return out


def _metrics(xs, ys, truth, tol: float = 2.0) -> tuple[float, float, float | None]:
    dets = [(float(x), float(y)) for x, y in zip(xs, ys, strict=False)]
    pairs = []
    for di, (dx, dy) in enumerate(dets):
        for ti, (tx, ty) in enumerate(truth):
            dist = math.hypot(dx - tx, dy - ty)
            if dist <= tol:
                pairs.append((dist, di, ti))
    pairs.sort()
    used_d: set[int] = set()
    used_t: set[int] = set()
    errs: list[float] = []
    for dist, di, ti in pairs:
        if di in used_d or ti in used_t:
            continue
        used_d.add(di)
        used_t.add(ti)
        errs.append(dist)
    tp = len(errs)
    recall = tp / len(truth) if truth else 0.0
    precision = tp / len(dets) if dets else 0.0
    rmse = math.sqrt(sum(e * e for e in errs) / len(errs)) if errs else None
    return recall, precision, rmse


def test_clean_1080p_small_disks_no_crash_and_accurate():
    height, width = 1080, 1920
    rng = np.random.default_rng(0)
    frame = np.full((height, width, 3), 16, dtype=np.uint8)
    yy, xx = np.mgrid[-3:4, -3:4]
    disk = (xx * xx + yy * yy) <= 9
    centers: list[tuple[float, float]] = []
    for gy in np.linspace(40, height - 40, 9):
        for gx in np.linspace(40, width - 40, 12):
            if len(centers) >= 100:
                break
            cx = int(round(gx + rng.uniform(-8, 8)))
            cy = int(round(gy + rng.uniform(-8, 8)))
            centers.append((float(cx), float(cy)))
            frame[cy - 3 : cy + 4, cx - 3 : cx + 4][disk] = 235
    result = autotune_parameters([frame])
    assert 2.0 <= result.profile.estimated_radius_px <= 5.0
    det = DetectionPipeline(result.params.detection).detect(frame, 0)
    recall, precision, _ = _metrics(det.xs, det.ys, centers)
    assert recall >= 0.95
    assert precision >= 0.95
    assert result.preview_count >= 95


def test_empty_and_saturated_inputs_return_without_crashing():
    black = np.zeros((64, 64, 3), dtype=np.uint8)
    result = autotune_parameters([black])
    assert result.preview_count == 0
    assert result.params.detection.min_area < result.params.detection.max_area

    white = np.full((64, 64, 3), 255, dtype=np.uint8)
    result2 = autotune_parameters([white])
    assert result2.preview_count == 0

    # Severe no-blob noise frame must also return structured output.
    rng = np.random.default_rng(9)
    noise = rng.integers(0, 256, size=(96, 96, 3), dtype=np.uint8)
    result3 = autotune_parameters([noise])
    assert result3.preview_count >= 0


@pytest.mark.parametrize(
    "name,sigma,amplitude,noise_std,seed,min_recall,min_precision",
    [
        ("small_s1.2_a80_n12", 1.2, 80.0, 12.0, 401, 0.9, 0.9),
        ("dim_s2_a40_n15", 2.0, 40.0, 15.0, 501, 0.9, 0.9),
        ("verylow_s2_a30_n20", 2.0, 30.0, 20.0, 601, 0.8, 0.8),
    ],
)
def test_low_snr_scenarios_meet_quality_gates(name, sigma, amplitude, noise_std, seed, min_recall, min_precision):
    centers = _grid_centers()
    frame = draw_gaussian_blobs(
        (512, 512),
        centers,
        sigma=sigma,
        amplitude=amplitude,
        background=18,
        noise_std=noise_std,
        seed=seed,
    )
    result = autotune_parameters([frame])
    det = DetectionPipeline(result.params.detection).detect(frame, 0)
    recall, precision, _ = _metrics(det.xs, det.ys, centers)
    assert recall >= min_recall, f"{name}: recall={recall:.3f}"
    assert precision >= min_precision, f"{name}: precision={precision:.3f}"


def test_touching_pairs_split_and_meet_quality_gate():
    centers: list[tuple[float, float]] = []
    for row in range(5):
        for col in range(3):
            cx = 80.0 + 150.0 * col
            cy = 60.0 + 90.0 * row
            centers.extend([(cx - 2.5, cy), (cx + 2.5, cy)])
    frame = draw_gaussian_blobs(
        (512, 512),
        centers,
        sigma=3.0,
        amplitude=210.0,
        background=15,
        noise_std=1.0,
        seed=701,
    )
    result = autotune_parameters([frame])
    assert result.profile.touching_fraction >= 0.25
    assert result.params.detection.split_enabled is True
    det = DetectionPipeline(result.params.detection).detect(frame, 0)
    recall, precision, rmse = _metrics(det.xs, det.ys, centers)
    assert recall >= 0.95, f"recall={recall:.3f}"
    assert precision >= 0.95, f"precision={precision:.3f}"
    assert rmse is not None and rmse <= 1.2
