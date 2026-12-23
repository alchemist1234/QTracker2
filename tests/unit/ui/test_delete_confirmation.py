"""Confirmation prompt tests for deleting observations and tracks."""

from __future__ import annotations

from PySide6.QtWidgets import QMessageBox

from qtracker.core.config import AppSettings
from qtracker.core.models import Track, TrackSet
from qtracker.ui.controllers import DocumentController
from qtracker.ui.main_window import MainWindow
from tests.fixtures.video_factory import make_video


def _make_window(tmp_path, qtbot):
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
    video = make_video(tmp_path / "v.avi", width=160, height=120, frame_count=4, fps=10, pattern="blobs")
    ready = []
    ctrl.sig_frame_ready.connect(lambda i, g, a: ready.append(i))
    assert window.open_path(video) is True
    qtbot.waitUntil(lambda: ctrl.meta_ready and 0 in ready, timeout=5000)
    tracks = TrackSet.from_tracks(
        [Track(1, [0, 1], [10.0, 20.0], [10.0, 10.0]), Track(2, [0], [50.0], [20.0])],
        next_id=3,
    )
    ctrl.document.data.tracks = tracks
    ctrl.sig_tracks_changed.emit()
    ctrl.set_selection([1])
    ctrl.set_frame(0)
    return window, ctrl


def test_delete_observations_requires_confirmation(qapp, qtbot, tmp_path, monkeypatch):
    window, ctrl = _make_window(tmp_path, qtbot)
    calls = []
    try:
        monkeypatch.setattr(
            QMessageBox,
            "question",
            lambda *args, **kwargs: calls.append(args) or QMessageBox.StandardButton.No,
        )
        window.action_delete.trigger()
        assert len(calls) == 1
        assert "确认删除观测" in calls[0][1]
        assert "1" in calls[0][2]
        assert ctrl.document.data.tracks.get(1).get(0) is not None

        monkeypatch.setattr(
            QMessageBox,
            "question",
            lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
        )
        window.action_delete.trigger()
        assert ctrl.document.data.tracks.get(1).get(0) is None
        assert ctrl.document.data.tracks.get(1).get(1) is not None
    finally:
        ctrl._ask_save_changes = lambda: "discard"
        ctrl.shutdown()
        window.close()


def test_delete_tracks_requires_confirmation_including_context_path(qapp, qtbot, tmp_path, monkeypatch):
    window, ctrl = _make_window(tmp_path, qtbot)
    calls = []
    try:
        monkeypatch.setattr(
            QMessageBox,
            "question",
            lambda *args, **kwargs: calls.append(args) or QMessageBox.StandardButton.No,
        )
        window.action_delete_tracks.trigger()
        assert len(calls) == 1
        assert "确认删除轨迹" in calls[0][1]
        assert "1" in calls[0][2]
        assert ctrl.document.data.tracks.get(1) is not None

        window._on_context_action("delete_tracks", {"selection": {2}, "track_id": 2})
        assert len(calls) == 2
        assert ctrl.document.data.tracks.get(2) is not None

        monkeypatch.setattr(
            QMessageBox,
            "question",
            lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
        )
        window.action_delete_tracks.trigger()
        assert ctrl.document.data.tracks.get(2) is None
        assert ctrl.document.data.tracks.get(1) is not None
        assert len(ctrl.document.data.tracks) == 1
    finally:
        ctrl._ask_save_changes = lambda: "discard"
        ctrl.shutdown()
        window.close()


def test_delete_key_works_when_particle_list_has_focus(qapp, qtbot, tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    window, ctrl = _make_window(tmp_path, qtbot)
    calls = []
    try:
        table = window.particle_list.table_view
        table.setFocus()
        qapp.processEvents()
        monkeypatch.setattr(
            QMessageBox,
            "question",
            lambda *args, **kwargs: calls.append(args) or QMessageBox.StandardButton.No,
        )
        QTest.keyClick(table, Qt.Key.Key_Delete)
        qapp.processEvents()
        assert len(calls) == 1
        assert "确认删除观测" in calls[0][1]
        assert ctrl.document.data.tracks.get(1).get(0) is not None

        monkeypatch.setattr(
            QMessageBox,
            "question",
            lambda *args, **kwargs: calls.append(args) or QMessageBox.StandardButton.Yes,
        )
        QTest.keyClick(table, Qt.Key.Key_Delete)
        qapp.processEvents()
        assert len(calls) == 2
        assert ctrl.document.data.tracks.get(1).get(0) is None

        monkeypatch.setattr(
            QMessageBox,
            "question",
            lambda *args, **kwargs: calls.append(args) or QMessageBox.StandardButton.No,
        )
        QTest.keyClick(table, Qt.Key.Key_Delete, Qt.KeyboardModifier.ControlModifier)
        qapp.processEvents()
        assert len(calls) == 3
        assert "确认删除轨迹" in calls[2][1]
        assert ctrl.document.data.tracks.get(1) is not None

        # Typing Delete in the filter box must not delete particles.
        window.particle_list.filter_edit.setFocus()
        window.particle_list.filter_edit.setText("1")
        qapp.processEvents()
        QTest.keyClick(window.particle_list.filter_edit, Qt.Key.Key_Delete)
        qapp.processEvents()
        assert len(calls) == 3
        assert ctrl.document.data.tracks.get(1) is not None
        assert ctrl.document.data.tracks.get(1).get(1) is not None
    finally:
        ctrl._ask_save_changes = lambda: "discard"
        ctrl.shutdown()
        window.close()
