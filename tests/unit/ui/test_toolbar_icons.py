"""Tests for toolbar icon-only actions and undo/redo disabled states."""

from __future__ import annotations

from PySide6.QtCore import Qt

from qtracker.core.config import AppSettings
from qtracker.ui.canvas import CanvasTool
from qtracker.ui.controllers import DocumentController
from qtracker.ui.main_window import MainWindow
from tests.fixtures.video_factory import make_video


def test_toolbar_icon_actions_and_disabled_undo_redo(qapp, qtbot, tmp_path):
    ctrl = DocumentController(
        app_settings=AppSettings(auto_analyze_on_open=False, auto_preview=False),
        app_settings_path=tmp_path / "settings.json",
        autosave_dir=tmp_path / "autosave",
        presets_dir=tmp_path / "presets",
    )
    window = MainWindow(ctrl)
    qtbot.addWidget(window)
    window.resize(1000, 720)
    window.show()
    qtbot.waitExposed(window)
    try:
        video = make_video(tmp_path / "v.avi", width=160, height=120, frame_count=5, fps=10, pattern="blobs")
        ready = []
        ctrl.sig_frame_ready.connect(lambda i, g, a: ready.append(i))
        assert window.open_path(video) is True
        qtbot.waitUntil(lambda: ctrl.meta_ready and 0 in ready, timeout=5000)
        qapp.processEvents()

        # Requested toolbar actions are icon-only buttons with valid, distinct icons.
        icon_actions = [
            window.action_close_project,
            window.action_undo,
            window.action_redo,
            window.action_tool_sample,
            window.action_tasks,
        ]
        for action in icon_actions:
            assert not action.icon().isNull(), action.text()
            button = window.toolbar.widgetForAction(action)
            assert button is not None
            assert button.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly
            assert not button.icon().isNull()

        open_video_icon = window.action_open_video.icon().pixmap(32, 32).toImage()
        open_project_icon = window.action_open_project.icon().pixmap(32, 32).toImage()
        assert not open_video_icon.isNull() and not open_project_icon.isNull()
        assert open_video_icon != open_project_icon
        save_icon = window.action_save.icon().pixmap(32, 32).toImage()
        export_icon = window.action_export.icon().pixmap(32, 32).toImage()
        assert not save_icon.isNull() and not export_icon.isNull()
        assert save_icon != export_icon

        # Undo/redo are disabled and grayed out until an edit exists.
        assert window.action_undo.isEnabled() is False
        assert window.action_redo.isEnabled() is False
        undo_button = window.toolbar.widgetForAction(window.action_undo)
        redo_button = window.toolbar.widgetForAction(window.action_redo)
        assert undo_button.isEnabled() is False
        assert redo_button.isEnabled() is False

        # Adding an observation makes undo available (icon becomes active) and redo stays disabled.
        new_id = ctrl.add_observation(0, 40.0, 40.0)
        assert new_id is not None
        qapp.processEvents()
        assert window.action_undo.isEnabled() is True
        assert window.action_redo.isEnabled() is False
        assert undo_button.isEnabled() is True
        assert redo_button.isEnabled() is False
        ctrl.undo()
        qapp.processEvents()
        assert window.action_undo.isEnabled() is False
        assert window.action_redo.isEnabled() is True

        # Sample picking action is checked while the tool is active and toggles off.
        window.action_tool_sample.trigger()
        qapp.processEvents()
        assert window.canvas.current_tool() == CanvasTool.SAMPLE_PICK
        assert window.parameter_panel.sample_pick_button.isChecked() is True
        assert window.action_tool_sample.isChecked() is True
        window.action_tool_sample.trigger()
        qapp.processEvents()
        assert window.canvas.current_tool() == CanvasTool.SELECT
        assert window.parameter_panel.sample_pick_button.isChecked() is False
    finally:
        ctrl._ask_save_changes = lambda: "discard"
        ctrl.shutdown()
        window.close()


def test_disabled_toolbar_icon_is_lightened(qapp):
    from collections import Counter

    from PySide6.QtGui import QIcon

    from qtracker.ui.theme import apply_theme

    apply_theme(qapp, "light")
    icon = QIcon(":/icon/undo")

    def dominant_rgb(image):
        counts = Counter()
        for y in range(image.height()):
            for x in range(image.width()):
                color = image.pixelColor(x, y)
                if color.alpha() == 255:
                    counts[(color.red(), color.green(), color.blue())] += 1
        return counts.most_common(1)[0][0]

    normal = dominant_rgb(icon.pixmap(32, 32, QIcon.Mode.Normal).toImage())
    disabled = dominant_rgb(icon.pixmap(32, 32, QIcon.Mode.Disabled).toImage())
    assert sum(normal) / 3 < 60
    assert sum(disabled) / 3 >= 150


def test_hand_tool_on_toolbar_and_shortcut_pans_view(qapp, qtbot, tmp_path):
    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtTest import QTest

    ctrl = DocumentController(
        app_settings=AppSettings(auto_analyze_on_open=False, auto_preview=False),
        app_settings_path=tmp_path / "settings.json",
        autosave_dir=tmp_path / "autosave",
        presets_dir=tmp_path / "presets",
    )
    window = MainWindow(ctrl)
    qtbot.addWidget(window)
    window.resize(1000, 720)
    window.show()
    qtbot.waitExposed(window)
    try:
        video = make_video(tmp_path / "v.avi", width=160, height=120, frame_count=4, fps=10, pattern="blobs")
        ready = []
        ctrl.sig_frame_ready.connect(lambda i, g, a: ready.append(i))
        assert window.open_path(video) is True
        qtbot.waitUntil(lambda: ctrl.meta_ready and 0 in ready, timeout=5000)
        qapp.processEvents()
        assert not window.action_tool_pan.icon().isNull()
        assert window.toolbar.widgetForAction(window.action_tool_pan) is not None
        window.canvas.set_zoom(1.0, QPointF(window.canvas.width() / 2, window.canvas.height() / 2))
        window.canvas.setFocus()
        QTest.keyClick(window.canvas, Qt.Key.Key_H)
        assert window.canvas.current_tool() == CanvasTool.PAN
        assert window.action_tool_pan.isChecked()
        offset0 = QPointF(window.canvas._offset)
        QTest.mousePress(window.canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(200, 150))
        QTest.mouseMove(window.canvas, QPoint(240, 170))
        QTest.mouseRelease(window.canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(240, 170))
        assert window.canvas._offset.x() == offset0.x() + 40
        assert window.canvas._offset.y() == offset0.y() + 20
        assert window.action_tool_pan.isChecked()
    finally:
        ctrl._ask_save_changes = lambda: "discard"
        ctrl.shutdown()
        window.close()
