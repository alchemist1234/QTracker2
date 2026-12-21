import numpy as np
import pytest
from PySide6.QtGui import QUndoStack

from qtracker.core.errors import CoreValidationError
from qtracker.core.models import ObservationSource, Track, TrackSet
from qtracker.ui.commands import (
    DeleteObservationsCommand,
    DeleteTrackCommand,
    InterpolateGapCommand,
    MergeTracksCommand,
    RelabelTrackCommand,
    ReplaceTracksCommand,
    SetObservationCommand,
    SplitTrackCommand,
)


def _ts():
    return TrackSet.from_tracks(
        [
            Track(1, [0, 1, 2], [0.0, 10.0, 20.0], [0.0, 0.0, 0.0]),
            Track(2, [0, 2], [50.0, 60.0], [10.0, 30.0]),
        ],
        next_id=5,
    )


def _equal(ts, ids, frames):
    assert ts.ids() == ids
    for tid, expected in frames.items():
        track = ts.get(tid)
        assert track is not None
        assert track.frames.tolist() == expected[0]
        assert np.allclose(track.xs, expected[1])
        assert np.allclose(track.ys, expected[2])


def _assert_valid(ts):
    ts.validate()


def test_set_observation_add_update_and_next_id_no_reuse():
    ts = _ts()
    stack = QUndoStack()
    stack.push(SetObservationCommand(ts, 1, 1, 99.0, 88.0))
    assert ts.get(1).get(1) == pytest.approx((99.0, 88.0))
    _assert_valid(ts)
    stack.undo()
    assert ts.get(1).get(1) == pytest.approx((10.0, 0.0))
    stack.redo()
    assert ts.get(1).get(1) == pytest.approx((99.0, 88.0))

    cmd = SetObservationCommand(ts, None, 3, 5.0, 6.0)
    stack.push(cmd)
    new_id = cmd.resolved_track_id
    assert new_id == 5 and ts.next_id >= 6
    assert ts.get(new_id).get(3) == pytest.approx((5.0, 6.0))
    stack.undo()
    assert ts.get(new_id) is None
    assert ts.next_id >= 6
    stack.redo()
    assert ts.get(new_id) is not None
    # Adding another new track never reuses id 5
    cmd2 = SetObservationCommand(ts, None, 4, 1.0, 2.0)
    stack.push(cmd2)
    assert cmd2.resolved_track_id == 6
    _assert_valid(ts)


def test_delete_merge_split_relabel_interpolate_roundtrip():
    ts = _ts()
    stack = QUndoStack()
    # delete observations at frame 0 for track 1 -> track still has frames 1,2
    stack.push(DeleteObservationsCommand(ts, 0, [1, 2]))
    assert ts.get(1).frames.tolist() == [1, 2]
    assert ts.get(2).frames.tolist() == [2]
    stack.undo()
    assert ts.get(1).get(0) == pytest.approx((0.0, 0.0))
    assert ts.get(2).get(0) == pytest.approx((50.0, 10.0))
    stack.redo()

    # merge tracks
    merge = MergeTracksCommand(ts, [1, 2])
    stack.push(merge)
    assert merge.kept_id == 1 and ts.get(2) is None
    assert ts.get(1).get(0) is None
    assert ts.get(1).get(1) == pytest.approx((10.0, 0.0))
    assert ts.get(1).get(2) == pytest.approx((20.0, 0.0))  # smaller id wins overlap
    stack.undo()
    assert ts.get(1).frames.tolist() == [1, 2]
    assert ts.get(2) is not None

    # split
    split = SplitTrackCommand(ts, 1, 2)
    stack.push(split)
    assert split.new_track_id == 5
    assert ts.get(1).frames.tolist() == [1]
    assert ts.get(5).frames.tolist() == [2]
    stack.undo()
    assert ts.get(1).frames.tolist() == [1, 2]
    assert ts.get(5) is None
    stack.redo()
    assert ts.get(1).frames.tolist() == [1]

    # relabel
    relabel = RelabelTrackCommand(ts, 5, 9)
    stack.push(relabel)
    assert ts.get(5) is None and ts.get(9) is not None
    stack.undo()
    assert ts.get(9) is None and ts.get(5) is not None
    stack.redo()
    assert ts.get(9) is not None

    # interpolate gap on a fresh track set
    ts2 = TrackSet.from_tracks([Track(1, [0, 3], [0.0, 9.0], [0.0, 0.0])], next_id=2)
    stack2 = QUndoStack()
    interp = InterpolateGapCommand(ts2, 1, 0, 3)
    stack2.push(interp)
    assert interp.inserted == 2
    assert ts2.get(1).frames.tolist() == [0, 1, 2, 3]
    assert ts2.get(1).get(1) == pytest.approx((3.0, 0.0))
    assert int(ts2.get(1).sources[1]) == int(ObservationSource.INTERPOLATED)
    stack2.undo()
    assert ts2.get(1).frames.tolist() == [0, 3]
    stack2.redo()
    assert ts2.get(1).frames.tolist() == [0, 1, 2, 3]

    delete_track = DeleteTrackCommand(ts, 9)
    stack.push(delete_track)
    assert ts.get(9) is None
    stack.undo()
    assert ts.get(9) is not None
    _assert_valid(ts)


def test_replace_tracks_command_roundtrip():
    old = TrackSet.from_tracks([Track(1, [0, 1], [1, 2], [3, 4])], next_id=2)
    ts = old.copy()
    new = TrackSet.from_tracks(
        [Track(2, [0, 2], [5, 6], [7, 8]), Track(3, [1], [9], [10])], next_id=4
    )
    stack = QUndoStack()
    cmd = ReplaceTracksCommand(ts, new, old_tracks=old)
    stack.push(cmd)
    _equal(ts, [2, 3], {2: ([0, 2], [5, 6], [7, 8]), 3: ([1], [9], [10])})
    stack.undo()
    _equal(ts, [1], {1: ([0, 1], [1, 2], [3, 4])})
    _assert_valid(ts)
    stack.redo()
    _equal(ts, [2, 3], {2: ([0, 2], [5, 6], [7, 8]), 3: ([1], [9], [10])})
    _assert_valid(ts)


def test_commands_raise_on_invalid_direct_redo():
    ts = _ts()
    with pytest.raises(CoreValidationError):
        MergeTracksCommand(ts, [1]).redo()
    with pytest.raises(CoreValidationError):
        SplitTrackCommand(ts, 1, 0).redo()
    with pytest.raises(CoreValidationError):
        RelabelTrackCommand(ts, 1, 2).redo()
    with pytest.raises(CoreValidationError):
        InterpolateGapCommand(ts, 1, 0, 99).redo()
