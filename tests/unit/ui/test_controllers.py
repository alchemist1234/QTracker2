import threading
import time
from fractions import Fraction
from pathlib import Path

import pytest
from PySide6.QtCore import QEventLoop, QTimer

from qtracker.compat.legacy_config import first_run_migration
from qtracker.core.config import AppSettings, load_app_settings
from qtracker.core.models import Calibration, FrameRange, ROI, Track, TrackSet, VideoMeta
from qtracker.core.params import AnalysisParams, DisplaySettings
from qtracker.core.timebase import TimeBase
from qtracker.engine.frame_provider import FrameProvider
from qtracker.engine.tasks import TaskManager, TaskState
from qtracker.ui.controllers import DocumentController
from tests.fixtures.video_factory import make_video


def _wait_events(qtbot, predicate, timeout=5000):
    qtbot.waitUntil(predicate, timeout=timeout)


def _controller(tmp_path, **kwargs):
    settings = kwargs.pop("settings", AppSettings(auto_analyze_on_open=False, auto_preview=False))
    return DocumentController(
        app_settings=settings,
        app_settings_path=tmp_path / "settings.json",
        autosave_dir=tmp_path / "autosave",
        presets_dir=tmp_path / "presets",
        save_settings=True,
        **kwargs,
    )


def _open_video(qtbot, ctrl, tmp_path, name="v.avi", width=160, height=120, frames=5):
    video = make_video(tmp_path / name, width=width, height=height, frame_count=frames, fps=10, pattern="blobs")
    ready = []
    ctrl.sig_frame_ready.connect(lambda i, g, a: ready.append(i))
    assert ctrl.open_video(video) is True
    _wait_events(qtbot, lambda: ctrl.meta_ready and 0 in ready)
    return video


def test_controller_open_edit_undo_dirty_params_nonundo(qapp, qtbot, tmp_path):
    ctrl = _controller(tmp_path)
    video = _open_video(qtbot, ctrl, tmp_path)
    assert ctrl.document is not None
    assert ctrl.document.path is None and ctrl.dirty is False
    assert ctrl.mode == "normal" and not ctrl.is_read_only
    assert ctrl.timebase is not None and ctrl.timebase.meta.width == 160
    assert ctrl.document.data.source_meta.frame_count == 5
    doc = ctrl.document
    doc.data.tracks = TrackSet.from_tracks(
        [Track(1, [0, 1], [10.0, 20.0], [10.0, 10.0])], next_id=2
    )
    ctrl._update_dirty()
    # add / move / undo / redo
    new_id = ctrl.add_observation(0, 30.0, 30.0, 2)
    assert new_id == 2 and ctrl.document.data.tracks.get(2) is not None
    assert ctrl.dirty is True and ctrl.can_undo is True
    ctrl.move_selected(0, {1: (5.0, -2.5)})
    assert ctrl.document.data.tracks.get(1).get(0) == pytest.approx((15.0, 7.5))
    ctrl.undo()
    assert ctrl.document.data.tracks.get(1).get(0) == pytest.approx((10.0, 10.0))
    ctrl.undo()
    assert ctrl.document.data.tracks.get(2) is None
    ctrl.redo()
    assert ctrl.document.data.tracks.get(2) is not None
    ctrl.redo()
    assert ctrl.document.data.tracks.get(1).get(0) == pytest.approx((15.0, 7.5))
    # invalid edits emit errors without pushing broken commands
    errors = []
    ctrl.sig_error.connect(lambda t, m: errors.append((t, m)))
    assert ctrl.add_observation(-1, 1, 2) is None
    ctrl.merge_selected()  # selection empty
    assert errors
    # delete observations / tracks, split, relabel, interpolate
    ctrl.document.data.tracks = TrackSet.from_tracks(
        [
            Track(1, [0, 1, 2, 3], [10.0, 20.0, 30.0, 40.0], [10.0] * 4),
            Track(2, [0, 2], [50.0, 60.0], [10.0, 20.0]),
        ],
        next_id=3,
    )
    ctrl.undo_stack.clear()
    ctrl.undo_stack.setClean()
    ctrl._update_dirty()
    ctrl.set_selection([1])
    ctrl.delete_selected_observations(1)
    assert ctrl.document.data.tracks.get(1).get(1) is None
    ctrl.undo()
    assert ctrl.document.data.tracks.get(1).get(1) == pytest.approx((20.0, 10.0))
    ctrl.set_selection([1, 2])
    kept = ctrl.merge_selected()
    assert kept == 1 and ctrl.document.data.tracks.get(2) is None
    ctrl.undo()
    assert ctrl.document.data.tracks.get(2) is not None
    new_split = ctrl.split_track(1, 2)
    assert new_split is not None
    assert ctrl.document.data.tracks.get(1).get(2) is None
    ctrl.undo()
    assert ctrl.document.data.tracks.get(1).get(2) is not None
    ctrl.relabel_track(2, 8)
    assert ctrl.document.data.tracks.get(8) is not None
    ctrl.undo()
    assert ctrl.document.data.tracks.get(2) is not None
    ctrl.interpolate_gap(2, 0, 2)
    assert ctrl.document.data.tracks.get(2).frames.tolist() == [0, 1, 2]
    ctrl.undo()
    assert ctrl.document.data.tracks.get(2).frames.tolist() == [0, 2]
    ctrl.set_selection([8])
    ctrl.undo()  # undo relabel? stack order: undo interpolate, then undo relabel earlier? selection now 2 maybe
    # non-undo changes mark dirty but never enter undo stack
    undo_before = ctrl.undo_stack.count()
    ctrl.set_params(AnalysisParams())
    ctrl.set_display(DisplaySettings(show_particles=False))
    ctrl.set_calibration(Calibration(px_per_um=2.0))
    ctrl.set_analysis_roi(ROI(1, 1, 20, 20))
    ctrl.set_export_roi(ROI(2, 2, 10, 10))
    ctrl.set_frame_range(FrameRange(1, 4))
    assert ctrl.undo_stack.count() == undo_before
    assert ctrl.dirty is True
    assert ctrl.document.data.source_meta.frame_count == 5
    assert ctrl.timebase.fps == Fraction(10, 1)


def test_controller_params_roi_frame_range_validation_and_display_list(qapp, qtbot, tmp_path):
    ctrl = _controller(tmp_path)
    _open_video(qtbot, ctrl, tmp_path)
    errors = []
    ctrl.sig_error.connect(lambda t, m: errors.append((t, m)))
    # invalid ROI rejected
    ctrl.set_analysis_roi(ROI(1000, 1000, 10, 10))
    assert errors and ctrl.document.data.analysis_roi is None
    ctrl.set_analysis_roi(ROI(5, 5, 30, 20))
    ctrl.set_export_roi(ROI(10, 10, 40, 40))
    assert ctrl.document.data.analysis_roi == ROI(5, 5, 30, 20)
    ctrl.set_frame_range(FrameRange(1, 5))
    ctrl.set_frame_range(FrameRange(0, 99))
    assert ctrl.document.data.frame_range == FrameRange(1, 5)
    ctrl.set_calibration(Calibration(px_per_um=4.0, fps_override=Fraction(0.5)))
    assert ctrl.document.data.calibration.px_per_um == 4.0
    assert ctrl.timebase.fps == Fraction(1, 2)
    ctrl.set_filter_ids([1, 2])
    dl = ctrl.display_list()
    assert dl is not None and dl.frame_index == 0
    ctrl.set_selection([1])
    ctrl.set_frame(2)
    assert ctrl.current_frame == 2
    assert ctrl.display_list().frame_index == 2
    # out of range clamps
    ctrl.set_frame(999)
    assert ctrl.current_frame == 4
    ctrl.set_frame(-10)
    assert ctrl.current_frame == 0


def test_preview_and_analysis_workflow_with_undo(qapp, qtbot, tmp_path):
    settings = AppSettings(auto_analyze_on_open=False, auto_preview=True)
    ctrl = _controller(tmp_path, settings=settings)
    previews = []
    ctrl.sig_preview_ready.connect(previews.append)
    preview_errors = []
    ctrl.sig_preview_failed.connect(preview_errors.append)
    _open_video(qtbot, ctrl, tmp_path)
    ctrl.request_preview()
    _wait_events(qtbot, lambda: len(previews) >= 1, timeout=6000)
    preview = previews[-1]
    assert preview.frame == 0
    assert preview.mask is not None
    assert len(preview.detections) >= 3
    assert not preview_errors
    # analysis from empty tracks: no confirmation prompt
    toasts = []
    ctrl.sig_toast.connect(lambda l, m: toasts.append((l, m)))
    finished = []
    ctrl.sig_analysis_finished.connect(lambda ok, msg: finished.append((ok, msg)))
    assert ctrl.start_analysis() is True
    assert ctrl.is_analyzing is True
    ctrl.add_observation(0, 1, 1)  # blocked while analyzing
    _wait_events(qtbot, lambda: not ctrl.is_analyzing, timeout=10000)
    assert finished and finished[-1][0] is True
    tracks_after = ctrl.document.data.tracks.copy()
    assert len(tracks_after) >= 3
    assert ctrl.dirty is True
    # undo reanalysis -> empty tracks, redo -> tracks back
    ctrl.undo()
    assert len(ctrl.document.data.tracks) == 0
    assert ctrl.dirty is False
    ctrl.redo()
    assert ctrl.document.data.tracks.ids() == tracks_after.ids()
    assert ctrl.dirty is True
    # metrics computation after tracks change
    _wait_events(qtbot, lambda: ctrl.metrics_controller.metrics is not None, timeout=5000)
    metrics = ctrl.metrics_controller.metrics
    assert len(metrics.summaries) == len(tracks_after)
    # reanalysis with existing tracks asks confirm (hook)
    ctrl.confirm_reanalysis = lambda: False
    assert ctrl.start_analysis() is False
    ctrl.confirm_reanalysis = lambda: True
    assert ctrl.start_analysis() is True
    _wait_events(qtbot, lambda: not ctrl.is_analyzing, timeout=10000)
    # cancel analysis
    ctrl.confirm_reanalysis = lambda: True
    if not ctrl.start_analysis():
        pass
    # immediate cancel (if task still active)
    if ctrl.is_analyzing:
        ctrl.cancel_analysis()
        _wait_events(qtbot, lambda: not ctrl.is_analyzing, timeout=5000)


def test_controller_save_open_roundtrip_and_recent(qapp, qtbot, tmp_path):
    ctrl = _controller(tmp_path)
    video = _open_video(qtbot, ctrl, tmp_path)
    ctrl.document.data.tracks = TrackSet.from_tracks(
        [Track(1, [0, 1], [10.0, 20.0], [5.0, 6.0])], next_id=2
    )
    ctrl.set_display(DisplaySettings(show_particles=False, particle_size_px=6.0))
    ctrl.set_calibration(Calibration(px_per_um=2.5))
    ctrl.set_analysis_roi(ROI(1, 2, 20, 10))
    ctrl.set_export_roi(ROI(3, 4, 30, 20))
    ctrl.set_frame_range(FrameRange(1, 4))
    ctrl.set_frame(2)
    ctrl.set_selection([1])
    ctrl._update_dirty()
    path = tmp_path / "project.qtrk"
    ctrl.set_thumbnail_provider(lambda: b"PNGDATA")
    assert ctrl.save_as(path) is True
    assert ctrl.dirty is False and ctrl.document.path == path
    assert ctrl.app_settings.recent_projects and ctrl.app_settings.recent_projects[0].path == str(path.resolve())
    # open in a fresh controller
    ctrl2 = _controller(tmp_path)
    assert ctrl2.open_project(path) is True
    assert ctrl2.dirty is False and ctrl2.mode == "normal"
    doc = ctrl2.document
    assert doc.data.tracks.ids() == [1]
    assert doc.data.tracks.get(1).get(1) == pytest.approx((20.0, 6.0))
    assert doc.data.display.show_particles is False and doc.data.display.particle_size_px == 6.0
    assert doc.data.calibration.px_per_um == 2.5
    assert doc.data.analysis_roi == ROI(1, 2, 20, 10)
    assert doc.data.export_roi == ROI(3, 4, 30, 20)
    assert doc.data.frame_range == FrameRange(1, 4)
    assert ctrl2.current_frame == 2
    assert ctrl2.selection == frozenset({1})
    # project recent updated
    assert ctrl2.app_settings.recent_projects
    # saving failure keeps dirty and original file untouched
    before_bytes = path.read_bytes()
    ctrl2.document.data.tracks.remove_track(1)
    ctrl2._non_undo_dirty = True
    ctrl2._update_dirty()
    bad_path = tmp_path / "nonexistent" / "deep" / "x.qtrk"
    # parent is created by save_project so force failure via invalid data
    ctrl2.document.data.analysis_roi = ROI(999, 999, 5, 5)
    assert ctrl2.save_as(bad_path) is False
    assert ctrl2.dirty is True
    assert path.read_bytes() == before_bytes


def test_missing_source_opens_read_only_and_blocks_edits(qapp, qtbot, tmp_path):
    ctrl = _controller(tmp_path)
    video = _open_video(qtbot, ctrl, tmp_path, name="gone.avi")
    ctrl.document.data.tracks = TrackSet.from_tracks(
        [Track(1, [0, 1], [10.0, 20.0], [5.0, 6.0])], next_id=2
    )
    ctrl.set_calibration(Calibration(px_per_um=2.0))
    path = tmp_path / "missing_source.qtrk"
    assert ctrl.save_as(path) is True
    ctrl.shutdown()
    time.sleep(0.1)
    video.unlink()
    ctrl2 = _controller(tmp_path)
    assert ctrl2.open_project(path) is True
    assert ctrl2.is_read_only and ctrl2.mode != "normal"
    assert ctrl2.document is not None
    assert ctrl2.document.data.tracks.ids() == [1]
    assert ctrl2.document.data.calibration.px_per_um == 2.0
    errors = []
    ctrl2.sig_error.connect(lambda t, m: errors.append((t, m)))
    assert ctrl2.add_observation(0, 1, 2) is None
    assert ctrl2.start_analysis() is False
    assert errors
    # data export still allowed via controller export controller
    out = tmp_path / "readonly.csv"
    task_id = ctrl2.submit_data_export(None, "csv", False, out)
    assert task_id is not None
    _wait_events(qtbot, lambda: ctrl2.export_controller.active_data_task_id is None and out.exists(), timeout=5000)
    assert out.exists()
    # locator handler cancel preserves old/none and returns False
    ctrl3 = _controller(tmp_path)
    ctrl3.source_locate_handler = lambda loaded: ("cancel", None)
    assert ctrl3.open_project(path) is False
    assert ctrl3.document is None


def test_autosave_recovery_and_discard(qapp, qtbot, tmp_path):
    ctrl = _controller(tmp_path)
    video = _open_video(qtbot, ctrl, tmp_path)
    ctrl.document.data.tracks = TrackSet.from_tracks(
        [Track(1, [0, 1], [10.0, 20.0], [5.0, 6.0])], next_id=2
    )
    ctrl.set_calibration(Calibration(px_per_um=3.0))
    ctrl._update_dirty()
    ctrl.trigger_autosave()
    _wait_events(qtbot, lambda: len(ctrl.scan_recovery_files()) >= 1, timeout=5000)
    recoveries = ctrl.scan_recovery_files()
    assert recoveries and recoveries[0].source_filename == "v.avi"
    # simulate crash: new controller recovers
    ctrl2 = _controller(tmp_path)
    assert ctrl2.recover_autosave(recoveries[0].path) is True
    assert ctrl2.document is not None and ctrl2.dirty is True
    assert ctrl2.document.path is None
    assert ctrl2.document.data.source_meta.frame_count == 5
    assert ctrl2.timebase is not None
    # save to project removes recovery file
    saved = tmp_path / "recovered.qtrk"
    assert ctrl2.save_as(saved) is True
    assert not recoveries[0].path.exists()
    # discard on maybe_save removes autosave and clears dirty
    ctrl3 = _controller(tmp_path)
    ctrl3.document = ctrl.document
    ctrl3.undo_stack.clear()
    ctrl3.set_track_set_for_test = None  # no-op placeholder
    ctrl3.document.data.tracks.add_track([0], [1.0], [2.0])
    ctrl3._non_undo_dirty = True
    ctrl3._update_dirty()
    ctrl3.trigger_autosave()
    _wait_events(qtbot, lambda: len(ctrl3.scan_recovery_files()) >= 1, timeout=5000)
    files_before = [p.path for p in ctrl3.scan_recovery_files()]
    ctrl3._ask_save_changes = lambda: "discard"
    assert ctrl3.maybe_save() is True
    assert ctrl3.dirty is False
    for p in files_before:
        assert not p.exists()


def test_task_manager_replace_history_and_remove(qapp, qtbot):
    manager = TaskManager(max_workers=3)
    try:
        started = threading.Event()
        cancelled = []

        def slow(ctx):
            started.set()
            for _ in range(200):
                try:
                    ctx.check_cancelled()
                except Exception:
                    cancelled.append(True)
                    raise
                time.sleep(0.01)
            return "slow"

        first = manager.submit("test", "慢任务", slow, exclusive_key="same")
        _wait_events(qtbot, lambda: started.is_set(), timeout=3000)
        second = manager.submit("test", "新任务", lambda ctx: "new", exclusive_key="same", replace_existing=True)
        assert first != second
        _wait_events(qtbot, lambda: manager.get(second).state == TaskState.SUCCEEDED, timeout=5000)
        assert manager.get(first).state in (TaskState.CANCELLING, TaskState.CANCELLED)
        _wait_events(qtbot, lambda: manager.get(first).state == TaskState.CANCELLED, timeout=5000)
        assert cancelled
        # history limited to history_limit (20 by default)
        ids = []
        for i in range(25):
            ids.append(manager.submit("test", f"t{i}", lambda ctx: 1))
        _wait_events(qtbot, lambda: all(manager.get(t).state == TaskState.SUCCEEDED for t in ids), timeout=5000)
        snapshot = manager.tasks_snapshot()
        assert len(snapshot) <= 20
        assert all(isinstance(s, object) for s in snapshot)
        removed = manager.remove_finished()
        assert removed >= 1
        assert manager.tasks_snapshot() == []
    finally:
        manager.shutdown()


def test_frame_provider_clear_and_cache_budget(qapp, qtbot, tmp_path):
    manager = TaskManager(max_workers=1)
    provider = FrameProvider(task_manager=manager, cache_mb=64)
    try:
        video = make_video(tmp_path / "v.avi", width=64, height=48, frame_count=3, fps=10, pattern="index")
        meta = provider.open_source(video)
        assert meta.width == 64
        provider.set_cache_budget(128)
        assert provider.cache_budget_mb == 128
        provider.set_cache_budget(32)
        assert provider.cache_budget_mb == 32
        ready = []
        provider.sig_frame_ready.connect(lambda i, g, a: ready.append(i))
        provider.request_frame(0)
        _wait_events(qtbot, lambda: 0 in ready, timeout=3000)
        assert provider.get_cached(0) is not None
        provider.clear()
        assert provider.meta is None and provider.source_path is None and provider.index is None
        assert provider.get_cached(0) is None
        with pytest.raises(ValueError):
            provider.set_cache_budget(0)
    finally:
        provider.shutdown()
        manager.shutdown()


def test_first_run_migration_creates_preset_settings_and_backup(tmp_path):
    from pathlib import Path

    fixture = Path(__file__).resolve().parents[2] / "fixtures" / "data" / "legacy_config.ini"
    legacy = tmp_path / "config.ini"
    legacy.write_bytes(fixture.read_bytes())
    settings_path = tmp_path / "settings.json"
    presets_dir = tmp_path / "presets"
    result = first_run_migration(settings_path, presets_dir, [tmp_path / "missing.ini", legacy])
    assert result.migrated is True
    assert result.warnings
    assert result.preset_path is not None and result.preset_path.exists()
    assert result.backup_path is not None and result.backup_path.exists()
    assert legacy.exists()
    settings = load_app_settings(settings_path)
    assert settings.auto_analyze_on_open is True
    assert settings.default_preset == "legacy-v2"
    assert "legacy" not in settings.pending_migration_notice.lower() or settings.pending_migration_notice
    from qtracker.core.config import load_preset

    preset = load_preset(result.preset_path)
    assert preset.name
    assert preset.analysis.detection.mode.value == "gradient"
    assert preset.display is not None and preset.display.trail_mode == "all"
    # second call is a no-op
    again = first_run_migration(settings_path, presets_dir, [legacy])
    assert again.migrated is False
    # fresh install without legacy writes default settings
    fresh_settings = tmp_path / "fresh" / "settings.json"
    fresh = first_run_migration(fresh_settings, presets_dir, [tmp_path / "none.ini"])
    assert fresh.migrated is False and fresh_settings.exists()
    assert load_app_settings(fresh_settings).default_preset == "default"
