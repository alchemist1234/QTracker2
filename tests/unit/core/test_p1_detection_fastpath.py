"""P1 differential tests for the sparse detection fast path and diagnostics."""

from __future__ import annotations

import numpy as np
import pytest

from qtracker.core.detection import DetectionPipeline
from qtracker.core.detection import blobs as blobs_module
from qtracker.core.models import ROI
from qtracker.core.params import DetectionMode, DetectionParams


def _params(**kwargs) -> DetectionParams:
    defaults = {
        "mode": DetectionMode.THRESHOLD,
        "threshold": 128,
        "min_area": 2,
        "max_area": 5000,
        "subpixel": True,
    }
    defaults.update(kwargs)
    return DetectionParams(**defaults)


def _sparse_cases() -> list[tuple[str, np.ndarray, DetectionParams, ROI | None]]:
    rng = np.random.default_rng(4242)
    cases: list[tuple[str, np.ndarray, DetectionParams, ROI | None]] = []

    # Sparse random foreground plus diagonal contacts and holes.
    frame = np.zeros((300, 300, 3), dtype=np.uint8)
    mask = rng.random((300, 300)) < 0.0018
    frame[mask] = 255
    for y, x in ((20, 20), (21, 21), (22, 22), (40, 40), (40, 41), (41, 40), (41, 41)):
        frame[y, x] = 255
    frame[60:70, 60:72] = 255
    frame[63:67, 63:69] = 0  # hole inside connected component
    frame[0:2, 0:3] = 255  # boundary component
    frame[297:300, 296:300] = 255
    cases.append(("random_with_holes", frame, _params(), None))
    cases.append(("random_subpixel_roi", frame, _params(), ROI(30, 30, 150, 120)))

    # Larger merged cluster requiring split (still sparse relative to frame).
    split = np.zeros((240, 240, 3), dtype=np.uint8)
    yy, xx = np.mgrid[0:240, 0:240]
    for cy in (60.0, 140.0):
        for cx in (70.0, 150.0):
            mask_pair = ((xx - cx) / 12.0) ** 2 + ((yy - cy) / 8.0) ** 2 <= 1.0
            split[mask_pair] = 255
    cases.append(
        (
            "split_ellipses",
            split,
            _params(min_area=5, max_area=5000, split_enabled=True, split_radius=7.0),
            None,
        )
    )

    # Gradient-dark style binary with non-contiguous foreground patterns.
    gradu = np.zeros((220, 260, 3), dtype=np.uint8)
    gradu[::7, ::11] = 255
    gradu[5:9, 10:14] = 255
    gradu[100:104, 100:104] = 255
    cases.append(
        (
            "sparse_pixels_and_blocks",
            gradu,
            _params(subpixel=False, min_area=1, max_area=5000),
            None,
        )
    )
    return cases


@pytest.mark.parametrize("name,frame,params,roi", _sparse_cases(), ids=lambda x: str(x))
def test_sparse_and_dense_paths_match(monkeypatch, name, frame, params, roi):
    pipeline = DetectionPipeline(params)
    sparse_preview = pipeline.preview(frame, 7, roi=roi)
    sparse_det = sparse_preview.detections
    sparse_counts = dict(sparse_preview.counts)

    # Force the dense OpenCV CCL path and compare outputs field-by-field.
    monkeypatch.setattr(blobs_module, "_SPARSE_MAX_PIXELS", 0)
    monkeypatch.setattr(blobs_module, "_SPARSE_MAX_FRACTION", 0.0)
    dense_preview = pipeline.preview(frame, 7, roi=roi)
    dense_det = dense_preview.detections
    dense_counts = dict(dense_preview.counts)

    assert sparse_counts.get("foreground_pixels", 0) > 0
    assert len(sparse_det) == len(dense_det), name
    for key in ("xs", "ys", "areas", "intensities"):
        np.testing.assert_allclose(
            getattr(sparse_det, key),
            getattr(dense_det, key),
            rtol=0.0,
            atol=1e-4,
            err_msg=f"{name}.{key}",
        )
    for key, value in dense_counts.items():
        if key == "foreground_pixels":
            continue
        assert sparse_counts.get(key) == value, f"{name}.counts[{key}]"
    assert np.array_equal(sparse_preview.mask, dense_preview.mask)


def test_empty_mask_counts_and_preview_diagnostics_reuse_gray(monkeypatch):
    frame = np.zeros((64, 80, 3), dtype=np.uint8)
    pipeline = DetectionPipeline(_params(threshold=128, min_area=1, max_area=5000))
    preview = pipeline.preview(frame, 0)
    assert len(preview.detections) == 0
    assert preview.counts["components"] == 0
    assert preview.counts["foreground_pixels"] == 0
    assert preview.counts["rejected_area"] == 0

    # Diagnostics should use the already-computed raw gray image (no second to_gray call).
    from qtracker.core.detection import pipeline as pipeline_module

    calls = []
    real_to_gray = pipeline_module.to_gray

    def counting_to_gray(rgb):
        calls.append(1)
        return real_to_gray(rgb)

    monkeypatch.setattr(pipeline_module, "to_gray", counting_to_gray)
    frame2 = np.zeros((60, 60, 3), dtype=np.uint8)
    frame2[20:30, 20:30] = 255
    preview2 = DetectionPipeline(_params(threshold=100)).preview(frame2, 0)
    assert len(preview2.detections) == 1
    assert len(calls) == 1  # raw gray computed once and reused for diagnostics


def test_diagnostics_exception_is_logged_not_silent(monkeypatch, caplog):
    from qtracker.core.detection import autotune as autotune_module

    def boom(*args, **kwargs):
        raise RuntimeError("diagnostic failure")

    monkeypatch.setattr(autotune_module, "diagnose_preview", boom)
    frame = np.zeros((32, 32, 3), dtype=np.uint8)
    frame[10:14, 10:14] = 255
    with caplog.at_level("WARNING"):
        preview = DetectionPipeline(_params(threshold=100)).preview(frame, 0)
    assert len(preview.detections) == 1
    assert preview.diagnostics == []
    assert any("预览诊断生成失败" in record.message for record in caplog.records)


def test_count_nonzero_empty_guard_equivalence():
    for dtype in (np.uint8,):
        frame = np.zeros((20, 20), dtype=dtype)
        pipe = DetectionPipeline(_params(min_area=1, max_area=100))
        det = pipe.detect(frame, 0)
        assert len(det) == 0
        frame[5:8, 5:8] = 255
        det2 = pipe.detect(frame, 0)
        assert len(det2) == 1 and det2.areas[0] == pytest.approx(9.0)
