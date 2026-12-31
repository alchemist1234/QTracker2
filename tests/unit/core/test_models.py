from fractions import Fraction

import numpy as np
import pytest

from qtracker.core.errors import CoreValidationError
from qtracker.core.models import (
    ROI,
    Calibration,
    FrameRange,
    ObservationSource,
    Track,
    TrackSet,
    VideoMeta,
)


def test_frame_range_basics_and_validation():
    r = FrameRange(2, 7)
    assert r.count == 5
    assert r.contains(2) and r.contains(6)
    assert not r.contains(7) and not r.contains(1)
    assert r.clamp(5) == FrameRange(2, 5)
    assert r.intersect(FrameRange(5, 10)) == FrameRange(5, 7)
    assert r.intersect(FrameRange(8, 10)) is None

    with pytest.raises(CoreValidationError):
        FrameRange(-1, 3)
    with pytest.raises(CoreValidationError):
        FrameRange(3, 3)
    with pytest.raises(CoreValidationError):
        FrameRange(4, 2)
    with pytest.raises(CoreValidationError):
        FrameRange(0, 5).clamp(0)


def test_roi_basics_clamp_and_validation():
    roi = ROI(2, 3, 5, 4)
    assert (roi.x1, roi.y1) == (7, 7)
    assert roi.to_xyxy() == (2, 3, 7, 7)
    assert roi.to_list() == [2, 3, 5, 4]
    assert roi.clamp(10, 10) == roi

    clamped = ROI(8, 8, 5, 5).clamp(10, 10)
    assert clamped == ROI(8, 8, 2, 2)
    assert ROI(20, 20, 5, 5).clamp(10, 10) is None
    assert ROI.from_xyxy(1, 2, 5, 8) == ROI(1, 2, 4, 6)

    for args in [(-1, 0, 2, 2), (0, 0, 0, 2), (0, 0, 2, 0)]:
        with pytest.raises(CoreValidationError):
            ROI(*args)
    with pytest.raises(CoreValidationError):
        ROI.from_xyxy(5, 5, 2, 2)


def test_video_meta_and_calibration_validation():
    meta = VideoMeta(width=10, height=20, fps=Fraction(30000, 1001), frame_count=100)
    assert meta.fps == Fraction(30000, 1001)
    assert VideoMeta(width=10, height=20, fps=29.97, frame_count=None).fps == Fraction(2997, 100)
    with pytest.raises(CoreValidationError):
        VideoMeta(width=0, height=10, fps=10, frame_count=0)
    with pytest.raises(CoreValidationError):
        VideoMeta(width=10, height=10, fps=0, frame_count=0)
    with pytest.raises(CoreValidationError):
        VideoMeta(width=10, height=10, fps=10, frame_count=-1)
    with pytest.raises(CoreValidationError):
        VideoMeta(width=10, height=10, fps=10, frame_count=0, rotation=45)

    cal = Calibration(px_per_um=1.5, fps_override=Fraction(10, 1))
    assert cal.px_per_um == 1.5
    assert cal.fps_override == Fraction(10, 1)
    with pytest.raises(CoreValidationError):
        Calibration(px_per_um=0)
    with pytest.raises(CoreValidationError):
        Calibration(fps_override=0)


def test_track_validation_and_queries():
    track = Track(1, [1, 3, 5], [1.0, 2.0, 3.0], [4.0, 5.0, 6.0], [0, 1, 2])
    assert len(track) == 3
    assert not track.frames.flags.writeable
    assert track.get(3) == (2.0, 5.0)
    assert track.get(2) is None
    assert track.index_of(5) == 2
    assert track.index_of(4) is None
    copy = track.copy()
    assert np.array_equal(copy.frames, track.frames) and copy is not track

    with pytest.raises(CoreValidationError):
        Track(0, [0], [0], [0])
    with pytest.raises(CoreValidationError):
        Track(1, [0, 0], [0, 0], [0, 0])
    with pytest.raises(CoreValidationError):
        Track(1, [1, 2], [1], [1, 2])
    with pytest.raises(CoreValidationError):
        Track(1, [0], [float("nan")], [0])
    with pytest.raises(CoreValidationError):
        Track(1, [0], [0], [0], [9])
    with pytest.raises(CoreValidationError):
        Track(1, [-1], [0], [0])


def _sample_trackset():
    t1 = Track(1, [0, 1, 2], [10, 11, 12], [20, 21, 22])
    t2 = Track(3, [1, 3], [30, 31], [40, 41], [int(ObservationSource.MANUAL)] * 2)
    return TrackSet.from_tracks([t2, t1])


def test_trackset_queries_and_index_maintenance():
    ts = _sample_trackset()
    assert ts.ids() == [1, 3]
    assert len(ts) == 2
    assert ts.next_id == 4
    assert ts.all_observation_count() == 5
    assert ts.frame_tracks(1) == {1: (11.0, 21.0), 3: (30.0, 40.0)}
    assert ts.frame_tracks(9) == {}
    assert ts.track_position_at(1, 2) == (12.0, 22.0)
    assert ts.track_position_at(9, 0) is None
    assert ts.tracks_in_frame(1) == [1, 3]
    assert ts.frame_bounds(3) == (1, 3)
    assert ts.frame_bounds(99) is None
    ts.validate()

    # add_track allocates next_id and updates index
    added = ts.add_track([0, 4], [1, 2], [3, 4])
    assert added.id == 4 and ts.next_id == 5
    assert ts.frame_tracks(0)[4] == (1.0, 3.0)
    assert ts.tracks_in_frame(4) == [4]

    # replace_track removes old observations from index and adds new ones
    replacement = Track(4, [5], [7], [8])
    ts.replace_track(replacement)
    assert ts.frame_tracks(0).get(4) is None
    assert ts.frame_tracks(4).get(4) is None
    assert ts.frame_tracks(5)[4] == (7.0, 8.0)
    assert ts.next_id == 5

    # remove_track
    ts.remove_track(4)
    assert 4 not in ts.ids()
    assert ts.frame_tracks(5) == {}
    ts.validate()

    with pytest.raises(CoreValidationError):
        ts.replace_track(Track(99, [0], [0], [0]))
    with pytest.raises(CoreValidationError):
        ts.remove_track(99)
    with pytest.raises(CoreValidationError):
        TrackSet.from_tracks([Track(1, [0], [0], [0]), Track(1, [1], [1], [1])])
    with pytest.raises(CoreValidationError):
        TrackSet.from_tracks([Track(2, [0], [0], [0])], next_id=2)


def test_add_track_with_id_updates_next_id():
    ts = TrackSet()
    ts.add_track_with_id(Track(5, [0], [1], [1]))
    assert ts.ids() == [5] and ts.next_id == 6
    assert ts.frame_tracks(0)[5] == (1.0, 1.0)
    with pytest.raises(CoreValidationError):
        ts.add_track_with_id(Track(5, [1], [1], [1]))
    ts.validate()
    ts.remove_track(5)
    added = ts.add_track([0], [2], [2])
    assert added.id == 6


def test_trackset_revision_next_id_clear_and_validate_index():
    ts = _sample_trackset()
    rev = ts.revision
    ts.add_track([0], [1], [1])
    assert ts.revision == rev + 1
    rev = ts.revision
    ts.remove_track(4)
    assert ts.revision == rev + 1
    assert ts.next_id == 5
    rev = ts.revision
    ts.clear()
    assert len(ts) == 0 and ts.all_observation_count() == 0
    assert ts.frame_tracks(0) == {}
    assert ts.next_id == 5  # next_id only increases
    assert ts.revision == rev + 1
    ts.validate()

    # Corrupt index internally -> validate reports it
    broken = _sample_trackset()
    broken._frame_index[0].append((999, 0))
    with pytest.raises(CoreValidationError):
        broken.validate()


def test_trackset_csr_roundtrip_and_errors():
    ts = _sample_trackset()
    arrays = ts.to_csr()
    assert arrays["offsets"].dtype == np.int64
    assert arrays["track_ids"].dtype == np.int32
    assert arrays["frames"].dtype == np.int32
    assert arrays["xs"].dtype == np.float32
    assert arrays["ys"].dtype == np.float32
    assert arrays["sources"].dtype == np.uint8
    assert arrays["next_id"].dtype == np.int32 and arrays["next_id"].shape == ()
    assert list(arrays["track_ids"]) == [1, 3]
    assert list(arrays["offsets"]) == [0, 3, 5]

    restored = TrackSet.from_csr(arrays)
    restored.validate()
    assert restored.ids() == [1, 3]
    assert restored.next_id == ts.next_id
    for tid in ts.ids():
        a, b = ts.get(tid), restored.get(tid)
        assert np.array_equal(a.frames, b.frames)
        assert np.array_equal(a.xs, b.xs)
        assert np.array_equal(a.ys, b.ys)
        assert np.array_equal(a.sources, b.sources)

    # Empty TrackSet
    empty = TrackSet()
    empty_arrays = empty.to_csr()
    assert empty_arrays["offsets"].tolist() == [0]
    assert len(empty_arrays["track_ids"]) == 0
    assert len(empty_arrays["frames"]) == 0
    empty_restored = TrackSet.from_csr(empty_arrays)
    assert len(empty_restored) == 0
    assert empty_restored.next_id == 1

    def mutate(**changes):
        data = {key: value.copy() if isinstance(value, np.ndarray) else value for key, value in arrays.items()}
        data.update(changes)
        return TrackSet.from_csr(data)

    with pytest.raises(CoreValidationError):
        TrackSet.from_csr({k: v for k, v in arrays.items() if k != "offsets"})
    with pytest.raises(CoreValidationError):
        mutate(offsets=arrays["offsets"].astype(np.int32))
    with pytest.raises(CoreValidationError):
        mutate(offsets=np.array([1, 3, 5], dtype=np.int64))
    with pytest.raises(CoreValidationError):
        mutate(offsets=np.array([0, 5, 4], dtype=np.int64))
    with pytest.raises(CoreValidationError):
        mutate(offsets=np.array([0, 3, 4], dtype=np.int64))
    with pytest.raises(CoreValidationError):
        mutate(track_ids=np.array([1, 1], dtype=np.int32))
    with pytest.raises(CoreValidationError):
        mutate(track_ids=np.array([1, 0], dtype=np.int32))
    with pytest.raises(CoreValidationError):
        mutate(track_ids=np.array([3, 1], dtype=np.int32))
    with pytest.raises(CoreValidationError):
        mutate(frames=arrays["frames"].astype(np.float32))
    with pytest.raises(CoreValidationError):
        mutate(xs=arrays["xs"][:-1])
    with pytest.raises(CoreValidationError):
        mutate(sources=arrays["sources"] + 5)
    # Non-increasing frames inside a track
    bad_frames = arrays["frames"].copy()
    bad_frames[0], bad_frames[1] = bad_frames[1], bad_frames[0]
    with pytest.raises(CoreValidationError):
        mutate(frames=bad_frames)
    with pytest.raises(CoreValidationError):
        mutate(next_id=np.array(3, dtype=np.int32))
    with pytest.raises(CoreValidationError):
        mutate(next_id=np.array(10, dtype=np.int64))


def test_trackset_clip_frame_range_preserves_ids_and_drops_empty():
    ts = TrackSet.from_tracks(
        [
            Track(1, [0, 1, 2, 3], [0, 1, 2, 3], [0, 0, 0, 0], [1, 1, 1, 1]),
            Track(2, [7, 8], [7, 8], [0, 0]),
        ],
        next_id=3,
    )
    clipped = ts.clip_frame_range(FrameRange(1, 3))
    assert clipped.ids() == [1]
    assert clipped.next_id == 3
    assert clipped.get(1).frames.tolist() == [1, 2]
    assert clipped.get(1).xs.tolist() == [1.0, 2.0]
    assert clipped.get(1).sources.tolist() == [1, 1]
    empty = ts.clip_frame_range(FrameRange(20, 30))
    assert len(empty) == 0 and empty.next_id == 3
    assert ts.clip_frame_range(None).ids() == [1, 2]
