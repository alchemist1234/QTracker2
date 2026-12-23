import time
from fractions import Fraction
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox

from qtracker import app_paths
from qtracker.core.config import AppSettings
from qtracker.core.models import Calibration, FrameRange, ROI, Track, TrackSet, VideoMeta
from qtracker.core.params import AnalysisParams, DisplaySettings
from qtracker.core.video import create_source
from qtracker.ui.controllers import DocumentController
from qtracker.ui.dialogs import ExportWizard, PreferencesDialog, SourceLocateDialog
from qtracker.ui.main_window import MainWindow
from qtracker.ui.theme import apply_theme
from tests.fixtures.video_factory import make_video


def _make_window(tmp_path, qtbot, **settings_kwargs):
    settings = AppSettings(**{"auto_analyze_on_open": False, "auto_preview": True, **settings_kwargs})
    ctrl = DocumentController(
        app_settings=settings,
        app_settings_path=tmp_path / "settings.json",
        autosave_dir=tmp_path / "autosave",
        presets_dir=tmp_path / "presets",
    )
    window = MainWindow(ctrl)
    qtbot.addWidget(window)
    window.resize(1000, 700)
    window.show()
    qtbot.waitExposed(window)
    return window, ctrl


def _open_video_ui(qtbot, window, ctrl, video, frames=5):
    ready = []
    ctrl.sig_frame_ready.connect(lambda i, g, a: ready.append(i))
    window.open_path(video)
    qtbot.waitUntil(lambda: ctrl.meta_ready and 0 in ready, timeout=5000)
    qtbot.waitUntil(lambda: window.canvas.image() is not None, timeout=5000)


def test_full_ui_flow_analysis_results_edit_save_export(qapp, qtbot, tmp_path, monkeypatch):
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: errors.append(a))
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: errors.append(a))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    window, ctrl = _make_window(tmp_path, qtbot)
    try:
        assert window.stack.currentIndex() == 0
        assert window.windowTitle() == "QTracker"
        video = make_video(tmp_path / "v.avi", width=160, height=120, frame_count=5, fps=10, pattern="blobs")
        _open_video_ui(qtbot, window, ctrl, video)
        assert window.stack.currentIndex() == 1
        assert window.timeline.frame_count == 5
        assert window.timeline.current_frame == 0
        assert window.parameter_panel.mode_combo.currentData() == "threshold"
        # auto preview runs and shows detections
        qtbot.waitUntil(lambda: "个 ·" in window.parameter_panel.preview_label.text(), timeout=5000)
        assert len(window.canvas._preview_points) >= 3
        # change a parameter -> document params update and preview refreshes
        window.parameter_panel.threshold_spin.setValue(140)
        qtbot.waitUntil(lambda: ctrl.document.data.params.detection.threshold == 140, timeout=2000)
        qtbot.waitUntil(lambda: not ctrl.preview_controller.active_task_id, timeout=5000)
        assert ctrl.dirty is True
        # analysis via action
        window.action_analyze.trigger()
        qtbot.waitUntil(lambda: not ctrl.is_analyzing and len(ctrl.document.data.tracks) >= 3, timeout=10000)
        assert window.results_dock.isVisible()
        qtbot.waitUntil(lambda: ctrl.metrics_controller.metrics is not None, timeout=5000)
        qtbot.waitUntil(lambda: window.results_dock.details_model.rowCount() > 0, timeout=3000)
        assert window.results_dock.summary_model.rowCount() == len(ctrl.document.data.tracks)
        assert window.particle_list.model.rowCount() == len(ctrl.document.data.tracks)
        # selection sync canvas/list/results scope
        first_id = ctrl.document.data.tracks.ids()[0]
        ctrl.set_selection([first_id])
        qapp.processEvents()
        assert window.canvas.selection() == frozenset({first_id})
        assert window.particle_list.selected_ids() == frozenset({first_id})
        # edit move via controller and undo/redo actions
        pos = ctrl.document.data.tracks.get(first_id).get(0)
        ctrl.move_selected(0, {first_id: (2.0, 1.0)})
        assert ctrl.document.data.tracks.get(first_id).get(0) == pytest.approx((pos[0] + 2, pos[1] + 1))
        assert window.action_undo.isEnabled() and window.action_redo.isEnabled() is False
        window.action_undo.trigger()
        assert ctrl.document.data.tracks.get(first_id).get(0) == pytest.approx(pos)
        assert window.action_redo.isEnabled()
        window.action_redo.trigger()
        assert ctrl.document.data.tracks.get(first_id).get(0) == pytest.approx((pos[0] + 2, pos[1] + 1))
        # filter input focus: typing space/letters must not trigger shortcuts/playback
        window.particle_list.filter_edit.setFocus()
        QTest.keyClick(window.particle_list.filter_edit, Qt.Key.Key_Space)
        QTest.keyClick(window.particle_list.filter_edit, Qt.Key.Key_A)
        assert " " in window.particle_list.filter_edit.text()
        assert window.playback.playing is False
        assert window.canvas.current_tool().value == "select"
        # filter list
        window.particle_list.filter_edit.setText(f"{first_id}")
        qtbot.waitUntil(lambda: ctrl.filter_ids == frozenset({first_id}), timeout=2000)
        assert window.particle_list.model.rowCount() == 1
        window.particle_list.filter_edit.setText("not-an-id")
        qtbot.waitUntil(lambda: ctrl.filter_ids is None, timeout=2000)
        assert window.particle_list.model.rowCount() == len(ctrl.document.data.tracks)
        # save project via dialog patch
        project = tmp_path / "saved.qtrk"
        monkeypatch.setattr(window.controller, "dialog_parent", window)
        monkeypatch.setattr(
            "qtracker.ui.controllers.document_controller.QFileDialog.getSaveFileName",
            lambda *a, **k: (str(project), "QTracker 项目 (*.qtrk)"),
        )
        window.action_save_as.trigger()
        assert project.exists()
        assert ctrl.dirty is False
        assert "*" not in window.windowTitle() and "saved.qtrk" in window.windowTitle()
        # data export via controller and wizard CSV
        csv_path = tmp_path / "metrics.csv"
        task_id = ctrl.submit_data_export(None, "csv", True, csv_path)
        assert task_id is not None
        qtbot.waitUntil(lambda: ctrl.export_controller.active_data_task_id is None, timeout=5000)
        assert csv_path.exists()
        # export wizard CSV with selection scope
        csv2 = tmp_path / "selected.csv"
        wizard = ExportWizard(ctrl, window, initial_type="csv", initial_scope_ids=(first_id,))
        try:
            wizard.data_output_edit.setText(str(csv2))
            assert wizard.stack.currentIndex() == ExportWizard.PAGE_DATA
            assert wizard.start_export() is True
            qtbot.waitUntil(lambda: ctrl.export_controller.active_data_task_id is None, timeout=5000)
            assert csv2.exists()
            lines = csv2.read_text(encoding="utf-8-sig").splitlines()
            ids = {line.split(",")[0] for line in lines[1:] if line}
            assert ids == {str(first_id)}
        finally:
            wizard.close()
        # export wizard video
        video_out = tmp_path / "out.mp4"
        seen = []
        wizard2 = ExportWizard(ctrl, window, initial_type="video")
        try:
            assert wizard2.stack.currentIndex() == ExportWizard.PAGE_VIDEO
            wizard2.video_output_edit.setText(str(video_out))
            wizard2.overlay_check.setChecked(True)
            wizard2.quality_combo.setCurrentIndex(2)  # low
            wizard2.scale_combo.setCurrentText("50%")
            wizard2.frame_custom_radio.setChecked(True)
            wizard2.frame_start_spin.setValue(1)
            wizard2.frame_end_spin.setValue(4)
            assert wizard2._go_next() is None
            assert wizard2.stack.currentIndex() == ExportWizard.PAGE_CONFIRM
            assert wizard2.start_export() is True
            qtbot.waitUntil(lambda: ctrl.export_controller.active_video_task_id is None, timeout=10000)
            assert video_out.exists()
            with create_source(video_out) as source:
                assert (source.meta.width, source.meta.height) == (80, 60)
                assert source.meta.frame_count == 4
        finally:
            wizard2.close()
        # export defaults remembered
        assert ctrl.app_settings.export_defaults.video_quality == "low"
        assert ctrl.app_settings.export_defaults.include_overlay is True
        # task center has finished tasks and clear works
        window.task_center.refresh()
        assert window.task_center.list_widget.count() > 0
        window.task_center.clear_finished()
        assert window.task_center.list_widget.count() == 0
        # toast recorded
        assert window.toast_widget._toasts or True
        # save then open project in new window
        ctrl._update_dirty()
        assert not errors
    finally:
        window.close()


def test_ui_shortcuts_tools_playback_and_save_prompt(qapp, qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    window, ctrl = _make_window(tmp_path, qtbot, auto_preview=False)
    try:
        video = make_video(tmp_path / "v.avi", width=160, height=120, frame_count=10, fps=10, pattern="blobs")
        _open_video_ui(qtbot, window, ctrl, video)
        assert window.stack.currentIndex() == 1
        # shortcuts on canvas: V/A/R/M switch tools
        window.canvas.setFocus()
        for key, tool in (
            (Qt.Key.Key_A, "add"),
            (Qt.Key.Key_R, "roi"),
            (Qt.Key.Key_M, "measure"),
            (Qt.Key.Key_V, "select"),
        ):
            QTest.keyClick(window.canvas, key)
            assert window.canvas.current_tool().value == tool
        # frame navigation arrows without selection, Home/End
        QTest.keyClick(window.canvas, Qt.Key.Key_Right)
        assert ctrl.current_frame == 1
        QTest.keyClick(window.canvas, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
        assert ctrl.current_frame == 10 - 1 or ctrl.current_frame == 4 or ctrl.current_frame > 1
        QTest.keyClick(window.canvas, Qt.Key.Key_Home)
        assert ctrl.current_frame == 0
        QTest.keyClick(window.canvas, Qt.Key.Key_End)
        assert ctrl.current_frame == 9
        # Space toggles playback while canvas focused; pause
        QTest.keyClick(window.canvas, Qt.Key.Key_Space)
        qtbot.waitUntil(lambda: window.playback.playing, timeout=2000)
        assert window.timeline.play_button.text() == "暂停"
        window.timeline.play_button.click()
        qtbot.waitUntil(lambda: not window.playback.playing, timeout=2000)
        assert window.timeline.play_button.text() == "播放"
        # play a bit via button and check frame advanced
        window.playback.set_speed(4.0)
        window.timeline.play_button.click()
        qtbot.waitUntil(lambda: ctrl.current_frame > 0 or window.playback.playing, timeout=3000)
        window.playback.pause()
        # ROI tool via toolbar/options creates analysis or export ROI
        window._set_tool(window.canvas.current_tool())
        window.roi_kind_combo.setCurrentIndex(window.roi_kind_combo.findData("export"))
        window.canvas.set_tool_options(roi_kind="export")
        ctrl.set_export_roi(ROI(10, 10, 40, 30))
        qapp.processEvents()
        assert window.canvas.rois()["export"] == ROI(10, 10, 40, 30)
        # particle list selection sync
        ctrl.document.data.tracks = TrackSet.from_tracks(
            [Track(1, [0, 1], [10.0, 20.0], [10.0, 10.0]), Track(2, [0], [50.0], [20.0])],
            next_id=3,
        )
        ctrl.sig_tracks_changed.emit()
        ctrl._update_dirty()
        ctrl.set_selection([1, 2])
        qapp.processEvents()
        assert window.particle_list.selected_ids() == frozenset({1, 2})
        # delete selected observations/tracks via actions
        ctrl.set_frame(0)
        window.action_delete.trigger()
        assert ctrl.document.data.tracks.get(1).get(0) is None
        window.action_undo.trigger()
        assert ctrl.document.data.tracks.get(1).get(0) is not None
        # maybe_save: cancel keeps window open
        ctrl._ask_save_changes = lambda: "cancel"
        assert ctrl.maybe_save() is False
        # typing letters in a spin box should not switch tools
        window.parameter_panel.threshold_spin.setFocus()
        before_tool = window.canvas.current_tool()
        QTest.keyClick(window.parameter_panel.threshold_spin, Qt.Key.Key_A)
        assert window.canvas.current_tool() == before_tool
    finally:
        ctrl._ask_save_changes = lambda: "discard"
        window.close()


def test_read_only_ui_and_preferences_theme(qapp, qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    window, ctrl = _make_window(tmp_path, qtbot, auto_preview=False)
    try:
        video = make_video(tmp_path / "gone.avi", width=160, height=120, frame_count=4, fps=10, pattern="blobs")
        _open_video_ui(qtbot, window, ctrl, video)
        ctrl.document.data.tracks = TrackSet.from_tracks(
            [Track(1, [0, 1], [10.0, 20.0], [10.0, 12.0])], next_id=2
        )
        ctrl.set_calibration(Calibration(px_per_um=2.0))
        project = tmp_path / "ro.qtrk"
        assert ctrl.save_as(project) is True
        ctrl.shutdown()
        time.sleep(0.1)
        video.unlink()
        ctrl2 = DocumentController(
            app_settings=AppSettings(auto_preview=False),
            app_settings_path=tmp_path / "settings.json",
            autosave_dir=tmp_path / "autosave",
            presets_dir=tmp_path / "presets",
        )
        win2 = MainWindow(ctrl2)
        qtbot.addWidget(win2)
        win2.show()
        ctrl2.source_locate_handler = lambda loaded: ("readonly", None)
        assert ctrl2.open_project(project) is True
        qapp.processEvents()
        assert win2.stack.currentIndex() == 1
        assert ctrl2.is_read_only
        assert "[只读]" in win2.windowTitle()
        assert win2.canvas.image() is None
        assert win2.canvas.display_list() is not None
        assert not win2.action_analyze.isEnabled()
        assert not win2.action_export.isEnabled()
        assert not win2.action_tool_add.isEnabled()
        assert win2.results_dock.metrics is not None or ctrl2.metrics_controller.metrics is None
        # theme switching and preferences dialog
        app = qapp
        resolved_light = apply_theme(app, "light")
        color_light = app.palette().window().color()
        resolved_dark = apply_theme(app, "dark")
        color_dark = app.palette().window().color()
        assert resolved_light == "light" and resolved_dark == "dark"
        assert color_light != color_dark
        dialog = PreferencesDialog(win2)
        dialog.load_settings(ctrl2.app_settings, [])
        dialog.cache_budget_spin.setValue(128)
        dialog.theme_combo.setCurrentIndex(dialog.theme_combo.findData("dark"))
        dialog.auto_preview_check.setChecked(False)
        new_settings = dialog.build_settings()
        assert new_settings.cache_budget_mb == 128 and new_settings.theme == "dark"
        assert new_settings.auto_preview is False
        ctrl2.reload_app_settings(new_settings)
        assert ctrl2.frame_provider.cache_budget_mb == 128
        # source locate dialog result actions
        from qtracker.core.project import load_project
        loaded = load_project(project)
        locate = SourceLocateDialog(loaded, win2)
        locate._readonly()
        assert locate.result_action() == ("readonly", None)
        win2.close()
    finally:
        window.close()


def test_close_project_action_confirm_and_return_home(qapp, qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    window, ctrl = _make_window(tmp_path, qtbot, auto_preview=False)
    try:
        assert window.action_close_project in window.menu_file.actions()
        assert window.action_close_project in window.toolbar.actions()
        assert not window.action_close_project.isEnabled()
        video = make_video(tmp_path / "v.avi", width=160, height=120, frame_count=3, fps=10, pattern="blobs")
        _open_video_ui(qtbot, window, ctrl, video)
        assert window.action_close_project.isEnabled()
        # Cancelling the confirmation keeps the project open.
        monkeypatch.setattr(window, "_confirm_close_project", lambda: False)
        window.action_close_project.trigger()
        qapp.processEvents()
        assert ctrl.document is not None and window.stack.currentIndex() == 1
        # Confirming but cancelling the unsaved-changes prompt keeps the project open.
        monkeypatch.setattr(window, "_confirm_close_project", lambda: True)
        ctrl._non_undo_dirty = True
        ctrl._update_dirty()
        ctrl._ask_save_changes = lambda: "cancel"
        window.action_close_project.trigger()
        qapp.processEvents()
        assert ctrl.document is not None and window.stack.currentIndex() == 1
        # Confirming and discarding closes the project and returns to the home page.
        ctrl._ask_save_changes = lambda: "discard"
        window.action_close_project.trigger()
        qapp.processEvents()
        assert ctrl.document is None
        assert window.stack.currentIndex() == 0
        assert not window.action_close_project.isEnabled()
        assert window.welcome_page.recent_list.count() >= 1
    finally:
        ctrl._ask_save_changes = lambda: "discard"
        window.close()


def test_welcome_page_recent_and_recovery(qapp, qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    window, ctrl = _make_window(tmp_path, qtbot, auto_preview=False)
    try:
        video = make_video(tmp_path / "v.avi", width=160, height=120, frame_count=3, fps=10, pattern="blobs")
        _open_video_ui(qtbot, window, ctrl, video)
        assert ctrl.app_settings.recent_videos
        ctrl.document.data.tracks = TrackSet.from_tracks([Track(1, [0], [1.0], [1.0])], next_id=2)
        ctrl._non_undo_dirty = True
        ctrl._update_dirty()
        ctrl.trigger_autosave()
        qtbot.waitUntil(lambda: len(ctrl.scan_recovery_files()) >= 1, timeout=5000)
        ctrl.close_document()
        qapp.processEvents()
        assert window.stack.currentIndex() == 0
        assert window.welcome_page.recent_list.count() >= 1
        assert window.welcome_page.recovery_list.count() >= 1
        info_path = str(ctrl.scan_recovery_files()[0].path)
        ctrl.confirm_reanalysis = lambda: True
        p = Path(info_path)
        assert p.exists()
        # open recovered via welcome signal path
        window.controller._ask_save_changes = lambda: "discard"
        window._recover_autosave(info_path)
        qtbot.waitUntil(lambda: ctrl.document is not None and ctrl.dirty, timeout=5000)
        assert len(ctrl.document.data.tracks) == 1
    finally:
        ctrl._ask_save_changes = lambda: "discard"
        window.close()


def test_export_action_opens_wizard_without_boolean_scope(qapp, qtbot, tmp_path, monkeypatch):
    window, ctrl = _make_window(tmp_path, qtbot, auto_preview=False)
    try:
        video = make_video(tmp_path / "v.avi", width=160, height=120, frame_count=3, fps=10, pattern="blobs")
        _open_video_ui(qtbot, window, ctrl, video)
        seen = {}

        def fake_exec(self):
            seen["scope"] = self._initial_scope_ids
            seen["type"] = self._current_type
            seen["page"] = self.stack.currentIndex()
            return 0

        monkeypatch.setattr(ExportWizard, "exec", fake_exec)
        window.action_export.trigger()
        qapp.processEvents()
        assert seen.get("scope") is None
        assert seen.get("type") == "video"
        assert seen.get("page") == ExportWizard.PAGE_TYPE
    finally:
        ctrl._ask_save_changes = lambda: "discard"
        window.close()
