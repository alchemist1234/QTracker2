"""Regression tests for v3.0-v3.4 UI review fixes."""

from __future__ import annotations

from fractions import Fraction
from types import SimpleNamespace

import numpy as np
from PySide6.QtCore import QPersistentModelIndex, Qt
from PySide6.QtGui import QImage

from qtracker.core.models import Calibration, FrameRange, ROI, Track, TrackSet, VideoMeta
from qtracker.core.params import AnalysisParams, DisplaySettings
from qtracker.core.project import ProjectData
from qtracker.ui.canvas import CanvasWidget
from qtracker.ui.dialogs.export_wizard import ExportWizard
from qtracker.ui.models import ParticleListModel
from qtracker.ui.panels.particle_list_panel import ParticleListPanel
from qtracker.ui.widgets.toast import ToastWidget


def _track_set():
    return TrackSet.from_tracks(
        [
            Track(1, [0, 1], [10.0, 12.0], [20.0, 22.0]),
            Track(2, [0, 1], [30.0, 32.0], [40.0, 42.0]),
            Track(3, [0], [50.0], [50.0]),
        ],
        next_id=4,
    )


def test_particle_list_preserves_selection_across_model_resets(qtbot):
    panel = ParticleListPanel()
    qtbot.addWidget(panel)
    ts = _track_set()
    panel.set_track_set(ts)
    panel.set_selection({1})
    assert panel.selected_ids() == frozenset({1})
    emitted = []
    panel.sig_selection_changed.connect(emitted.append)
    # Model resets triggered by metrics/tracks/filter updates must not clear selection.
    panel.set_metrics(None)
    panel.set_track_set(ts, metrics=None)
    panel.set_filter_ids({1, 2})
    panel.set_filter_ids({2})
    panel.set_filter_ids({1, 2})
    assert emitted == []
    assert panel.selected_ids() == frozenset({1})


def test_particle_model_sort_updates_persistent_indexes():
    model = ParticleListModel(track_set=_track_set())
    persistent = QPersistentModelIndex(model.index(0, 0))
    assert model.data(persistent, Qt.ItemDataRole.UserRole) == 1
    model.sort(0, Qt.SortOrder.DescendingOrder)
    assert model.data(persistent, Qt.ItemDataRole.UserRole) == 1
    assert persistent.row() == 2


def test_particle_model_clears_stale_metrics_when_set_to_none():
    model = ParticleListModel(track_set=_track_set())
    # set_track_set without metrics must clear previously attached metrics
    fake_metrics = SimpleNamespace(
        summaries={1: SimpleNamespace(mean_speed=12.0)},
        units=SimpleNamespace(speed="px/s"),
    )
    model.set_track_set(_track_set(), metrics=fake_metrics)
    assert model._metrics is fake_metrics
    model.set_track_set(_track_set(), metrics=None)
    assert model._metrics is None


def test_canvas_preview_mask_draws_inside_roi_rect(qtbot):
    widget = CanvasWidget()
    qtbot.addWidget(widget)
    widget.resize(200, 100)
    widget.set_frame_size(200, 100)
    black = np.zeros((100, 200, 3), dtype=np.uint8)
    widget.set_image(black, frame_index=0)
    widget._scale = 1.0
    widget._offset = widget._offset * 0.0
    widget._fit_mode = False
    widget.show()
    qtbot.waitExposed(widget)
    mask = np.ones((10, 20), dtype=np.uint8) * 255
    widget.set_preview_mask(mask, ROI(50, 20, 20, 10))
    image: QImage = widget.grab().toImage()
    inside = image.pixelColor(60, 25)
    outside = image.pixelColor(10, 10)
    assert inside.green() > inside.red() and inside.green() > inside.blue()
    assert outside.green() == 0 and outside.red() == 0


def test_toast_hides_when_last_toast_removed(qtbot):
    parent = SimpleNamespace()
    from PySide6.QtWidgets import QWidget

    host = QWidget()
    qtbot.addWidget(host)
    host.resize(400, 300)
    toast = ToastWidget(host)
    host.show()
    qtbot.waitExposed(host)
    frame = toast.show_toast("info", "hello", timeout_ms=1000)
    toast.show()
    assert toast.isVisible()
    toast._remove(frame)
    assert not toast.isVisible()
    assert toast.active_messages() == []


def test_export_wizard_uses_initial_scope_ids(qtbot):
    meta = VideoMeta(width=100, height=80, fps=Fraction(10, 1), frame_count=10)
    data = ProjectData(
        source_meta=meta,
        source_path=None,
        frame_range=None,
        analysis_roi=None,
        export_roi=None,
        params=AnalysisParams(),
        calibration=Calibration(),
        display=DisplaySettings(),
        tracks=_track_set(),
    )
    fake_controller = SimpleNamespace(
        document=SimpleNamespace(data=data),
        selection=frozenset(),
        filter_ids=frozenset({2}),
        app_settings=SimpleNamespace(export_defaults=None),
        is_read_only=False,
    )
    wizard = ExportWizard(fake_controller, initial_scope_ids=(2, 3))
    qtbot.addWidget(wizard)
    assert wizard.scope_selection_radio.isChecked()
    assert wizard.scope_selection_radio.isEnabled()
    assert "2" in wizard.scope_selection_radio.text()
    assert wizard._selected_scope_ids() == (2, 3)
    wizard.set_type("csv")
    assert wizard.data_kwargs()["scope_ids"] == (2, 3)


def test_particle_list_columns_stay_compact_when_panel_widens(qtbot):
    panel = ParticleListPanel()
    qtbot.addWidget(panel)
    panel.resize(260, 400)
    panel.set_track_set(_track_set())
    panel.show()
    qtbot.waitExposed(panel)
    header = panel.table_view.horizontalHeader()
    assert not header.stretchLastSection()
    widths = [header.sectionSize(col) for col in range(panel.model.columnCount())]
    # Short content must not get the old fixed 100px-wide columns.
    assert max(widths) < 100
    panel.resize(600, 400)
    qtbot.wait(20)
    assert [header.sectionSize(col) for col in range(panel.model.columnCount())] == widths
    # Rebuilding data refits columns without stretching them.
    panel.set_track_set(_track_set())
    qtbot.wait(20)
    assert header.sectionSize(5) < 100


def test_particle_list_uses_row_text_color_and_no_color_column():
    model = ParticleListModel(track_set=_track_set())
    assert "颜色" not in ParticleListModel.HEADERS
    assert model.columnCount() == 6
    model.set_particle_colors(["#ff0000", "#00ff00", "#0000ff"])
    assert model.data(model.index(0, 0), Qt.ItemDataRole.ForegroundRole).name() == "#ff0000"
    assert model.data(model.index(1, 5), Qt.ItemDataRole.ForegroundRole).name() == "#00ff00"
    assert model.data(model.index(2, 3), Qt.ItemDataRole.ForegroundRole).name() == "#0000ff"
    assert model.data(model.index(0, 1), Qt.ItemDataRole.DisplayRole) == 2
    # Sorting uses the new column layout (col 1 = observation count).
    model.sort(1, Qt.SortOrder.DescendingOrder)
    assert model.track_id_at(0) == 2
