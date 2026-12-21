import numpy as np
import pytest

from qtracker.core.detection import DetectionPipeline
from qtracker.core.errors import CoreValidationError
from qtracker.core.models import ROI
from qtracker.core.params import DetectionMode, DetectionParams
from tests.fixtures.legacy_gradient_reference import legacy_detect_centers
from tests.fixtures.synthetic_images import draw_gaussian_blobs


def _params(**kwargs) -> DetectionParams:
    defaults = dict(
        mode=DetectionMode.THRESHOLD,
        threshold=128,
        min_area=10,
        max_area=5000,
        subpixel=True,
    )
    defaults.update(kwargs)
    return DetectionParams(**defaults)


def _nearest_center(xs, ys, target):
    distances = [np.hypot(x - target[0], y - target[1]) for x, y in zip(xs, ys)]
    return min(distances)


def test_threshold_mode_finds_gaussian_blobs_subpixel():
    centers = [(25.32, 30.65), (70.25, 50.4)]
    frame = draw_gaussian_blobs((80, 100), centers, sigma=2.2, amplitude=220, background=5)
    detections = DetectionPipeline(_params(threshold=60)).detect(frame, 3)
    assert detections.frame == 3
    assert len(detections) == 2
    for target in centers:
        distances = [
            float(np.hypot(x - target[0], y - target[1]))
            for x, y in zip(detections.xs, detections.ys)
        ]
        assert min(distances) < 0.1
    assert detections.xs.dtype == np.float32
    assert detections.areas.dtype == np.float32
    assert np.all(detections.areas > 0)
    assert np.all(detections.intensities > 0)


def test_otsu_adaptive_gradient_modes_detect_blobs():
    centers = [(30.4, 32.2), (78.1, 48.7)]
    frame = draw_gaussian_blobs((80, 110), centers, sigma=3.0, amplitude=210, background=8)

    otsu = DetectionPipeline(_params(mode=DetectionMode.OTSU, min_area=5, max_area=5000)).detect(frame, 0)
    assert len(otsu) == 2
    for target in centers:
        assert _nearest_center(otsu.xs, otsu.ys, target) < 0.8

    adaptive = DetectionPipeline(
        _params(mode=DetectionMode.ADAPTIVE, adaptive_block_size=31, adaptive_c=1.0, min_area=5, max_area=5000)
    ).detect(frame, 0)
    assert len(adaptive) >= 2
    for target in centers:
        assert _nearest_center(adaptive.xs, adaptive.ys, target) < 2.0

    gradient = DetectionPipeline(
        _params(
            mode=DetectionMode.GRADIENT,
            gaussian_blur=3,
            sobel_kernel_size=5,
            sobel_threshold=5.0,
            min_area=5,
            max_area=5000,
        )
    ).detect(frame, 0)
    assert len(gradient) >= 2
    for target in centers:
        assert _nearest_center(gradient.xs, gradient.ys, target) < 2.0


def test_invert_detects_dark_blobs():
    frame = draw_gaussian_blobs((60, 80), [(25.0, 30.0), (55.0, 30.0)], sigma=2.5, amplitude=-200, background=240)
    assert len(DetectionPipeline(_params(threshold=128, invert=False, max_area=1000)).detect(frame, 0)) == 0
    det = DetectionPipeline(_params(threshold=128, invert=True, max_area=1000, min_area=5)).detect(frame, 0)
    assert len(det) == 2


def test_area_filter_inclusive_bounds_and_morphology():
    frame = np.zeros((60, 80, 3), dtype=np.uint8)
    frame[10:20, 10:20] = 255  # exactly 100 pixels
    frame[40:50, 55:65] = 255
    # min is inclusive (100 passes), max is inclusive (100 passes)
    assert len(DetectionPipeline(_params(min_area=100, max_area=101)).detect(frame, 0)) == 2
    assert len(DetectionPipeline(_params(min_area=99, max_area=100)).detect(frame, 0)) == 2
    assert len(DetectionPipeline(_params(min_area=101, max_area=5000)).detect(frame, 0)) == 0
    assert len(DetectionPipeline(_params(min_area=1, max_area=99)).detect(frame, 0)) == 0

    # Two 10x10 squares separated by one dark column -> closing joins them
    frame2 = np.zeros((50, 60, 3), dtype=np.uint8)
    frame2[10:20, 10:20] = 255
    frame2[10:20, 21:31] = 255
    assert len(DetectionPipeline(_params(min_area=50, max_area=5000)).detect(frame2, 0)) == 2
    merged = DetectionPipeline(
        _params(min_area=50, max_area=5000, closing_size=3)
    ).detect(frame2, 0)
    assert len(merged) == 1
    assert merged.areas[0] == pytest.approx(210, abs=15)


def test_roi_offsets_and_validation():
    centers = [(20.25, 20.5), (70.4, 45.2)]
    frame = draw_gaussian_blobs((80, 100), centers, sigma=2.2, amplitude=220, background=5)
    full = DetectionPipeline(_params(threshold=60)).detect(frame, 0)
    roi = ROI(50, 25, 45, 40)
    cropped = DetectionPipeline(_params(threshold=60)).detect(frame, 0, roi=roi)
    assert len(cropped) == 1
    assert cropped.xs[0] == pytest.approx(centers[1][0], abs=0.15)
    assert cropped.ys[0] == pytest.approx(centers[1][1], abs=0.15)
    assert len(full) == 2

    with pytest.raises(CoreValidationError):
        DetectionPipeline(_params()).detect(frame, 0, roi=ROI(90, 70, 20, 20))
    with pytest.raises(CoreValidationError):
        DetectionPipeline(_params()).detect(frame.astype(np.float32), 0)
    with pytest.raises(CoreValidationError):
        DetectionPipeline(_params()).detect("not-array", 0)


def test_subpixel_vs_geometric_centroid():
    frame = np.zeros((50, 60, 3), dtype=np.uint8)
    frame[20:30, 10:20] = 200
    geo = DetectionPipeline(_params(threshold=100, subpixel=False)).detect(frame, 0)
    assert len(geo) == 1
    assert geo.xs[0] == pytest.approx(14.5, abs=1e-5)
    assert geo.ys[0] == pytest.approx(24.5, abs=1e-5)

    sub = DetectionPipeline(_params(threshold=100, subpixel=True)).detect(frame, 0)
    assert sub.xs[0] == pytest.approx(14.5, abs=1e-4)
    assert sub.ys[0] == pytest.approx(24.5, abs=1e-4)


def test_background_correction_handles_illumination_gradient():
    centers = [(20.0, 30.0), (120.0, 30.0)]
    frame = draw_gaussian_blobs(
        (60, 150),
        centers,
        sigma=2.5,
        amplitude=160,
        background=20,
        gradient=120,
        noise_std=1.0,
        seed=3,
    )
    # Fixed threshold without correction lets the bright gradient side dominate
    uncorrected = DetectionPipeline(
        _params(threshold=120, min_area=5, max_area=5000)
    ).detect(frame, 0)
    assert len(uncorrected) != 2 or max(uncorrected.areas) > 500
    corrected = DetectionPipeline(
        _params(
            threshold=150,
            min_area=5,
            max_area=5000,
            background_correction=True,
            background_kernel=51,
            gaussian_blur=3,
        )
    ).detect(frame, 0)
    assert len(corrected) == 2
    assert max(corrected.areas) < 200
    for target in centers:
        assert _nearest_center(corrected.xs, corrected.ys, target) < 2.0


def test_split_touching_particles_and_single_blob_not_split():
    split_radius = 8.0
    separation = 2 * split_radius * 0.8
    centers = [(30.0, 40.0), (30.0 + separation, 40.0)]
    frame = draw_gaussian_blobs(
        (80, 100), centers, sigma=4.0, amplitude=255, background=0
    )
    base = dict(threshold=40, min_area=10, max_area=5000, subpixel=True)
    without_split = DetectionPipeline(_params(**base)).detect(frame, 0)
    assert len(without_split) == 1
    with_split = DetectionPipeline(
        _params(**base, split_enabled=True, split_radius=split_radius)
    )
    preview = with_split.preview(frame, 0)
    assert len(preview.detections) == 2
    assert preview.counts["split"] >= 1
    for target in centers:
        assert _nearest_center(preview.detections.xs, preview.detections.ys, target) < 1.5

    single = draw_gaussian_blobs((60, 60), [(30.0, 30.0)], sigma=6.0, amplitude=255, background=0)
    single_result = DetectionPipeline(
        _params(**base, split_enabled=True, split_radius=split_radius)
    ).detect(single, 0)
    assert len(single_result) == 1


def test_preview_returns_mask_counts_and_is_deterministic():
    frame = draw_gaussian_blobs((60, 80), [(25.0, 30.0), (55.0, 25.0)], sigma=2.5, amplitude=230, background=4)
    pipeline = DetectionPipeline(_params(threshold=80))
    preview = pipeline.preview(frame, 7)
    assert preview.frame == 7
    assert preview.roi is None
    assert preview.mask is not None and preview.mask.shape == (60, 80)
    assert set(np.unique(preview.mask)) <= {0, 255}
    assert preview.elapsed_ms >= 0
    assert len(preview.detections) == 2
    assert preview.counts["components"] >= 2

    first = pipeline.detect(frame, 7)
    second = pipeline.detect(frame, 7)
    assert np.array_equal(first.xs, second.xs)
    assert np.array_equal(first.ys, second.ys)
    assert np.array_equal(first.areas, second.areas)


def test_gradient_mode_matches_legacy_reference_with_tolerance():
    centers = [(25.0, 30.0), (65.0, 35.0)]
    frame = draw_gaussian_blobs((80, 100), centers, sigma=3.0, amplitude=220, background=5)
    legacy = legacy_detect_centers(
        frame,
        median_blur=1,
        gaussian_blur=3,
        opening_size=1,
        closing_size=1,
        apply_hist_eq=False,
        adaptive_hist_limit=0,
        bilateral_size=0,
        min_area=10,
        max_area=5000,
        derivative_order=1,
        kernel_size=5,
    )
    new = DetectionPipeline(
        _params(
            mode=DetectionMode.GRADIENT,
            gaussian_blur=3,
            median_blur=0,
            opening_size=0,
            closing_size=0,
            sobel_kernel_size=5,
            sobel_threshold=5.0,
            derivative_order=1,
            min_area=10,
            max_area=5000,
            subpixel=False,
        )
    ).detect(frame, 0)
    assert len(new) >= 1 and len(legacy) >= 1
    # Each legacy center should have a nearby new center; allow differences from
    # float32/order changes allowed by the design.
    for lx, ly in legacy:
        assert _nearest_center(new.xs, new.ys, (lx, ly)) <= 2.0


def test_pipeline_rejects_invalid_params():
    with pytest.raises(CoreValidationError):
        DetectionPipeline("not-params")  # type: ignore[arg-type]
    with pytest.raises(Exception):
        _params(gaussian_blur=2)
