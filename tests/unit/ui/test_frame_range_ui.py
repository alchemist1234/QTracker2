"""UI tests for v3.0.1-8 frame range controls, timeline handles and export options."""

from __future__ import annotations

from fractions import Fraction
from types import SimpleNamespace

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QMessageBox, QSpinBox

import resources_rc  # noqa: F401
from qtracker.core.models import Calibration, FrameRange, Track, TrackSet, VideoMeta
from qtracker.core.params import AnalysisParams, DisplaySettings
from qtracker.core.project import ProjectData
from qtracker.ui.dialogs.export_wizard import ExportWizard
from qtracker.ui.panels.parameter_panel import ParameterPanel
from qtracker.ui.playback import LoopMode
from qtracker.ui.timeline.timeline_bar import TimelineBar
from qtracker.ui.timeline.timeline_slider import TimelineSlider


def _show_slider(qtbot, count=100, frame_range=None):
    slider = TimelineSlider()
    qtbot.addWidget(slider)
    slider.resize(400, 22)
    slider.set_frame_count(count)
    slider.set_frame_range(frame_range if frame_range is not None else FrameRange(20, 60))
    slider.show()
    qtbot.waitExposed(slider)
    return slider


def test_timeline_slider_drag_commit_cancel_and_double_click(qapp, qtbot):
    slider = _show_slider(qtbot)
    previews = []
    changed = []
    slider.sig_range_preview.connect(previews.append)
    slider.sig_range_changed.connect(changed.append)
    y = 5
    # Drag start handle from frame 20 to frame 10.
    start_x = int(round(slider._frame_to_x(20)))
    target_x = int(round(slider._frame_to_x(10)))
    QTest.mousePress(slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(start_x, y))
    QTest.mouseMove(slider, QPoint(target_x, y))
    assert previews and previews[-1].start == 10 and previews[-1].end == 60
    QTest.mouseRelease(slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(target_x, y))
    assert changed[-1] == FrameRange(10, 60)
    assert slider.toolTip().startswith("第 ")
    # Drag end handle from frame 59 to frame 80.
    end_x = int(round(slider._frame_to_x(59)))
    target_x = int(round(slider._frame_to_x(80)))
    QTest.mousePress(slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(end_x, y))
    QTest.mouseMove(slider, QPoint(target_x, y))
    QTest.mouseRelease(slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(target_x, y))
    assert changed[-1].start == 10 and changed[-1].end == 81
    # Escape cancels an in-progress drag without committing.
    count_before = len(changed)
    start_x = int(round(slider._frame_to_x(10)))
    QTest.mousePress(slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(start_x, y))
    QTest.mouseMove(slider, QPoint(int(round(slider._frame_to_x(30))), y))
    QTest.keyClick(slider, Qt.Key.Key_Escape)
    QTest.mouseRelease(slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(start_x, y))
    assert len(changed) == count_before
    assert previews[-1] == FrameRange(10, 81)
    # Double click restores all frames.
    mid_x = int(round(slider._frame_to_x(40)))
    QTest.mouseDClick(slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(mid_x, y))
    assert changed[-1] is None
    assert slider.toolTip().startswith("第 ")
    # Dragging a handle from the default full-video state enters a custom range.
    end_x = int(round(slider._frame_to_x(99)))
    target_x = int(round(slider._frame_to_x(50)))
    QTest.mousePress(slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(end_x, y))
    QTest.mouseMove(slider, QPoint(target_x, y))
    QTest.mouseRelease(slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(target_x, y))
    assert changed[-1] == FrameRange(0, 51)


def test_timeline_slider_disabled_when_frame_count_unknown(qapp, qtbot):
    slider = TimelineSlider()
    qtbot.addWidget(slider)
    slider.set_frame_count(0)
    assert not slider.isEnabled()
    slider.set_frame_count(5)
    assert slider.isEnabled()


def test_timeline_bar_range_buttons_loop_menu_and_preview(qapp, qtbot):
    bar = TimelineBar()
    qtbot.addWidget(bar)
    bar.set_frame_count(10)
    bar.set_frame_range(None)
    assert bar.set_start_button.accessibleName() == "设为起点"
    assert bar.set_end_button.accessibleName() == "设为终点"
    assert bar.set_start_button.text() == "设为起点"
    assert bar.set_end_button.text() == "设为终点"
    for button in (bar.set_start_button, bar.set_end_button):
        assert button.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly
        assert not button.icon().isNull()
        assert button.toolTip()
    starts = []
    ends = []
    bar.sig_set_start_requested.connect(lambda: starts.append(True))
    bar.sig_set_end_requested.connect(lambda: ends.append(True))
    bar.set_start_button.click()
    bar.set_end_button.click()
    assert starts == [True] and ends == [True]
    assert bar.range_button.width() >= 64
    assert bar.range_button.text() == "全片"
    assert "1–10" in bar.range_button.toolTip()
    assert not bar.loop_actions[LoopMode.SELECTED].isEnabled()
    assert not bar.loop_button.isCheckable()
    bar.set_frame_range(FrameRange(2, 6))
    assert bar.range_button.text() == "3–6"
    assert "3–6" in bar.range_button.toolTip()
    assert bar.loop_actions[LoopMode.SELECTED].isEnabled()
    assert bar.loop_actions[LoopMode.SELECTED].text() == "所选部分循环"
    bar.loop_actions[LoopMode.ALL].trigger()
    assert bar.loop_mode == LoopMode.ALL and "全片循环" in bar.loop_button.toolTip()
    assert not bar.loop_button.isChecked()
    bar.loop_actions[LoopMode.SELECTED].trigger()
    assert bar.loop_mode == LoopMode.SELECTED and "所选部分循环" in bar.loop_button.toolTip()
    assert bar.loop_actions[LoopMode.SELECTED].text() == "所选部分循环"
    assert not bar.loop_button.isChecked()
    images = {
        mode: bar._loop_icons[mode].pixmap(18, 18).toImage() for mode in (LoopMode.OFF, LoopMode.ALL, LoopMode.SELECTED)
    }
    assert images[LoopMode.OFF] != images[LoopMode.ALL]
    assert images[LoopMode.ALL] != images[LoopMode.SELECTED]
    assert images[LoopMode.OFF] != images[LoopMode.SELECTED]
    bar.set_frame_range(None)
    assert bar.loop_mode == LoopMode.OFF
    assert not bar.loop_actions[LoopMode.SELECTED].isEnabled()
    # Live range preview updates the range button text.
    bar.slider.sig_range_preview.emit(FrameRange(1, 5))
    assert bar.range_button.text() == "2–5"
    bar.slider.sig_range_preview.emit(None)
    assert bar.range_button.text() == "全片"


def test_timeline_bar_exact_range_editor_validation_and_full_reset(qapp, qtbot, monkeypatch, tmp_path):
    bar = TimelineBar()
    qtbot.addWidget(bar)
    bar.set_frame_count(10)
    bar.set_frame_range(None)
    changed = []
    bar.sig_range_changed.connect(changed.append)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warnings.append(a))

    def run_editor(*, start=None, end=None, full=False, cancel=False):
        def fake_exec(dialog):
            spins = dialog.findChildren(QSpinBox)
            boxes = dialog.findChildren(QDialogButtonBox)
            if start is not None:
                spins[0].setValue(start)
                spins[1].setValue(end)
            if full:
                next(b for b in boxes[0].buttons() if b.text() == "全片").click()
            elif cancel:
                boxes[0].button(QDialogButtonBox.StandardButton.Cancel).click()
            else:
                boxes[0].button(QDialogButtonBox.StandardButton.Ok).click()
            return dialog.result()

        monkeypatch.setattr(QDialog, "exec", fake_exec)
        bar._open_range_editor()

    run_editor(start=3, end=7)
    assert changed[-1] == FrameRange(2, 7)
    assert bar.range_button.text() == "3–7"
    # Invalid order is rejected with a warning and emits nothing.
    before = len(changed)
    run_editor(start=8, end=4)
    assert warnings and len(changed) == before
    # Cancel emits nothing.
    run_editor(start=2, end=5, cancel=True)
    assert len(changed) == before
    # Full resets to all frames.
    run_editor(full=True)
    assert changed[-1] is None and bar.range_button.text() == "全片"


def test_parameter_panel_has_no_frame_range_inputs(qapp, qtbot, tmp_path):
    panel = ParameterPanel(presets_dir=tmp_path / "presets", bundled_presets_dir=tmp_path / "bundled")
    qtbot.addWidget(panel)
    assert not hasattr(panel, "start_frame_spin")
    assert not hasattr(panel, "end_frame_spin")
    assert not hasattr(panel, "sig_frame_range_changed")
    assert hasattr(panel, "roi_button") and hasattr(panel, "roi_label")
    assert panel.roi_button.text() == "框选"


def _fake_wizard_controller(frame_range, count=10, tmp_path=None):
    meta = VideoMeta(width=100, height=80, fps=Fraction(10, 1), frame_count=count)
    data = ProjectData(
        source_meta=meta,
        source_path=None,
        frame_range=frame_range,
        analysis_roi=None,
        export_roi=None,
        params=AnalysisParams(),
        calibration=Calibration(),
        display=DisplaySettings(),
        tracks=TrackSet.from_tracks([Track(1, [0, 1], [1.0, 2.0], [1.0, 2.0])], next_id=2),
    )
    calls = []

    def submit_data_export(scope_ids, fmt, include_summary, output_path, *, frame_range=None):
        calls.append((scope_ids, fmt, include_summary, output_path, frame_range))
        return "task-1"

    controller = SimpleNamespace(
        document=SimpleNamespace(data=data),
        selection=frozenset(),
        filter_ids=None,
        app_settings=SimpleNamespace(export_defaults=None),
        is_read_only=False,
        submit_data_export=submit_data_export,
    )
    return controller, calls


def test_export_wizard_data_frame_range_defaults_and_submit(qapp, qtbot, monkeypatch, tmp_path):
    controller, calls = _fake_wizard_controller(FrameRange(2, 6), tmp_path=tmp_path)
    wizard = ExportWizard(controller, initial_type="csv")
    qtbot.addWidget(wizard)
    assert wizard.data_frame_current_radio.isChecked()
    assert wizard.data_frame_current_radio.isEnabled()
    assert "3–6" in wizard.data_frame_current_radio.text()
    assert wizard.data_kwargs()["frame_range"] == FrameRange(2, 6)
    # Custom range shows the existing-results-only notice and submits with it.
    wizard.data_frame_custom_radio.setChecked(True)
    wizard.data_frame_start_spin.setValue(4)
    wizard.data_frame_end_spin.setValue(8)
    assert wizard.data_kwargs()["frame_range"] == FrameRange(3, 8)
    assert wizard.data_frame_note_label.isVisibleTo(wizard)
    assert "不会自动重新分析" in wizard.data_frame_note_label.text()
    wizard.data_frame_all_radio.setChecked(True)
    assert wizard.data_kwargs()["frame_range"] is None
    assert not wizard.data_frame_note_label.isVisibleTo(wizard)
    # Invalid custom range blocks submission.
    wizard.data_frame_custom_radio.setChecked(True)
    wizard.data_frame_start_spin.setValue(9)
    wizard.data_frame_end_spin.setValue(3)
    assert wizard._validate_options() is False
    assert wizard.error_label.text()
    # Valid custom range is passed through on export submission.
    out = tmp_path / "out.csv"
    wizard.data_output_edit.setText(str(out))
    wizard.data_frame_start_spin.setValue(2)
    wizard.data_frame_end_spin.setValue(5)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    assert wizard.start_export() is True
    assert calls and calls[-1][4] == FrameRange(1, 5)


def test_export_wizard_defaults_without_analysis_range_and_video_default_all(qapp, qtbot, tmp_path):
    controller, _calls = _fake_wizard_controller(None, tmp_path=tmp_path)
    wizard = ExportWizard(controller, initial_type="csv")
    qtbot.addWidget(wizard)
    assert wizard.data_frame_all_radio.isChecked()
    assert not wizard.data_frame_current_radio.isEnabled()
    assert wizard.data_kwargs()["frame_range"] is None

    controller2, _calls2 = _fake_wizard_controller(FrameRange(2, 6), tmp_path=tmp_path)
    video_wizard = ExportWizard(controller2, initial_type="video")
    qtbot.addWidget(video_wizard)
    assert video_wizard.frame_all_radio.isChecked()
    assert video_wizard.video_kwargs()["frame_range"] == FrameRange(0, 10)
    assert video_wizard.frame_current_radio.isEnabled()
    video_wizard.frame_current_radio.setChecked(True)
    assert video_wizard.video_kwargs()["frame_range"] == FrameRange(2, 6)
    video_wizard.frame_custom_radio.setChecked(True)
    video_wizard.frame_start_spin.setValue(4)
    video_wizard.frame_end_spin.setValue(7)
    assert video_wizard.video_kwargs()["frame_range"] == FrameRange(3, 7)
