import numpy as np
import pytest

from qtracker.core.errors import CoreValidationError
from qtracker.core.models import ObservationSource, Track, TrackSet
from qtracker.core.tracking import edits


def _sample():
    t1 = Track(1, [0, 1, 2], [0, 10, 20], [0, 0, 0], [0, 0, 0])
    t3 = Track(3, [1, 3], [5, 15], [5, 5], [1, 1])
    return TrackSet.from_tracks([t1, t3], next_id=4)


def test_set_observation_add_update_and_explicit_id():
    ts = _sample()
    rev = ts.revision
    assert edits.set_observation(ts, 1, 1, 99.0, 88.0) == 1
    assert ts.revision == rev + 1
    assert ts.track_position_at(1, 1) == (99.0, 88.0)
    assert ts.get(1).sources[1] == int(ObservationSource.MANUAL)
    assert ts.get(1).frames.tolist() == [0, 1, 2]

    # Insert new frame in sorted order
    assert edits.set_observation(ts, 1, 5, 50.0, 55.0) == 1
    assert ts.get(1).frames.tolist() == [0, 1, 2, 5]
    assert ts.track_position_at(1, 5) == (50.0, 55.0)

    # None allocates next_id
    new_id = edits.set_observation(ts, None, 4, 1.0, 2.0)
    assert new_id == 4
    assert ts.next_id == 5
    assert ts.get(4).sources[0] == int(ObservationSource.MANUAL)

    # Explicit unused ID creates it; next_id advances past it
    assert edits.set_observation(ts, 10, 0, 7.0, 8.0) == 10
    assert ts.get(10) is not None
    assert ts.next_id == 11

    ts.validate()
    with pytest.raises(CoreValidationError):
        edits.set_observation(ts, None, -1, 0, 0)
    with pytest.raises(CoreValidationError):
        edits.set_observation(ts, None, 0, float("nan"), 0)
    with pytest.raises(CoreValidationError):
        edits.set_observation(ts, 0, 0, 0, 0)


def test_move_observation_marks_manual_and_validates():
    ts = _sample()
    rev = ts.revision
    assert edits.move_observation(ts, 1, 1, 3.5, -2.5) == (13.5, -2.5)
    assert ts.revision == rev + 1
    assert ts.get(1).sources[1] == int(ObservationSource.MANUAL)
    assert ts.track_position_at(1, 0) == (0.0, 0.0)
    ts.validate()
    with pytest.raises(CoreValidationError):
        edits.move_observation(ts, 1, 4, 1, 1)
    with pytest.raises(CoreValidationError):
        edits.move_observation(ts, 99, 1, 1, 1)


def test_delete_observations_and_tracks():
    ts = _sample()
    rev = ts.revision
    edits.delete_observations(ts, 1, [1, 3])
    assert ts.revision == rev + 1
    assert ts.get(1).frames.tolist() == [0, 2]
    assert ts.get(3).frames.tolist() == [3]

    # Deleting the last observation removes the track, ID not reused
    edits.delete_observations(ts, 0, [1])
    assert ts.get(1).frames.tolist() == [2]
    edits.delete_observations(ts, 2, [1])
    assert ts.get(1) is None
    assert ts.next_id == 4

    # Deleting nonexistent frame observation is a no-op without revision bump
    rev = ts.revision
    edits.delete_observations(ts, 99, [3])
    assert ts.revision == rev

    with pytest.raises(CoreValidationError):
        edits.delete_observations(ts, 1, [404])
    with pytest.raises(CoreValidationError):
        edits.delete_observations(ts, -1, [3])

    before = ts.revision
    edits.delete_tracks(ts, [3])
    assert ts.revision == before + 1
    assert ts.get(3) is None
    ts.validate()
    with pytest.raises(CoreValidationError):
        edits.delete_tracks(ts, [404])


def test_merge_tracks_overlap_prefers_smaller_id():
    ts = _sample()
    # Overlap at frame 1: track 1 has (10,0), track 3 has (5,5) -> keep track 1 obs
    rev = ts.revision
    keep_id = edits.merge_tracks(ts, [3, 1])
    assert keep_id == 1
    assert ts.revision == rev + 1
    assert ts.ids() == [1]
    track = ts.get(1)
    assert track.frames.tolist() == [0, 1, 2, 3]
    assert track.xs.tolist() == pytest.approx([0.0, 10.0, 20.0, 15.0])
    assert track.ys.tolist() == pytest.approx([0.0, 0.0, 0.0, 5.0])
    assert track.sources.tolist() == [0, 0, 0, 1]
    assert ts.next_id == 4
    ts.validate()

    ts2 = _sample()
    with pytest.raises(CoreValidationError):
        edits.merge_tracks(ts2, [1])
    with pytest.raises(CoreValidationError):
        edits.merge_tracks(ts2, [1, 404])
    assert ts2.ids() == [1, 3]  # failed merge must not mutate


def test_split_track():
    ts = _sample()
    rev = ts.revision
    new_id = edits.split_track(ts, 1, 1)
    assert new_id == 4
    assert ts.revision == rev + 1
    assert ts.get(1).frames.tolist() == [0]
    assert ts.get(4).frames.tolist() == [1, 2]
    assert ts.get(4).xs.tolist() == pytest.approx([10.0, 20.0])
    assert ts.next_id == 5
    ts.validate()

    with pytest.raises(CoreValidationError):
        edits.split_track(ts, 1, 0)
    with pytest.raises(CoreValidationError):
        edits.split_track(ts, 1, 2)
    with pytest.raises(CoreValidationError):
        edits.split_track(ts, 404, 1)


def test_relabel_track():
    ts = _sample()
    rev = ts.revision
    edits.relabel_track(ts, 3, 7)
    assert ts.revision == rev + 1
    assert ts.ids() == [1, 7]
    assert ts.get(7).frames.tolist() == [1, 3]
    assert ts.next_id == 8
    ts.validate()

    edits.relabel_track(ts, 7, 7)  # no-op
    with pytest.raises(CoreValidationError):
        edits.relabel_track(ts, 1, 7)  # conflict
    with pytest.raises(CoreValidationError):
        edits.relabel_track(ts, 404, 9)
    with pytest.raises(CoreValidationError):
        edits.relabel_track(ts, 1, 0)


def test_interpolate_gap_linear_and_preserves_existing():
    ts = TrackSet.from_tracks(
        [Track(1, [0, 4], [0.0, 40.0], [0.0, 20.0], [0, 0])], next_id=2
    )
    rev = ts.revision
    inserted = edits.interpolate_gap(ts, 1, 0, 4)
    assert inserted == 3
    assert ts.revision == rev + 1
    track = ts.get(1)
    assert track.frames.tolist() == [0, 1, 2, 3, 4]
    assert track.xs.tolist() == pytest.approx([0.0, 10.0, 20.0, 30.0, 40.0])
    assert track.ys.tolist() == pytest.approx([0.0, 5.0, 10.0, 15.0, 20.0])
    assert track.sources.tolist() == [0, 2, 2, 2, 0]
    ts.validate()

    # Existing intermediate observation is preserved, only missing gaps inserted
    ts2 = TrackSet.from_tracks(
        [
            Track(
                1,
                [0, 2, 5],
                [0.0, 999.0, 50.0],
                [0.0, 888.0, 25.0],
                [0, 1, 0],
            )
        ],
        next_id=2,
    )
    inserted2 = edits.interpolate_gap(ts2, 1, 0, 5)
    assert inserted2 == 3  # frames 1, 3, 4
    track2 = ts2.get(1)
    assert track2.frames.tolist() == [0, 1, 2, 3, 4, 5]
    assert np.isclose(track2.xs[2], 999.0)
    assert track2.sources[2] == 1
    assert np.isclose(track2.xs[4], 40.0)
    assert track2.sources[4] == 2

    rev = ts2.revision
    assert edits.interpolate_gap(ts2, 1, 0, 5) == 0
    assert ts2.revision == rev
    with pytest.raises(CoreValidationError):
        edits.interpolate_gap(ts2, 1, 5, 0)
    with pytest.raises(CoreValidationError):
        edits.interpolate_gap(ts2, 1, 0, 99)
    with pytest.raises(CoreValidationError):
        edits.interpolate_gap(ts2, 404, 0, 5)


def test_failed_edits_do_not_mutate():
    ts = _sample()
    initial_csr = {k: v.copy() for k, v in ts.to_csr().items()}
    with pytest.raises(CoreValidationError):
        edits.merge_tracks(ts, [1, 404])
    with pytest.raises(CoreValidationError):
        edits.split_track(ts, 1, 0)
    for key, value in initial_csr.items():
        assert np.array_equal(ts.to_csr()[key], value)
    ts.validate()
