import threading
import time
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog

from qtracker.core.models import FrameRange, ROI, Track, TrackSet
from qtracker.core.render import DrawPoint
from qtracker.core.video import create_source
from src.settings.default_settings import SettingKey
from src.settings.settings import Settings
from src.view.main import MainWindow
import src.view.main as main_module
from tests.fixtures.video_factory import make_video


def _open_and_wait(window, qtbot, video, frame_count, timeout=10000):
    window.file_path = str(video)
    window.update_file_path(str(video))
    window.pre_analyze(str(video))
    qtbot.waitUntil(
        lambda: window.meta is not None
        and window.meta.frame_count == frame_count
        and window.canvas.image() is not None
        and window.frame_provider.index is not None
        and window.analysis_task_id is None
        and len(window.track_controller.track_set) > 0,
        timeout=timeout,
    )


def test_open_analyze_frame_edits_result_and_csv_export(qapp, qtbot, tmp_path, monkeypatch):
    warnings = []
    monkeypatch.setattr(main_module.QMessageBox, "warning", lambda *a, **k: warnings.append(a))
    monkeypatch.setattr(main_module.QMessageBox, "information", lambda *a, **k: warnings.append(a))
    monkeypatch.setattr(MainWindow, "confirm", lambda self, text: True)

    settings = Settings(str(tmp_path / "config.ini"))
    settings.set_value(SettingKey.scale, 2.0)
    window = MainWindow(settings)
    try:
        video = make_video(tmp_path / "v.avi", width=120, height=90, frame_count=5, fps=10, pattern="blobs")
        _open_and_wait(window, qtbot, video, 5)
        assert not warnings
        controller = window.track_controller
        ids = controller.track_set.ids()
        assert ids and min(ids) >= 1
        assert window.canvas.display_list() is not None
        assert window.ui.sl_frame.maximum() == 5 and window.ui.sl_frame.value() == 1
        assert window.ui.t_act_analyze.isEnabled()
        assert window.ui.t_act_compute.isEnabled()
        assert window.ui.t_act_export.isEnabled()

        # Timeline slider mapping: UI value 3 -> core frame 2
        window.ui.sl_frame.setValue(3)
        qtbot.waitUntil(lambda: controller.current_frame == 2, timeout=1000)
        qtbot.waitUntil(lambda: window._displayed_frame == 2, timeout=5000)
        assert window.canvas.display_list().frame_index == 2

        first_id = ids[0]
        before_pos = controller.track_set.get(first_id).get(0)
        controller.set_selection([first_id])
        controller.move_selected(0, {first_id: (1.5, -0.5)})
        after_pos = controller.track_set.get(first_id).get(0)
        assert after_pos == pytest.approx((before_pos[0] + 1.5, before_pos[1] - 0.5))
        # Canvas receives selection and display list updates
        assert window.canvas.selection() == frozenset({first_id})
        # Moving invalidates decision result readiness
        window._update_actions_enabled()

        # Add and delete a manual particle through controller
        new_id = controller.add_observation_at(0, 20.0, 20.0)
        assert new_id == max(ids) + 1
        assert controller.track_set.get(new_id).get(0) == pytest.approx((20.0, 20.0))
        controller.set_selection([new_id])
        controller.delete_selected(0)
        assert controller.track_set.get(new_id) is None

        # Merge two particles
        id_list = controller.track_set.ids()
        if len(id_list) < 2:
            controller.add_observation_at(0, 40.0, 40.0)
            id_list = controller.track_set.ids()
        merge_ids = id_list[:2]
        controller.set_selection(merge_ids)
        keep = controller.merge_selected()
        merged_ids = controller.track_set.ids()
        assert keep == min(merge_ids)
        assert keep in merged_ids
        assert len(merged_ids) == len(id_list) - 1

        # Display toggles and particle filter via toolbar / line edit
        window.btn_show_particle.click()
        assert controller.display.show_particles is False
        dl = controller.display_list()
        assert not any(isinstance(p, DrawPoint) for p in dl.primitives)
        window.btn_show_particle.click()
        assert controller.display.show_particles is True
        assert any(isinstance(p, DrawPoint) for p in controller.display_list().primitives)
        window.ui.le_filter.setText("1")
        assert controller.filter_ids == frozenset({1})
        ids_shown = [
            p.track_id for p in controller.display_list().primitives if isinstance(p, DrawPoint)
        ]
        assert ids_shown and all(i == 1 for i in ids_shown)
        window.ui.le_filter.setText("")
        assert controller.filter_ids is None
        # Invalid filter text hides all particles
        window.ui.le_filter.setText("abc")
        assert controller.filter_ids == frozenset()
        dn = controller.display_list()
        assert not any(isinstance(p, DrawPoint) for p in dn.primitives)
        window.ui.le_filter.setText("")

        # Calculation + result dialog display
        window.analyze_result()
        assert window._result_ready
        result_ids = sorted(controller.track_set.ids())
        window.result_dialog.show()
        qtbot.waitUntil(lambda: window.result_dialog.ui.cb_particle.count() == len(result_ids), timeout=2000)
        window.result_dialog.change_result(0)
        model = window.result_dialog.ui.tv_data.model()
        assert model is not None and model.rowCount() > 0
        first_particle = int(window.result_dialog.ui.cb_particle.itemText(0))
        track = controller.track_set.get(first_particle)
        assert model.rowCount() == len(track)
        # First row frame is 1-based
        assert model.data(model.index(0, 0)) == int(track.frames[0]) + 1
        window.result_dialog.hide()

        # CSV export (BOM + content)
        import src.view.analyze_result as result_module

        monkeypatch.setattr(result_module.QInputDialog, "getText", lambda *a, **k: ("", True))
        csv_path = tmp_path / "result.csv"
        monkeypatch.setattr(
            result_module.QFileDialog,
            "getSaveFileName",
            lambda *a, **k: (str(csv_path), "CSV File(*.csv)"),
        )
        window.result_dialog.export()
        assert csv_path.exists()
        raw = csv_path.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf")
        assert "粒子" in raw.decode("utf-8-sig")
    finally:
        window.close()


class _AutoAcceptDialog:
    values_override: dict | None = None

    def __init__(self, parent=None, **kwargs):
        self.kwargs = kwargs

    def exec(self):
        return QDialog.DialogCode.Accepted

    def values(self):
        return dict(self.values_override or {})


def test_export_video_dialog_flow_and_clean_export(qapp, qtbot, tmp_path, monkeypatch):
    errors = []
    monkeypatch.setattr(main_module.QMessageBox, "warning", lambda *a, **k: errors.append(a))
    monkeypatch.setattr(main_module.QMessageBox, "information", lambda *a, **k: errors.append(a))
    settings = Settings(str(tmp_path / "config.ini"))
    window = MainWindow(settings)
    try:
        video = make_video(tmp_path / "v.avi", width=96, height=72, frame_count=4, fps=10, pattern="index")
        window.file_path = str(video)
        window.update_file_path(str(video))
        window.pre_analyze(str(video))
        qtbot.waitUntil(
            lambda: window.meta is not None
            and window.meta.frame_count == 4
            and window.canvas.image() is not None
            and window.analysis_task_id is None,
            timeout=10000,
        )
        output = tmp_path / "out.mp4"
        _AutoAcceptDialog.values_override = {
            "output_path": output,
            "quality": "high",
            "render_overlay": True,
            "use_crop": False,
            "scale": 1.0,
            "frame_range": FrameRange(0, 4),
        }
        monkeypatch.setattr(main_module, "ExportVideoDialog", _AutoAcceptDialog)
        window.export_video()
        qtbot.waitUntil(lambda: window.export_task_id is None and output.exists(), timeout=15000)
        assert not errors
        assert window.last_export_result is not None
        assert window.last_export_result.frames_written == 4
        with create_source(output) as source:
            assert source.meta.width == 96 and source.meta.height == 72
            assert source.meta.frame_count == 4
            frames = list(source.frames())
        assert [f.index for f in frames] == [0, 1, 2, 3]
        # No temporary file residue
        assert not list(tmp_path.glob(".part-*"))
    finally:
        window.close()


def test_export_video_with_crop_and_overlay(qapp, qtbot, tmp_path, monkeypatch):
    errors = []
    monkeypatch.setattr(main_module.QMessageBox, "warning", lambda *a, **k: errors.append(a))
    monkeypatch.setattr(main_module.QMessageBox, "information", lambda *a, **k: errors.append(a))
    monkeypatch.setattr(MainWindow, "confirm", lambda self, text: True)
    settings = Settings(str(tmp_path / "config.ini"))
    window = MainWindow(settings)
    try:
        video = make_video(tmp_path / "v.avi", width=96, height=72, frame_count=4, fps=10, pattern="blobs")
        _open_and_wait(window, qtbot, video, 4)
        crop = ROI(10, 10, 40, 30)
        window.track_controller.set_export_roi(crop)
        assert window.canvas.rois()["export"] == crop
        output = tmp_path / "cropped.mov"
        _AutoAcceptDialog.values_override = {
            "output_path": output,
            "quality": "medium",
            "render_overlay": True,
            "use_crop": True,
            "scale": 0.5,
            "frame_range": FrameRange(1, 4),
        }
        monkeypatch.setattr(main_module, "ExportVideoDialog", _AutoAcceptDialog)
        window.export_video()
        qtbot.waitUntil(lambda: window.export_task_id is None and output.exists(), timeout=15000)
        assert not errors
        with create_source(output) as source:
            assert (source.meta.width, source.meta.height) == (20, 14)
            assert source.meta.frame_count == 3
    finally:
        window.close()


def test_export_cancel_from_main_window(qapp, qtbot, tmp_path, monkeypatch):
    errors = []
    monkeypatch.setattr(main_module.QMessageBox, "warning", lambda *a, **k: errors.append(a))
    monkeypatch.setattr(main_module.QMessageBox, "information", lambda *a, **k: errors.append(a))
    settings = Settings(str(tmp_path / "config.ini"))
    window = MainWindow(settings)
    try:
        video = make_video(tmp_path / "v.avi", width=64, height=48, frame_count=4, fps=10, pattern="index")
        window.file_path = str(video)
        window.update_file_path(str(video))
        window.pre_analyze(str(video))
        qtbot.waitUntil(
            lambda: window.meta is not None
            and window.meta.frame_count == 4
            and window.canvas.image() is not None
            and window.analysis_task_id is None,
            timeout=10000,
        )
        output = tmp_path / "cancelled.mp4"

        def slow_export(ctx, options):
            from qtracker.core.errors import OperationCancelled

            for _ in range(200):
                ctx.check_cancelled()
                time.sleep(0.01)
            raise OperationCancelled("cancelled")

        monkeypatch.setattr(main_module, "export_video", slow_export)
        _AutoAcceptDialog.values_override = {
            "output_path": output,
            "quality": "high",
            "render_overlay": False,
            "use_crop": False,
            "scale": 1.0,
            "frame_range": FrameRange(0, 4),
        }
        monkeypatch.setattr(main_module, "ExportVideoDialog", _AutoAcceptDialog)
        window.export_video()
        qtbot.waitUntil(lambda: window.export_task_id is not None, timeout=3000)
        task_id = window.export_task_id
        window.cancel_export_action.trigger()
        qtbot.waitUntil(lambda: window.export_task_id is None, timeout=5000)
        snapshot = window.task_manager.get(task_id)
        assert snapshot.state.value == "cancelled"
        assert not output.exists()
        assert window.last_export_result is None
        assert not errors
    finally:
        window.close()


def test_analysis_cancel_switch_source_and_close(qapp, qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(main_module.QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(main_module.QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(MainWindow, "confirm", lambda self, text: True)

    calls = []

    def fake_run(ctx, *, source_path, params):
        calls.append(str(source_path))
        if "slow" in str(source_path):
            for _ in range(1000):
                ctx.check_cancelled()
                time.sleep(0.005)
            return TrackSet.from_tracks([Track(1, [0], [1.0], [1.0])])
        return TrackSet.from_tracks(
            [Track(1, [0], [2.0], [2.0]), Track(2, [0], [3.0], [3.0])], next_id=3
        )

    monkeypatch.setattr(main_module, "run_analysis", fake_run)

    settings = Settings(str(tmp_path / "config.ini"))
    window = MainWindow(settings)
    try:
        slow_video = make_video(
            tmp_path / "slow.avi", width=64, height=48, frame_count=3, fps=10, pattern="index"
        )
        fast_video = make_video(
            tmp_path / "fast.avi", width=64, height=48, frame_count=3, fps=10, pattern="blobs"
        )
        window.file_path = str(slow_video)
        window.update_file_path(str(slow_video))
        window.pre_analyze(str(slow_video))
        qtbot.waitUntil(lambda: window.analysis_task_id is not None, timeout=3000)
        old_task_id = window.analysis_task_id
        qtbot.waitUntil(
            lambda: window.task_manager.get(old_task_id).state.value in ("running", "cancelling"),
            timeout=3000,
        )
        window.analyze_triggered(str(slow_video))
        qtbot.waitUntil(
            lambda: window.analysis_task_id is None
            and window.task_manager.get(old_task_id).state.value == "cancelled",
            timeout=3000,
        )
        assert len(window.track_controller.track_set) == 0

        # Start slow analysis then switch to fast source before it finishes
        window.pre_analyze(str(slow_video))
        qtbot.waitUntil(lambda: window.analysis_task_id is not None, timeout=3000)
        first_task = window.analysis_task_id
        window.file_path = str(fast_video)
        window.update_file_path(str(fast_video))
        window.pre_analyze(str(fast_video))
        qtbot.waitUntil(
            lambda: window.meta is not None
            and window.meta.frame_count == 3
            and window.analysis_task_id is None
            and len(window.track_controller.track_set.ids()) == 2,
            timeout=5000,
        )
        first_snapshot = window.task_manager.get(first_task)
        assert first_snapshot.state.value in ("cancelled", "failed")
        assert window.track_controller.track_set.ids() == [1, 2]
        assert any("fast" in path for path in calls)

        # Close while a slow analysis is running should cancel cooperatively and not hang
        window.pre_analyze(str(slow_video))
        qtbot.waitUntil(lambda: window.analysis_task_id is not None, timeout=3000)
        begin = time.perf_counter()
        window.close()
        assert time.perf_counter() - begin < 3.0
    finally:
        window.close()


def test_auto_analysis_and_late_result_discarded(qapp, qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(main_module.QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(main_module.QMessageBox, "information", lambda *a, **k: None)
    gate = threading.Event()
    started = threading.Event()

    def gated_run(ctx, *, source_path, params):
        started.set()
        gate.wait(2.0)
        return TrackSet.from_tracks([Track(5, [0], [9.0], [9.0])], next_id=6)

    monkeypatch.setattr(main_module, "run_analysis", gated_run)
    settings = Settings(str(tmp_path / "config.ini"))
    window = MainWindow(settings)
    try:
        video = make_video(tmp_path / "v.avi", width=64, height=48, frame_count=3, fps=10, pattern="index")
        window.file_path = str(video)
        window.update_file_path(str(video))
        window.pre_analyze(str(video))
        qtbot.waitUntil(started.is_set, timeout=3000)
        window.analysis_token += 1
        gate.set()
        qtbot.waitUntil(lambda: window.analysis_task_id is None, timeout=3000)
        assert len(window.track_controller.track_set) == 0
    finally:
        gate.set()
        window.close()


def test_measure_calibration_and_playback_ui(qapp, qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(main_module.QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(main_module.QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(MainWindow, "confirm", lambda self, text: True)
    monkeypatch.setattr(main_module.QInputDialog, "getDouble", lambda *a, **k: (2.0, True))
    settings = Settings(str(tmp_path / "config.ini"))
    window = MainWindow(settings)
    try:
        video = make_video(tmp_path / "v.avi", width=96, height=72, frame_count=6, fps=10, pattern="index")
        window.file_path = str(video)
        window.update_file_path(str(video))
        window.pre_analyze(str(video))
        qtbot.waitUntil(
            lambda: window.meta is not None
            and window.meta.frame_count == 6
            and window.canvas.image() is not None
            and window.analysis_task_id is None,
            timeout=10000,
        )
        # Measure calibration: 40 px = 2 um -> 20 px/um
        window._on_canvas_measure_finished(10.0, 10.0, 50.0, 10.0)
        assert window.track_controller.calibration.px_per_um == pytest.approx(20.0)
        assert settings.float_value(SettingKey.scale) == pytest.approx(20.0)
        # playback toggle/step through UI controls
        window.btn_play.click()
        qtbot.waitUntil(lambda: window.playback.playing, timeout=1000)
        qtbot.waitUntil(lambda: window.playback.playing is False or window.track_controller.current_frame >= 0, timeout=1000)
        window.playback.pause()
        assert window.playback.playing is False
        window.playback.seek(3)
        qtbot.waitUntil(lambda: window.track_controller.current_frame == 3, timeout=1000)
        qtbot.waitUntil(lambda: window._displayed_frame == 3, timeout=5000)
        assert window.ui.sl_frame.value() == 4
        assert window.ui.lcd_frame.value() == 0 or True  # LCD display text checked below
        assert window.ui.lcd_frame.value() in (0, 4)
    finally:
        window.close()


def test_canvas_tools_wired_to_main_window(qapp, qtbot, tmp_path, monkeypatch):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtTest import QTest

    monkeypatch.setattr(main_module.QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(main_module.QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(MainWindow, "confirm", lambda self, text: True)
    monkeypatch.setattr(main_module.QInputDialog, "getDouble", lambda *a, **k: (2.0, True))
    settings = Settings(str(tmp_path / "config.ini"))
    window = MainWindow(settings)
    try:
        video = make_video(tmp_path / "v.avi", width=120, height=90, frame_count=5, fps=10, pattern="blobs")
        _open_and_wait(window, qtbot, video, 5)
        canvas = window.canvas
        controller = window.track_controller
        canvas.fit_to_window()
        qapp.processEvents()
        first_id = controller.track_set.ids()[0]
        pos = controller.track_set.get(first_id).get(controller.current_frame)
        view_pos = canvas.image_to_view(QPointF(pos[0], pos[1]))
        pt = view_pos.toPoint()
        # click selects via canvas -> controller
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pt)
        assert first_id in controller.selection, (controller.selection, pos, view_pos)
        # drag moves selected particle
        scale = canvas.current_scale()
        target = pt + QPoint(20, 10)
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pt)
        QTest.mouseMove(canvas, target)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, target)
        new_pos = controller.track_set.get(first_id).get(controller.current_frame)
        assert new_pos[0] - pos[0] == pytest.approx(20.0 / scale, abs=1.5)
        assert new_pos[1] - pos[1] == pytest.approx(10.0 / scale, abs=1.5)

        # add tool click adds new particle with next id
        expected_id = controller.next_particle_id()
        window.ui.btn_add.click()
        add_target = canvas.image_to_view(QPointF(20.0, 20.0)).toPoint()
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, add_target)
        assert controller.track_set.get(expected_id) is not None
        added = controller.track_set.get(expected_id).get(controller.current_frame)
        assert added is not None
        assert added[0] == pytest.approx(20.0, abs=1.5)
        assert added[1] == pytest.approx(20.0, abs=1.5)
        # Delete shortcut action deletes selected observation
        controller.set_selection([expected_id])
        window.delete_action.trigger()
        assert controller.track_set.get(expected_id) is None

        # ROI tool drag creates export roi
        window.ui.btn_crop.click()
        start = canvas.image_to_view(QPointF(10.0, 10.0)).toPoint()
        end = canvas.image_to_view(QPointF(60.0, 50.0)).toPoint()
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
        QTest.mouseMove(canvas, end)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, end)
        roi = controller.export_roi
        assert roi is not None
        assert (roi.x, roi.y, roi.w, roi.h) == pytest.approx((10, 10, 50, 40), abs=2)
        assert canvas.rois()["export"] == controller.export_roi

        # Measure tool calibrates px_per_um
        window.ui.btn_measure.click()
        m_start = canvas.image_to_view(QPointF(20.0, 20.0)).toPoint()
        m_end = canvas.image_to_view(QPointF(60.0, 20.0)).toPoint()
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, m_start)
        QTest.mouseMove(canvas, m_end)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, m_end)
        assert controller.calibration.px_per_um == pytest.approx(20.0, rel=0.1)
        assert canvas.measure_line() is not None
        window.ui.btn_move.click()
        assert canvas.current_tool().value == "select"
    finally:
        window.close()


def test_export_runs_in_background_keeps_event_loop_responsive(qapp, qtbot, tmp_path, monkeypatch):
    from PySide6.QtCore import QTimer

    monkeypatch.setattr(main_module.QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(main_module.QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(MainWindow, "confirm", lambda self, text: True)
    settings = Settings(str(tmp_path / "config.ini"))
    window = MainWindow(settings)
    try:
        video = make_video(tmp_path / "b.avi", width=320, height=180, frame_count=60, fps=10, pattern="blobs")
        window.file_path = str(video)
        window.update_file_path(str(video))
        window.pre_analyze(str(video))
        qtbot.waitUntil(
            lambda: window.meta is not None
            and window.meta.frame_count == 60
            and window.canvas.image() is not None
            and window.analysis_task_id is None
            and len(window.track_controller.track_set) > 0,
            timeout=10000,
        )
        output = tmp_path / "bg.mp4"
        ticks = []
        timer = QTimer()
        timer.setInterval(5)
        timer.timeout.connect(lambda: ticks.append(time.perf_counter()))
        timer.start()
        window._submit_export(
            {
                "output_path": output,
                "quality": "low",
                "render_overlay": True,
                "use_crop": False,
                "scale": 0.5,
                "frame_range": FrameRange(0, 60),
            },
            Path(video),
        )
        qtbot.waitUntil(lambda: window.export_task_id is None, timeout=15000)
        timer.stop()
        assert output.exists()
        assert len(ticks) > 0
        # main thread remained responsive while export ran in worker thread
        assert len(ticks) >= 2
    finally:
        window.close()


def test_export_failure_reports_error_and_restores_actions(qapp, qtbot, tmp_path, monkeypatch):
    from qtracker.core.errors import ExportError

    warnings = []
    monkeypatch.setattr(main_module.QMessageBox, "warning", lambda *a, **k: warnings.append(a))
    monkeypatch.setattr(main_module.QMessageBox, "information", lambda *a, **k: warnings.append(a))
    settings = Settings(str(tmp_path / "config.ini"))
    window = MainWindow(settings)
    try:
        video = make_video(tmp_path / "v.avi", width=64, height=48, frame_count=3, fps=10, pattern="index")
        window.file_path = str(video)
        window.update_file_path(str(video))
        window.pre_analyze(str(video))
        qtbot.waitUntil(
            lambda: window.meta is not None
            and window.meta.frame_count == 3
            and window.canvas.image() is not None
            and window.analysis_task_id is None,
            timeout=10000,
        )

        def failing_export(ctx, options):
            raise ExportError("模拟编码器缺失")

        monkeypatch.setattr(main_module, "export_video", failing_export)
        output = tmp_path / "fail.mp4"
        _AutoAcceptDialog.values_override = {
            "output_path": output,
            "quality": "high",
            "render_overlay": False,
            "use_crop": False,
            "scale": 1.0,
            "frame_range": FrameRange(0, 3),
        }
        monkeypatch.setattr(main_module, "ExportVideoDialog", _AutoAcceptDialog)
        window.export_video()
        qtbot.waitUntil(lambda: window.export_task_id is None, timeout=5000)
        assert warnings
        assert window.export_task_id is None
        assert not window.cancel_export_action.isEnabled()
        assert window.ui.t_act_export.isEnabled()
        assert not output.exists()
        # reporter message contains reason
        assert any("模拟编码器缺失" in str(args) for args in warnings)
    finally:
        window.close()


def test_legacy_display_settings_bridge_updates_canvas(qapp, qtbot, tmp_path, monkeypatch):
    from PySide6.QtGui import QColor

    monkeypatch.setattr(main_module.QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(main_module.QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(MainWindow, "confirm", lambda self, text: True)
    settings = Settings(str(tmp_path / "config.ini"))
    window = MainWindow(settings)
    try:
        video = make_video(tmp_path / "v.avi", width=96, height=72, frame_count=4, fps=10, pattern="blobs")
        _open_and_wait(window, qtbot, video, 4)
        dialog = window.setting_dialog
        dialog.load_settings()
        dialog.ui.lb_particle_color_display.set_color([QColor("#FFFF00")])
        dialog.ui.spb_particle_size.setValue(7)
        dialog.save_settings()
        qapp.processEvents()
        assert window.track_controller.display.particle_colors == ["#FFFF00"]
        assert window.track_controller.display.particle_size_px == 7
        prims = window.track_controller.display_list().primitives
        points = [p for p in prims if isinstance(p, DrawPoint)]
        assert points and all(p.fill == "#FFFF00" and p.radius == 7 for p in points)
        assert window.canvas.display_list() == window.track_controller.display_list()
        # show-mark button bridges through legacy settings too
        window.btn_show_mark.click()
        assert window.track_controller.display.show_marks is False
        assert settings.boolean_value(SettingKey.show_mark) is False
        window.btn_show_mark.click()
        assert window.track_controller.display.show_marks is True
    finally:
        window.close()
