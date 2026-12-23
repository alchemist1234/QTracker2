"""Unit tests for v3.6 intelligent parameter auto-tuning, sample inference, semantic compilation and diagnostics."""

from __future__ import annotations

import math
import numpy as np
import pytest

from qtracker.core.detection import (
    AutoTuneResult,
    DetectionPipeline,
    SampleBox,
    SemanticAnalysisConfig,
    analyze_image_profile,
    autotune_parameters,
    compile_semantic_to_params,
    diagnose_preview,
    extract_semantic_from_params,
    infer_params_from_samples,
)
from qtracker.core.models import ROI
from qtracker.core.params import AnalysisParams, DetectionMode, DetectionParams
from tests.fixtures.synthetic_images import draw_gaussian_blobs


def _f1_and_error(xs, ys, true_centers, tol: float = 3.0) -> tuple[float, float]:
    matched_true: set[int] = set()
    errors: list[float] = []
    tp = 0
    for x, y in zip(xs, ys):
        best_idx = None
        best_dist = 1e9
        for i, (tx, ty) in enumerate(true_centers):
            if i in matched_true:
                continue
            d = math.hypot(float(x) - float(tx), float(y) - float(ty))
            if d < best_dist:
                best_dist = d
                best_idx = i
        if best_idx is not None and best_dist <= tol:
            matched_true.add(best_idx)
            tp += 1
            errors.append(best_dist)
    fp = max(0, len(xs) - tp)
    fn = max(0, len(true_centers) - tp)
    denom = 2 * tp + fp + fn
    f1 = (2.0 * tp / denom) if denom > 0 else 0.0
    mean_err = float(np.mean(errors)) if errors else 999.0
    return f1, mean_err


def test_scenario_1_darkfield_bright_blobs():
    centers = [(30.25, 35.60), (85.40, 42.10), (140.75, 90.20), (55.15, 100.80)]
    frame0 = draw_gaussian_blobs((140, 180), centers, sigma=2.5, amplitude=195, background=18, noise_std=1.5, seed=1)
    centers_t1 = [(x + 4.0, y + 2.0) for x, y in centers]
    frame1 = draw_gaussian_blobs((140, 180), centers_t1, sigma=2.5, amplitude=195, background=18, noise_std=1.5, seed=2)

    result = autotune_parameters([frame0, frame1])
    assert isinstance(result, AutoTuneResult)
    assert result.params.detection.invert is False
    assert result.profile.polarity == "bright_on_dark"

    dets = DetectionPipeline(result.params.detection).detect(frame0, 0)
    f1, err = _f1_and_error(dets.xs, dets.ys, centers)
    assert f1 >= 0.98
    assert err < 0.2


def test_scenario_2_brightfield_dark_microbeads():
    centers = [(35.0, 40.0), (95.0, 45.0), (145.0, 85.0), (60.0, 95.0), (115.0, 105.0)]
    frame0 = draw_gaussian_blobs((140, 190), centers, sigma=3.8, amplitude=-145, background=225, noise_std=1.8, seed=11)
    frame1 = draw_gaussian_blobs((140, 190), [(x + 3.0, y - 2.0) for x, y in centers], sigma=3.8, amplitude=-145, background=225, noise_std=1.8, seed=12)

    result = autotune_parameters([frame0, frame1])
    assert result.params.detection.invert is True
    assert result.profile.polarity == "dark_on_bright"

    dets = DetectionPipeline(result.params.detection).detect(frame0, 0)
    f1, err = _f1_and_error(dets.xs, dets.ys, centers, tol=3.5)
    assert f1 >= 0.98
    assert err < 0.5
    true_med_area = float(np.median(dets.areas))
    assert result.params.detection.min_area < true_med_area < result.params.detection.max_area


def test_scenario_3_strong_illumination_gradient():
    centers = [(25.0, 45.0), (75.0, 45.0), (125.0, 45.0), (175.0, 45.0)]
    # Strong left-to-right gradient from 65 to 215 with dark blobs
    frame = draw_gaussian_blobs(
        (90, 210),
        centers,
        sigma=3.0,
        amplitude=-95,
        background=65,
        gradient=150,
        noise_std=1.2,
        seed=21,
    )
    result = autotune_parameters([frame])
    assert result.params.detection.invert is True
    assert result.params.detection.background_correction is True or result.params.detection.mode == DetectionMode.ADAPTIVE

    dets = DetectionPipeline(result.params.detection).detect(frame, 0)
    f1, _ = _f1_and_error(dets.xs, dets.ys, centers, tol=3.5)
    assert f1 >= 0.95


def test_scenario_4_high_gaussian_and_impulse_noise():
    centers = [(40.0, 40.0), (100.0, 50.0), (150.0, 90.0), (65.0, 100.0)]
    frame = draw_gaussian_blobs(
        (140, 200),
        centers,
        sigma=3.2,
        amplitude=175,
        background=25,
        noise_std=14.0,
        seed=31,
    )
    result = autotune_parameters([frame])
    d = result.params.detection
    t = result.params.tracking
    assert d.gaussian_blur >= 3 or d.median_blur >= 3
    assert t.min_confirm_frames >= 2

    dets = DetectionPipeline(d).detect(frame, 0)
    f1, _ = _f1_and_error(dets.xs, dets.ys, centers, tol=4.0)
    assert f1 >= 0.90


def test_scenario_5_touching_particle_pairs():
    r = 7.0
    sep = 1.6 * r
    centers = [
        (35.0, 40.0),
        (35.0 + sep, 40.0),
        (110.0, 45.0),
        (110.0 + sep, 45.0),
        (50.0, 100.0),
        (130.0, 100.0),
    ]
    frame = draw_gaussian_blobs((140, 190), centers, sigma=3.8, amplitude=230, background=10, noise_std=1.0, seed=41)
    result = autotune_parameters([frame])
    assert result.params.detection.split_enabled is True
    dets = DetectionPipeline(result.params.detection).detect(frame, 0)
    f1, _ = _f1_and_error(dets.xs, dets.ys, centers, tol=3.5)
    assert f1 >= 0.90


def test_scenario_6_mixed_sizes_sample_driven_calibration():
    small_centers = [(30.0, 35.0), (70.0, 35.0), (110.0, 35.0)]
    large_centers = [(45.0, 95.0), (115.0, 95.0)]
    # Combine small (sigma=1.8) and large (sigma=6.5) blobs in one frame
    small_img = draw_gaussian_blobs((140, 160), small_centers, sigma=1.8, amplitude=200, background=15, as_rgb=False)
    large_img = draw_gaussian_blobs((140, 160), large_centers, sigma=6.5, amplitude=210, background=0, as_rgb=False)
    gray = np.clip(small_img.astype(np.int32) + large_img.astype(np.int32), 0, 255).astype(np.uint8)
    frame = np.repeat(gray[:, :, None], 3, axis=2)

    # Pick one small particle
    small_sample = SampleBox(x=22, y=27, w=16, h=16, is_positive=True)
    res_small = infer_params_from_samples(frame, [small_sample])
    dets_small = DetectionPipeline(res_small.params.detection).detect(frame, 0)
    f1_small, _ = _f1_and_error(dets_small.xs, dets_small.ys, small_centers, tol=3.0)
    assert f1_small == pytest.approx(1.0)
    assert len(dets_small) == len(small_centers)

    # Pick one large particle
    large_sample = SampleBox(x=28, y=78, w=34, h=34, is_positive=True)
    res_large = infer_params_from_samples(frame, [large_sample])
    dets_large = DetectionPipeline(res_large.params.detection).detect(frame, 0)
    f1_large, _ = _f1_and_error(dets_large.xs, dets_large.ys, large_centers, tol=4.0)
    assert f1_large == pytest.approx(1.0)
    assert len(dets_large) == len(large_centers)


def test_semantic_roundtrip_and_custom_detection():
    sem = SemanticAnalysisConfig(
        polarity="dark_on_bright",
        diameter_min_px=6.0,
        diameter_max_px=24.0,
        sensitivity=50.0,
        uneven_lighting=True,
        denoise=True,
        split_touching=True,
        motion_profile="fast",
        allow_blinking=False,
    )
    params = compile_semantic_to_params(sem)
    assert params.detection.invert is True
    assert params.detection.background_correction is True
    assert params.detection.split_enabled is True
    assert params.tracking.max_missing_frames == 5

    extracted, is_custom = extract_semantic_from_params(params)
    assert is_custom is False
    assert extracted.polarity == "dark_on_bright"
    assert extracted.uneven_lighting is True
    assert extracted.split_touching is True
    assert extracted.motion_profile == "fast"
    assert extracted.allow_blinking is False
    assert extracted.diameter_min_px == pytest.approx(sem.diameter_min_px, abs=0.5)
    assert extracted.diameter_max_px == pytest.approx(sem.diameter_max_px, abs=0.5)

    # Expert override (e.g. gradient mode) is flagged as custom
    custom_params = params.model_copy(
        update={"detection": params.detection.model_copy(update={"mode": DetectionMode.GRADIENT})}
    )
    _, is_custom2 = extract_semantic_from_params(custom_params)
    assert is_custom2 is True


def test_diagnose_preview_catches_common_user_mistakes():
    centers = [(35.0, 40.0), (85.0, 50.0)]
    # Dark blobs on bright background
    frame = draw_gaussian_blobs((90, 130), centers, sigma=3.0, amplitude=-160, background=220)

    # Mistake 1: Wrong polarity (invert=False on brightfield dark blobs with high threshold)
    wrong_pol = AnalysisParams(
        detection=DetectionParams(mode=DetectionMode.THRESHOLD, threshold=245, invert=False)
    )
    prev1 = DetectionPipeline(wrong_pol.detection).preview(frame, 0)
    assert len(prev1.detections) == 0
    assert prev1.diagnostics
    assert any(h.code == "inverted_polarity" for h in prev1.diagnostics)
    fix1 = next(h for h in prev1.diagnostics if h.code == "inverted_polarity").suggested_params
    assert fix1 is not None
    assert len(DetectionPipeline(fix1.detection).detect(frame, 0)) == 2

    # Mistake 2: min_area way too large
    too_big_min = AnalysisParams(
        detection=DetectionParams(mode=DetectionMode.OTSU, invert=True, min_area=2000, max_area=9000)
    )
    prev2 = DetectionPipeline(too_big_min.detection).preview(frame, 0)
    assert len(prev2.detections) == 0
    assert any(h.code == "all_rejected_too_small" for h in prev2.diagnostics)
    fix2 = next(h for h in prev2.diagnostics if h.code == "all_rejected_too_small").suggested_params
    assert fix2 is not None
    assert len(DetectionPipeline(fix2.detection).detect(frame, 0)) == 2


def test_close_bright_particles_are_not_merged():
    sigma = 3.0
    sep = 2.5 * sigma
    centers = []
    for r in range(2):
        for c in range(2):
            x0 = 25 + c * 70
            y0 = 30 + r * 60
            centers += [(x0, y0), (x0 + sep, y0)]
    frame = draw_gaussian_blobs(
        (140, 190), centers, sigma=sigma, amplitude=200, background=15, noise_std=1.5, seed=7
    )
    result = autotune_parameters([frame])
    assert result.profile.touching_fraction >= 0.2
    assert result.profile.illumination_nonuniformity < 0.2
    dets = DetectionPipeline(result.params.detection).detect(frame, 0)
    f1, _ = _f1_and_error(dets.xs, dets.ys, centers, tol=3.5)
    assert f1 == pytest.approx(1.0)
    assert len(dets.xs) == len(centers)


def test_close_darkfield_particles_with_gradient():
    sigma = 3.0
    sep = 2.5 * sigma
    centers = []
    for r in range(2):
        for c in range(2):
            x0 = 25 + c * 70
            y0 = 30 + r * 60
            centers += [(x0, y0), (x0 + sep, y0)]
    frame = draw_gaussian_blobs(
        (140, 190),
        centers,
        sigma=sigma,
        amplitude=-180,
        background=220,
        gradient=60,
        noise_std=2.0,
        seed=13,
    )
    result = autotune_parameters([frame])
    assert result.params.detection.invert is True
    dets = DetectionPipeline(result.params.detection).detect(frame, 0)
    f1, _ = _f1_and_error(dets.xs, dets.ys, centers, tol=3.5)
    assert f1 == pytest.approx(1.0)
    assert len(dets.xs) == len(centers)


def test_overlapping_flat_disks_split_without_extra_markers():
    from tests.fixtures.synthetic_images import draw_binary_disks

    centers = [(25.0, 30.0), (32.5, 30.0), (25.0, 80.0), (32.5, 80.0)]
    gray = draw_binary_disks((110, 110), centers, 5.0, background=15, foreground=210)
    frame = np.repeat(gray[:, :, None], 3, axis=2)
    result = autotune_parameters([frame])
    dets = DetectionPipeline(result.params.detection).detect(frame, 0)
    f1, _ = _f1_and_error(dets.xs, dets.ys, centers, tol=3.0)
    assert f1 == pytest.approx(1.0)
    assert len(dets.xs) == len(centers)


def test_candidate_evaluation_preserves_real_frame_indices():
    from qtracker.core.detection.autotune import _evaluate_candidate_frames

    centers = [(30.0, 30.0), (90.0, 30.0)]
    frame = draw_gaussian_blobs((60, 120), centers, sigma=2.5, amplitude=200, background=15)
    params = DetectionParams(mode=DetectionMode.THRESHOLD, threshold=90, min_area=5, max_area=500)
    det_frames, _, _ = _evaluate_candidate_frames(params, [frame, frame], [12, 37], None)
    assert [int(d.frame) for d in det_frames] == [12, 37]


def test_sparse_bright_particles_polarity_and_no_oversplit():
    from tests.fixtures.synthetic_images import draw_binary_disks

    centers = [(203, 64), (553, 92), (122, 116), (407, 137), (268, 242), (506, 264), (324, 306)]
    gray = draw_binary_disks((360, 640), centers, 5.0, background=26, foreground=255)
    rng = np.random.default_rng(0)
    gray = np.clip(gray.astype(np.int16) + rng.normal(0, 1.5, size=gray.shape), 0, 255).astype(np.uint8)
    frame = np.repeat(gray[:, :, None], 3, axis=2)
    result = autotune_parameters([frame])
    assert result.profile.polarity == "bright_on_dark"
    assert result.params.detection.invert is False
    dets = DetectionPipeline(result.params.detection).detect(frame, 0)
    assert len(dets.xs) == len(centers)
