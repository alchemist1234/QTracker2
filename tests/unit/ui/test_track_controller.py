from fractions import Fraction

import pytest

from qtracker.core.models import Calibration, FrameRange, ROI, Track, TrackSet, VideoMeta
from qtracker.core.params import DisplaySettings
from qtracker.core.timebase import TimeBase
from qtracker.ui.track_controller import TrackController


def _controller_with_tracks() -> TrackController:
    meta = VideoMeta(width=100, height=80, fps=Fraction(10, 1), frame_count=10)
    controller = TrackController()
    controller.set_meta(meta, TimeBase(meta))
    ts = TrackSet.from_tracks(
        [
            Track(1, [0, 1, 2], [10, 20, 30], [10, 10, 10]),
            Track(2, [0, 2], [50, 60], [20, 30]),
        ],
        next_id=3,
    )
    controller.set_track_set(ts)
    return controller


def test_controller_state_signals_and_display_list_cache(qapp):
    controller = _controller_with_tracks()
    events = []
    controller.sig_tracks_changed.connect(lambda: events.append("tracks"))
    controller.sig_frame_changed.connect(lambda f: events.append(("frame", f)))
    controller.sig_selection_changed.connect(lambda s: events.append(("selection", s)))
    controller.sig_display_changed.connect(lambda: events.append("display"))
    controller.sig_error.connect(lambda e: events.append(("error", e)))
    controller.sig_roi_changed.connect(lambda: events.append("roi"))

    assert controller.current_frame == 0
    controller.set_frame(2)
    assert controller.current_frame == 2 and ("frame", 2) in events
    controller.set_frame(2)
    assert events.count(("frame", 2)) == 1
    controller.set_frame(99)
    assert any(e[0] == "error" for e in events if isinstance(e, tuple))

    controller.set_selection([2, 1])
    assert controller.selection == frozenset({1, 2})
    controller.set_selection([1, 2])
    # selection signal only once for same set
    assert sum(1 for e in events if isinstance(e, tuple) and e[0] == "selection") == 1

    dl1 = controller.display_list()
    dl2 = controller.display_list()
    assert dl1 is dl2
    assert dl1.frame_index == 2
    assert [p.track_id for p in dl1.primitives if hasattr(p, "track_id") and type(p).__name__ == "DrawPoint"] == [1, 2]
    # selection reflected
    assert all(p.selected for p in dl1.primitives if type(p).__name__ == "DrawPoint")
    # direct attribute change invalidates cache
    controller.display = DisplaySettings(show_particles=False)
    dl3 = controller.display_list()
    assert dl3 is not dl1
    assert not any(type(p).__name__ == "DrawPoint" for p in dl3.primitives)
    # frame change invalidates
    controller.set_frame(1)
    dl4 = controller.display_list()
    assert dl4 is not dl3 and dl4.frame_index == 1
    # display setter emits and invalidates
    controller.set_display(DisplaySettings(show_frame_label=False))
    dl5 = controller.display_list()
    assert dl5 is not dl4
    # undo direct display change via setter
    controller.set_display(controller.display)
    assert events.count("display") >= 1


def test_controller_filter_and_rois(qapp):
    controller = _controller_with_tracks()
    events = []
    controller.sig_roi_changed.connect(lambda: events.append("roi"))
    controller.sig_display_changed.connect(lambda: events.append("display"))
    controller.set_filter([1])
    assert controller.filter_ids == frozenset({1})
    dl = controller.display_list()
    ids = [p.track_id for p in dl.primitives if type(p).__name__ == "DrawPoint"]
    assert ids == [1]
    controller.set_filter(set())
    dl_empty = controller.display_list()
    assert not any(type(p).__name__ == "DrawPoint" for p in dl_empty.primitives)
    controller.set_filter(None)
    assert controller.filter_ids is None

    controller.set_export_roi(ROI(5, 5, 20, 20))
    assert controller.export_roi == ROI(5, 5, 20, 20)
    controller.set_analysis_roi(ROI(1, 1, 10, 10))
    assert controller.analysis_roi == ROI(1, 1, 10, 10)
    assert events.count("roi") == 2
    # out of bounds rejected with sig_error
    errors = []
    controller.sig_error.connect(errors.append)
    controller.set_export_roi(ROI(90, 70, 30, 30))
    assert errors and controller.export_roi == ROI(5, 5, 20, 20)
    # metadata size change clears ROIs
    controller.set_meta(VideoMeta(width=200, height=100, fps=Fraction(10, 1), frame_count=10))
    assert controller.export_roi is None and controller.analysis_roi is None


def test_controller_add_move_delete_merge_split_relabel(qapp):
    controller = _controller_with_tracks()
    changed = []
    errors = []
    controller.sig_tracks_changed.connect(lambda: changed.append(controller.track_set.revision))
    controller.sig_error.connect(errors.append)

    rev0 = controller.track_set.revision
    new_id = controller.add_observation_at(1, 15.0, 25.0)
    assert new_id == 3
    track = controller.track_set.get(3)
    assert track.frames.tolist() == [1] and track.xs[0] == pytest.approx(15.0)
    assert controller.track_set.revision > rev0
    assert changed

    # explicit id add create
    assert controller.add_observation_at(1, 70.0, 40.0, 7) == 7
    assert controller.track_set.get(7) is not None
    # next id is max+1
    assert controller.next_particle_id() == 8
    # invalid coordinate emits error, no raise
    assert controller.add_observation_at(1, float("nan"), 2.0) is None
    assert errors

    # move selected atomically
    controller.set_selection([1, 2])
    controller.set_frame(2)
    controller.move_selected(2, {1: (1.5, -0.5), 2: (2.5, 3.5)})
    assert controller.track_set.get(1).get(2) == pytest.approx((31.5, 9.5))
    assert controller.track_set.get(2).get(2) == pytest.approx((62.5, 33.5))
    # missing observation errors and leaves other track unchanged? prevalidation fails before edits
    before = controller.track_set.get(1).get(2)
    revision_before = controller.track_set.revision
    errors.clear()
    controller.move_selected(2, {1: (1.0, 1.0), 3: (1.0, 1.0)})
    assert errors and controller.track_set.revision == revision_before
    assert controller.track_set.get(1).get(2) == before

    # delete observation of selected track at frame 0 (removes track 2? track2 has frame0,2 -> frame0 deleted)
    controller.set_selection([2])
    controller.delete_selected(0)
    assert controller.track_set.get(2).frames.tolist() == [2]
    # deleting only observation removes track and selection
    controller.set_selection([7])
    controller.delete_selected(1)
    assert controller.track_set.get(7) is None
    assert controller.selection == frozenset()

    # merge selected
    track_a = controller.track_set.get(1)
    track_b_id = controller.add_observation_at(5, 33.0, 44.0)
    controller.set_selection([1, track_b_id])
    keep = controller.merge_selected()
    assert keep == 1 and controller.selection == frozenset({1})
    assert controller.track_set.get(track_b_id) is None
    assert controller.track_set.get(1).get(5) == pytest.approx((33.0, 44.0))
    # merge invalid selection emits error
    errors.clear()
    controller.set_selection([1])
    assert controller.merge_selected() is None and errors

    # split track at frame 5 -> new track id
    new_split_id = controller.split_track_at(1, 5)
    assert new_split_id is not None
    assert controller.track_set.get(1).get(5) is None
    assert controller.track_set.get(new_split_id).get(5) == pytest.approx((33.0, 44.0))
    # invalid split frame error
    errors.clear()
    assert controller.split_track_at(1, 99) is None and errors

    # relabel selection follows new id
    controller.set_selection([new_split_id])
    controller.relabel_track(new_split_id, 50)
    assert controller.selection == frozenset({50})
    assert controller.track_set.get(50) is not None and controller.track_set.get(new_split_id) is None
    # relabel to existing id error
    errors.clear()
    controller.relabel_track(50, 1)
    assert errors and controller.track_set.get(50) is not None

    # delete selected tracks
    controller.set_selection([50])
    controller.delete_selected_tracks()
    assert controller.track_set.get(50) is None
    assert controller.selection == frozenset()


def test_controller_calibration_updates_timebase_and_display(qapp):
    controller = _controller_with_tracks()
    controller.set_calibration(Calibration(px_per_um=2.0))
    assert controller.calibration.px_per_um == 2.0
    assert controller.timebase is not None
    dl = controller.display_list()
    assert dl.build_revision == controller.track_set.revision
    controller.set_calibration(Calibration(px_per_um=2.0))
    # same calibration no error
    assert controller.timebase.fps == Fraction(10, 1)
