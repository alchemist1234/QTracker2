from fractions import Fraction

import pytest

from qtracker.core.errors import CoreValidationError
from qtracker.core.models import ROI, Calibration, FrameRange, Track, TrackSet, VideoMeta
from qtracker.core.params import AnalysisParams, DisplaySettings
from qtracker.core.project import Document, ProjectData


def _base():
    meta = VideoMeta(width=100, height=80, fps=Fraction(10, 1), frame_count=10)
    data = ProjectData(
        source_meta=meta,
        source_path=None,
        frame_range=FrameRange(1, 8),
        analysis_roi=ROI(2, 2, 30, 20),
        export_roi=ROI(5, 5, 20, 20),
        params=AnalysisParams(),
        calibration=Calibration(px_per_um=2.0),
        display=DisplaySettings(show_particles=False),
        tracks=TrackSet.from_tracks([Track(1, [0, 1], [1, 2], [3, 4])], next_id=5),
    )
    return data


def test_document_effective_params_and_touch_mark_saved(tmp_path):
    data = _base()
    doc = Document(data)
    effective = doc.effective_analysis_params()
    assert effective.frame_range == FrameRange(1, 8)
    assert effective.roi == ROI(2, 2, 30, 20)
    assert data.params.frame_range is None and data.params.roi is None
    assert doc.revision == 0 and doc.track_revision == data.tracks.revision
    doc.touch()
    assert doc.revision == 1
    target = tmp_path / "a.qtrk"
    doc.mark_saved(target)
    assert doc.path == target and doc.dirty is False


def test_document_clone_data_is_independent():
    data = _base()
    doc = Document(data)
    snapshot = doc.snapshot_for_save()
    assert snapshot is not data
    assert snapshot.tracks is not data.tracks
    assert snapshot.params is not data.params
    assert snapshot.display is not data.display
    snapshot.tracks.remove_track(1)
    snapshot.params.detection.threshold = 99
    snapshot.display.show_particles = True
    assert len(data.tracks) == 1
    assert data.params.detection.threshold != 99
    assert data.display.show_particles is False


def test_trackset_copy_and_subset_preserve_next_id_and_revision():
    ts = TrackSet.from_tracks([Track(1, [0], [1], [2]), Track(3, [1, 2], [3, 4], [5, 6])], next_id=7)
    ts.revision = 4
    copied = ts.copy()
    assert copied is not ts
    assert copied.ids() == [1, 3]
    assert copied.next_id == 7 and copied.revision == 4
    copied.remove_track(1)
    assert ts.ids() == [1, 3]
    subset = ts.subset([3, 99, 1, 3])
    assert subset.ids() == [1, 3]
    assert subset.next_id == 7
    assert subset.get(3).frames.tolist() == [1, 2]
    empty = ts.subset([999])
    assert len(empty) == 0
    assert empty.next_id == 7
    bad = ts.copy()
    bad.next_id = 0
    with pytest.raises(CoreValidationError):
        bad.validate()
