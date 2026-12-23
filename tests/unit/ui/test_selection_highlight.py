"""Selection synchronization between the particle list, controller and canvas."""

from __future__ import annotations

from PySide6.QtWidgets import QMessageBox

from qtracker.core.config import AppSettings
from qtracker.core.models import Track, TrackSet
from qtracker.core.render import DrawPoint
from qtracker.ui.controllers import DocumentController
from qtracker.ui.main_window import MainWindow
from tests.fixtures.video_factory import make_video


def test_selection_from_list_and_controller_marks_canvas_points(qapp, qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    ctrl = DocumentController(
        app_settings=AppSettings(auto_analyze_on_open=False, auto_preview=False),
        app_settings_path=tmp_path / "settings.json",
        autosave_dir=tmp_path / "autosave",
        presets_dir=tmp_path / "presets",
    )
    window = MainWindow(ctrl)
    qtbot.addWidget(window)
    window.resize(1000, 700)
    window.show()
    qtbot.waitExposed(window)
    try:
        video = make_video(tmp_path / "v.avi", width=160, height=120, frame_count=4, fps=10, pattern="blobs")
        ready = []
        ctrl.sig_frame_ready.connect(lambda i, g, a: ready.append(i))
        assert window.open_path(video) is True
        qtbot.waitUntil(lambda: ctrl.meta_ready and 0 in ready, timeout=5000)
        ctrl.document.data.tracks = TrackSet.from_tracks(
            [Track(1, [0, 1], [20.0, 30.0], [30.0, 30.0]), Track(2, [0, 1], [80.0, 90.0], [60.0, 60.0])],
            next_id=3,
        )
        ctrl.sig_tracks_changed.emit()
        qapp.processEvents()

        def selected_flags():
            points = [p for p in window.canvas.display_list().primitives if isinstance(p, DrawPoint)]
            return {p.track_id: p.selected for p in points}

        ctrl.set_selection([1])
        qapp.processEvents()
        assert window.particle_list.selected_ids() == frozenset({1})
        assert window.canvas.selection() == frozenset({1})
        assert selected_flags() == {1: True, 2: False}

        # Selecting a row in the particle list updates the controller and canvas highlight.
        model = window.particle_list.model
        row = model.row_for_track_id(2)
        window.particle_list.table_view.selectRow(row)
        qapp.processEvents()
        assert ctrl.selection == frozenset({2})
        assert window.canvas.selection() == frozenset({2})
        assert selected_flags() == {1: False, 2: True}
    finally:
        ctrl._ask_save_changes = lambda: "discard"
        ctrl.shutdown()
        window.close()
