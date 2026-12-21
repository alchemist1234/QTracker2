import threading
import time
from pathlib import Path

import pytest

from qtracker.core.models import Track, TrackSet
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
        and not window.scene.current_frame_item.pixmap().isNull()
        and window.frame_provider.index is not None
        and window.analysis_task_id is None
        and window.scene.data_helper.has_particles(),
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
        ids = window.scene.data_helper.get_all_particle_ids()
        assert ids and min(ids) >= 1
        assert window.scene.particle_items
        assert window.ui.sl_frame.maximum() == 5
        assert window.ui.sl_frame.value() == 1
        assert window.ui.t_act_analyze.isEnabled()
        assert window.ui.t_act_compute.isEnabled()
        assert window.ui.t_act_export.isEnabled()

        # Timeline slider mapping: UI value 3 -> core frame 2
        window.ui.sl_frame.setValue(3)
        qtbot.waitUntil(lambda: window.scene.current_frame_index == 2, timeout=1000)
        qtbot.waitUntil(lambda: window.scene.displayed_frame_index == 2, timeout=5000)
        assert window.scene.current_frame_index == 2

        data_helper = window.scene.data_helper
        adapter = data_helper.particle_positions
        first_id = ids[0]
        before_pos = adapter.get_frame_particles(0)[first_id]
        data_helper.move_particles_by(0, [first_id], (1.5, -0.5))
        after_pos = adapter.get_frame_particles(0)[first_id]
        assert after_pos == pytest.approx((before_pos[0] + 1.5, before_pos[1] - 0.5))

        # Add and delete a manual particle
        data_helper.add_particle(0, 999, (20.0, 20.0))
        assert 999 in adapter.get_frame_particles(0)
        assert data_helper.max_particle_id() >= 999
        data_helper.remove_particles(0, [999])
        assert 999 not in adapter.get_frame_particles(0)

        # Merge two particles (ensure there are at least two)
        id_list = data_helper.get_all_particle_ids()
        if len(id_list) < 2:
            data_helper.add_particle(0, 770, (40.0, 40.0))
            id_list = data_helper.get_all_particle_ids()
        merge_ids = id_list[:2]
        data_helper.combine_particles(set(merge_ids))
        merged_ids = data_helper.get_all_particle_ids()
        assert min(merge_ids) in merged_ids
        assert len(merged_ids) == len(id_list) - 1
        for tid in merged_ids:
            assert adapter.get_frame_particles(0) is not None

        # Display toggles and particle filter
        window.scene.set_particle_visible(False)
        assert all(not item.particle.isVisible() for item in window.scene.particle_items)
        window.scene.set_particle_visible(True)
        assert all(item.particle.isVisible() for item in window.scene.particle_items)
        window.scene.set_filter("1")
        assert window.scene.particle_items
        assert all(item.index == 1 for item in window.scene.particle_items)
        window.scene.set_filter("")

        # Calculation + result dialog display
        window.analyze_result()
        assert data_helper.analyze_result
        result_ids = sorted(data_helper.analyze_result.keys())
        assert result_ids == merged_ids
        window.result_dialog.show()
        qtbot.waitUntil(lambda: window.result_dialog.ui.cb_particle.count() == len(result_ids), timeout=2000)
        window.result_dialog.change_result(0)
        model = window.result_dialog.ui.tv_data.model()
        assert model is not None and model.rowCount() > 0
        # Compare a cell with core adapter rows
        first_particle = int(window.result_dialog.ui.cb_particle.itemText(0))
        assert model.rowCount() == len(data_helper.analyze_result[first_particle])
        window.result_dialog.hide()

        # CSV export via ResultDialog (BOM + content)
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


def test_legacy_export_video(qapp, qtbot, tmp_path, monkeypatch):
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
            and not window.scene.current_frame_item.pixmap().isNull()
            and window.analysis_task_id is None,
            timeout=10000,
        )
        output = tmp_path / "out.avi"
        monkeypatch.setattr(
            main_module.QFileDialog, "getSaveFileName", lambda *a, **k: (str(output), "")
        )
        window.export_video()
        assert output.exists()
        assert not errors
        if window.waiting_dialog is not None:
            window.waiting_dialog.close()
        with create_source(output) as source:
            assert source.meta.width == 96 and source.meta.height == 72
            assert source.meta.frame_count == 4
            frames = list(source.frames())
        assert [f.index for f in frames] == [0, 1, 2, 3]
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
        # fast source returns recognizable tracks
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
        # Clicking analyze while running asks to cancel; confirm() returns True
        window.analyze_triggered(str(slow_video))
        qtbot.waitUntil(
            lambda: window.analysis_task_id is None
            and window.task_manager.get(old_task_id).state.value == "cancelled",
            timeout=3000,
        )
        assert not window.scene.data_helper.has_particles()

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
            and window.scene.data_helper.has_particles(),
            timeout=5000,
        )
        # Old task cancelled; new result belongs to the new source only
        first_snapshot = window.task_manager.get(first_task)
        assert first_snapshot.state.value in ("cancelled", "failed")
        assert window.scene.data_helper.get_all_particle_ids() == [1, 2]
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
        # Simulate document/source epoch change while task is in flight (token invalidation)
        window.analysis_token += 1
        gate.set()
        qtbot.waitUntil(lambda: window.analysis_task_id is None, timeout=3000)
        # Late result must be discarded because token no longer matches
        assert not window.scene.data_helper.has_particles()
    finally:
        gate.set()
        window.close()
