from fractions import Fraction

import numpy as np
import pytest

from qtracker.core.analysis import compute_metrics
from qtracker.core.models import ObservationSource, Track, TrackSet, VideoMeta
from qtracker.core.timebase import TimeBase
from qtracker.core.models import Calibration
from src.model.track_adapter import TrackSetAdapter
from src.model.qt_models import AnalyzeResultModel, DataHelper
from tests.fixtures.common import DefaultSettings


def _track_set_adapter():
    ts = TrackSet.from_tracks(
        [
            Track(1, [0, 1, 2], [0.0, 4.0, 8.0], [0.0, 0.0, 0.0]),
            Track(3, [1, 3], [5.0, 6.0], [5.0, 6.0]),
        ],
        next_id=4,
    )
    return TrackSetAdapter(DefaultSettings(), ts)


def test_adapter_queries_and_editing_surface():
    adapter = _track_set_adapter()
    assert adapter.has_particles() is True
    assert adapter.max_particle_id() == 3
    assert adapter.get_all_particle_ids() == [1, 3]
    assert adapter.get_frame_particles(1) == {1: (4.0, 0.0), 3: (5.0, 5.0)}
    assert adapter.get_frame_particles(1, [3]) == {3: (5.0, 5.0)}

    history = adapter.get_particles_before_frame(2)
    assert list(history.keys()) == [1]
    assert history[1][-1] == (8.0, 0.0, 2)
    # track absent in frame 2 should not be returned
    assert 3 not in history
    assert adapter.next_frame(0, 1) == 1
    assert adapter.next_frame(2, 1) is None
    assert adapter.next_frame(0, 99) is None

    # add/update/move/remove via legacy adapter methods (core frames 0-based)
    adapter.add_particle(0, 10, (1.0, 2.0))
    assert adapter.max_particle_id() == 10
    assert adapter.get_frame_particles(0)[10] == (1.0, 2.0)
    adapter.move_particle_by(0, 10, (2.5, -1.5))
    assert adapter.get_frame_particles(0)[10] == (3.5, 0.5)
    adapter.move_particles_by(0, [1, 10], (0.0, 1.0))
    assert adapter.get_frame_particles(0)[1] == (0.0, 1.0)
    adapter.remove_particle(0, 10)
    assert 10 not in adapter.get_frame_particles(0)
    adapter.remove_particles(1, [1, 3])
    assert adapter.get_frame_particles(1) == {}
    adapter.add_frame_particles(4, {7: (7.0, 8.0)})
    assert adapter.get_frame_particles(4)[7] == (7.0, 8.0)
    adapter.remove_frame_particles(4)
    assert adapter.get_frame_particles(4) == {}

    # merge returns frames and keeps smallest id (overlap prefers smaller id)
    adapter2 = _track_set_adapter()
    frames = adapter2.combine_particles([3, 1])
    assert frames == [0, 1, 2, 3]
    assert adapter2.get_all_particle_ids() == [1]
    assert adapter2.get_frame_particles(1)[1] == (4.0, 0.0)
    assert adapter2.combine_particles([1]) == []

    adapter2.clear()
    assert adapter2.has_particles() is False
    assert adapter2.max_particle_id() == 0
    adapter2.load_track_set(TrackSet.from_tracks([Track(2, [0], [1.0], [2.0])]))
    assert adapter2.get_all_particle_ids() == [2]


def test_adapter_analyze_particle_data_matches_core_metrics():
    adapter = _track_set_adapter()
    fps = 10.0
    scale = 2.0
    data = adapter.analyze_particle_data(fps, scale)
    assert set(data.keys()) == {1, 3}

    # compare with core metrics directly
    meta = VideoMeta(width=1, height=1, fps=Fraction(10, 1), frame_count=None)
    result = compute_metrics(adapter.track_set, TimeBase(meta), Calibration(px_per_um=scale))
    rows = [row for row in data[1]]
    assert [row.frame for row in rows] == [1, 2, 3]
    first = rows[0]
    assert first.frame == 1 and first.particle_id == 1
    assert first.duration == 0.0 and first.distance == 0.0 and first.angle == 0.0
    assert first.x_px == pytest.approx(0.0)
    # frame 2: 4 px = 2 um in 0.1 s -> speed 20 um/s, angle 90 deg
    second = rows[1]
    assert second.duration == pytest.approx(0.1)
    assert second.x_micro == pytest.approx(2.0)
    assert second.distance == pytest.approx(2.0)
    assert second.angle == pytest.approx(90.0)
    assert second.velocity == pytest.approx(20.0)
    # matches vectorized metrics values
    index_second = 1
    assert second.x_micro == pytest.approx(float(result.obs_x[index_second]))
    assert second.distance == pytest.approx(float(result.obs_distance[index_second]))
    assert second.angle == pytest.approx(float(result.obs_angle_deg[index_second]))

    # subset and missing ids
    one = adapter.analyze_particle_data(fps, scale, particle_ids=1)
    assert list(one.keys()) == [1]
    missing = adapter.analyze_particle_data(fps, scale, particle_ids=[99])
    assert missing == {99: []}
    # cache invalidates after an edit
    adapter.move_particle_by(2, 1, (0.0, 4.0))
    updated = adapter.analyze_particle_data(fps, scale, particle_ids=1)[1]
    assert updated[-1].angle != pytest.approx(90.0)
    assert updated[-1].angle == pytest.approx(45.0)
    assert updated[-1].distance == pytest.approx(2.0 * 2 ** 0.5)


def test_data_helper_load_track_set_and_items(qapp):
    helper = DataHelper(DefaultSettings())
    ts = TrackSet.from_tracks(
        [Track(1, [0, 1], [10.0, 12.0], [20.0, 22.0])], next_id=2
    )
    helper.load_track_set(ts)
    assert helper.has_particles() is True
    assert helper.max_particle_id() == 1
    assert helper.get_all_particle_ids() == [1]
    assert len(helper.get_particle_items(0)) == 1
    assert helper.get_particle_items(1)
    assert len(helper.get_trajectory_items(1)) == 1
    assert helper.get_frame_label_item(5) is not None
    model = helper.get_analyze_result_model(1)
    assert isinstance(model, AnalyzeResultModel)
    assert model.rowCount() == 0  # not calculated yet
    helper.add_particle(0, 2, (30.0, 40.0))
    assert helper.max_particle_id() == 2
    helper.clear()
    assert helper.has_particles() is False
