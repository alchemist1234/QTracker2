from qtracker.core.analysis import compute_qc
from qtracker.core.detection.result import DetectionFrame
from qtracker.core.params import TrackingParams
from qtracker.core.tracking import Tracker


def _det(frame, pts, areas=None, ints=None):
    n = len(pts)
    return DetectionFrame(frame, [p[0] for p in pts], [p[1] for p in pts], areas or [10.0] * n, ints or [100.0] * n)


def test_adaptive_and_appearance():
    frames = [_det(f, [(10 + f, 20)]) for f in range(6)]
    t = Tracker(TrackingParams(adaptive_gate=True, appearance_weight=0.5, stitch_tracklets=True))
    tracks = t.run(frames)
    assert len(tracks) == 1 and len(tracks.get(1)) == 6


def test_stitch_tracklets():
    frames = [_det(0, [(10, 10)]), _det(1, [(11, 10)]), _det(6, [(16, 10)]), _det(7, [(17, 10)])]
    no = Tracker(TrackingParams(search_radius_px=10, max_missing_frames=1, min_confirm_frames=1)).run(frames)
    yes = Tracker(
        TrackingParams(
            search_radius_px=10,
            max_missing_frames=1,
            min_confirm_frames=1,
            stitch_tracklets=True,
            stitch_max_gap_frames=10,
        )
    ).run(frames)
    assert len(yes) <= len(no)
    assert Tracker(TrackingParams(stitch_tracklets=True)).run(frames).next_id >= 1


def test_qc():
    frames = [_det(0, [(0, 0)]), _det(3, [(3, 0)])]
    ts = Tracker(TrackingParams(max_missing_frames=5, min_confirm_frames=1)).run(frames)
    qc = compute_qc(ts, detection_counts={"rejected_area": 2, "rejected_too_small": 1})
    assert qc.observation_count == 2 and qc.gap_rate > 0
    assert qc.rejected_area == 2 and qc.to_dict()["track_count"] == len(ts)


def test_detection_confidences_contract():
    import numpy as np
    import pytest

    from qtracker.core.detection import DetectionPipeline
    from qtracker.core.params import DetectionParams

    with pytest.raises(ValueError):
        DetectionFrame(0, [0.0], [0.0], [1.0], [1.0], confidences=[0.5, 0.6])
    empty = DetectionFrame(0, [], [], [], [], confidences=None)
    assert empty.confidences is None
    img = np.zeros((32, 32, 3), dtype=np.uint8)
    img[10:14, 10:14] = 255
    det = DetectionPipeline(DetectionParams(threshold=100, min_area=1, max_area=1000)).detect(img, 0)
    assert len(det) == 1
    assert det.confidences is not None and len(det.confidences) == len(det)
    assert float(det.confidences.min()) >= 0.0 and float(det.confidences.max()) <= 1.0


def test_qc_confidence_filtered_to_track_ids():
    frames = [_det(0, [(0, 0)]), _det(1, [(1, 0)])]
    ts = Tracker(TrackingParams(min_confirm_frames=1)).run(frames)
    qc = compute_qc(ts, track_confidences={1: 0.1, 999: 0.0}, confidence_threshold=0.5)
    assert qc.low_confidence_tracks == 1


def test_8bit_confidence_uses_cheap_threshold_heuristic(monkeypatch):
    import numpy as np

    from qtracker.core.detection import DetectionPipeline
    from qtracker.core.params import DetectionMode, DetectionParams

    img = np.zeros((64, 64, 3), dtype=np.uint8)
    img[20:28, 20:28] = 220

    def fail_percentile(*args, **kwargs):
        raise AssertionError("8-bit detection should not call np.percentile for confidence")

    monkeypatch.setattr(np, "percentile", fail_percentile)
    det = DetectionPipeline(
        DetectionParams(mode=DetectionMode.THRESHOLD, threshold=100, min_area=1, max_area=1000)
    ).detect(img, 0)
    assert len(det) == 1 and det.confidences is not None
    assert 0.0 <= float(det.confidences[0]) <= 1.0
