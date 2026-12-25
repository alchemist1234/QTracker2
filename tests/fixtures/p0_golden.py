"""Deterministic P0 golden corpus shared by generator, tests and benchmarks."""

from __future__ import annotations

import hashlib
from typing import Any

import numpy as np

from qtracker.core.detection import DetectionPipeline
from qtracker.core.detection.result import DetectionFrame
from qtracker.core.models import ROI
from qtracker.core.params import DetectionMode, DetectionParams, TrackingParams
from qtracker.core.tracking import Tracker
from tests.fixtures.synthetic_images import draw_binary_disks, draw_gaussian_blobs


def _det_params(**kwargs) -> DetectionParams:
    defaults = dict(
        mode=DetectionMode.THRESHOLD,
        threshold=128,
        min_area=10,
        max_area=5000,
        subpixel=True,
    )
    defaults.update(kwargs)
    return DetectionParams(**defaults)


def detection_cases() -> list[dict[str, Any]]:
    """Return deterministic detection scenarios with their pipeline inputs."""
    cases: list[dict[str, Any]] = []

    frame = draw_gaussian_blobs(
        (80, 100), [(25.32, 30.65), (70.25, 50.4)], sigma=2.2, amplitude=220, background=5
    )
    cases.append(
        {
            "name": "gaussian_threshold_subpixel",
            "frame": frame,
            "frame_index": 3,
            "params": _det_params(threshold=60),
            "roi": None,
            "preview": True,
        }
    )

    dark = draw_gaussian_blobs(
        (60, 80), [(25.0, 30.0), (55.0, 30.0)], sigma=2.5, amplitude=-200, background=240
    )
    cases.append(
        {
            "name": "dark_invert",
            "frame": dark,
            "frame_index": 0,
            "params": _det_params(threshold=128, invert=True, min_area=5, max_area=1000),
            "roi": None,
            "preview": True,
        }
    )

    mode_frame = draw_gaussian_blobs(
        (80, 110), [(30.4, 32.2), (78.1, 48.7)], sigma=3.0, amplitude=210, background=8
    )
    cases.append(
        {
            "name": "otsu",
            "frame": mode_frame,
            "frame_index": 0,
            "params": _det_params(mode=DetectionMode.OTSU, min_area=5, max_area=5000),
            "roi": None,
            "preview": True,
        }
    )
    cases.append(
        {
            "name": "adaptive",
            "frame": mode_frame,
            "frame_index": 0,
            "params": _det_params(
                mode=DetectionMode.ADAPTIVE,
                adaptive_block_size=31,
                adaptive_c=1.0,
                min_area=5,
                max_area=5000,
            ),
            "roi": None,
            "preview": True,
        }
    )
    cases.append(
        {
            "name": "gradient",
            "frame": mode_frame,
            "frame_index": 0,
            "params": _det_params(
                mode=DetectionMode.GRADIENT,
                gaussian_blur=3,
                sobel_kernel_size=5,
                sobel_threshold=5.0,
                min_area=5,
                max_area=5000,
            ),
            "roi": None,
            "preview": True,
        }
    )

    roi_frame = draw_gaussian_blobs(
        (80, 100), [(20.25, 20.5), (70.4, 45.2)], sigma=2.2, amplitude=220, background=5
    )
    cases.append(
        {
            "name": "roi_subpixel",
            "frame": roi_frame,
            "frame_index": 0,
            "params": _det_params(threshold=60),
            "roi": ROI(50, 25, 45, 40),
            "preview": True,
        }
    )

    split_frame = draw_gaussian_blobs(
        (80, 100),
        [(30.0, 40.0), (30.0 + 12.8, 40.0)],
        sigma=4.0,
        amplitude=255,
        background=0,
    )
    cases.append(
        {
            "name": "split_touching",
            "frame": split_frame,
            "frame_index": 0,
            "params": _det_params(
                threshold=40, min_area=10, max_area=5000, split_enabled=True, split_radius=8.0
            ),
            "roi": None,
            "preview": True,
        }
    )

    # Diagonal contact (8-connectivity), a hole, boundary pixels and separate pixels.
    diag = np.zeros((40, 50, 3), dtype=np.uint8)
    diag[10, 10] = 255
    diag[11, 11] = 255
    diag[10, 20:24] = 255
    diag[13, 20:24] = 255
    diag[11:13, 20] = 255
    diag[11:13, 23] = 255  # ring with a hole
    diag[0, 0:2] = 255
    diag[39, 48:50] = 255
    diag[30, 5] = 255
    diag[30, 8] = 255
    for inv in (False, True):
        cases.append(
            {
                "name": f"binary_connectivity_inv_{int(inv)}",
                "frame": diag.copy(),
                "frame_index": 0,
                "params": _det_params(
                    threshold=128, invert=inv, min_area=1, max_area=10000, subpixel=False
                ),
                "roi": None,
                "preview": True,
            }
        )
    cases.append(
        {
            "name": "binary_connectivity_subpixel",
            "frame": diag.copy(),
            "frame_index": 0,
            "params": _det_params(threshold=128, min_area=1, max_area=10000, subpixel=True),
            "roi": None,
            "preview": True,
        }
    )

    # Dense foreground pattern exercises the dense fallback path.
    rng = np.random.default_rng(17)
    dense = np.zeros((64, 64, 3), dtype=np.uint8)
    bits = rng.random((64, 64)) < 0.35
    dense[bits] = 255
    cases.append(
        {
            "name": "dense_fallback",
            "frame": dense,
            "frame_index": 0,
            "params": _det_params(
                threshold=128, min_area=4, max_area=400, subpixel=False
            ),
            "roi": None,
            "preview": True,
        }
    )

    sub = np.zeros((50, 60, 3), dtype=np.uint8)
    sub[20:30, 10:20] = 200
    cases.append(
        {
            "name": "subpixel_square",
            "frame": sub,
            "frame_index": 0,
            "params": _det_params(threshold=100, min_area=10, max_area=1000, subpixel=True),
            "roi": None,
            "preview": False,
        }
    )

    close_frame = np.zeros((50, 60, 3), dtype=np.uint8)
    close_frame[10:20, 10:20] = 255
    close_frame[10:20, 21:31] = 255
    cases.append(
        {
            "name": "morphology_close",
            "frame": close_frame,
            "frame_index": 0,
            "params": _det_params(
                threshold=128, min_area=50, max_area=5000, closing_size=3, subpixel=False
            ),
            "roi": None,
            "preview": True,
        }
    )

    disks = draw_binary_disks((110, 110), [(25.0, 30.0), (32.5, 30.0)], 5.0, background=15, foreground=210)
    cases.append(
        {
            "name": "flat_disks_split",
            "frame": np.repeat(disks[:, :, None], 3, axis=2),
            "frame_index": 0,
            "params": _det_params(
                min_area=5, max_area=2000, split_enabled=True, split_radius=5.5, subpixel=True
            ),
            "roi": None,
            "preview": True,
        }
    )
    return cases


def detection_snapshot() -> dict[str, Any]:
    """Run the deterministic detection corpus and return a JSON-safe snapshot."""
    snapshot: dict[str, Any] = {}
    for case in detection_cases():
        pipeline = DetectionPipeline(case["params"])
        preview = pipeline.preview(case["frame"], case["frame_index"], roi=case["roi"])
        det = preview.detections
        counts = {str(k): int(v) for k, v in preview.counts.items()}
        mask = preview.mask
        mask_hash = None
        if mask is not None:
            mask_hash = hashlib.sha256(np.ascontiguousarray(mask).tobytes()).hexdigest()
        snapshot[case["name"]] = {
            "frame": int(det.frame),
            "xs": [float(v) for v in det.xs],
            "ys": [float(v) for v in det.ys],
            "areas": [float(v) for v in det.areas],
            "intensities": [float(v) for v in det.intensities],
            "counts": counts,
            "mask_sha256": mask_hash,
            "elapsed_ms_positive": bool(preview.elapsed_ms >= 0.0),
        }
    return snapshot


def _det(frame: int, points: list[tuple[float, float]]) -> DetectionFrame:
    xs = np.asarray([p[0] for p in points], dtype=np.float32)
    ys = np.asarray([p[1] for p in points], dtype=np.float32)
    return DetectionFrame(
        frame,
        xs,
        ys,
        np.full(len(points), 10.0, dtype=np.float32),
        np.full(len(points), 100.0, dtype=np.float32),
    )


def tracking_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []

    crossing = [
        _det(frame, [(10.0 + 3.0 * frame, 30.0), (70.0 - 3.0 * frame, 30.0)])
        for frame in range(21)
    ]
    cases.append(
        {
            "name": "crossing",
            "frames": crossing,
            "params": TrackingParams(
                search_radius_px=20.0, max_missing_frames=5, min_confirm_frames=1
            ),
        }
    )

    near_miss = [
        _det(frame, [(10.0 + 4.0 * frame, 20.0), (10.0 + 4.0 * frame, 24.0)])
        for frame in range(11)
    ]
    cases.append(
        {
            "name": "near_miss",
            "frames": near_miss,
            "params": TrackingParams(
                search_radius_px=20.0, max_missing_frames=5, min_confirm_frames=1
            ),
        }
    )

    gap_frames = list(range(0, 5)) + list(range(10, 15))
    gap = [_det(frame, [(10.0 + frame, 20.0)]) for frame in gap_frames]
    cases.append(
        {
            "name": "gap_reconnect",
            "frames": gap,
            "params": TrackingParams(
                search_radius_px=10.0, max_missing_frames=6, min_confirm_frames=1
            ),
        }
    )

    transient = [
        _det(0, [(100.0, 100.0)]),
        _det(1, [(20.0, 20.0)]),
        _det(2, [(21.0, 20.0), (200.0, 200.0)]),
        _det(3, [(22.0, 20.0), (201.0, 200.0)]),
        _det(4, [(23.0, 20.0)]),
        _det(5, [(24.0, 20.0)]),
    ]
    cases.append(
        {
            "name": "min_confirm",
            "frames": transient,
            "params": TrackingParams(
                search_radius_px=10.0,
                max_missing_frames=5,
                min_confirm_frames=3,
            ),
        }
    )

    rng = np.random.default_rng(123)
    n_particles = 40
    starts = np.column_stack(
        [rng.uniform(20.0, 300.0, n_particles), rng.uniform(20.0, 220.0, n_particles)]
    )
    velocities = rng.uniform(-1.5, 1.5, (n_particles, 2))
    many = []
    for frame in range(25):
        points = [
            (
                float(starts[i, 0] + velocities[i, 0] * frame + rng.normal(0, 0.15)),
                float(starts[i, 1] + velocities[i, 1] * frame + rng.normal(0, 0.15)),
            )
            for i in range(n_particles)
        ]
        many.append(_det(frame, points))
    cases.append(
        {
            "name": "many_particles",
            "frames": many,
            "params": TrackingParams(
                search_radius_px=20.0, max_missing_frames=5, min_confirm_frames=1
            ),
        }
    )
    return cases


def tracking_snapshot() -> dict[str, Any]:
    snapshot: dict[str, Any] = {}
    for case in tracking_cases():
        tracker = Tracker(case["params"])
        result = tracker.run(case["frames"], total_frames=len(case["frames"]))
        tracks = []
        for track in result:
            tracks.append(
                {
                    "id": int(track.id),
                    "frames": [int(v) for v in track.frames],
                    "xs": [float(v) for v in track.xs],
                    "ys": [float(v) for v in track.ys],
                    "sources": [int(v) for v in track.sources],
                }
            )
        snapshot[case["name"]] = {
            "next_id": int(result.next_id),
            "tracks": tracks,
            "stats": {
                "confirmed": int(tracker.stats.confirmed),
                "tentative": int(tracker.stats.tentative),
                "deleted_tentative": int(tracker.stats.deleted_tentative),
            },
        }
    return snapshot
