"""Tests for the unified bottom tool window (results, tasks, messages)."""

from __future__ import annotations

from PySide6.QtCore import Qt

from qtracker.core.config import AppSettings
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
    window.resize(1100, 760)
    window.show()
    qtbot.waitExposed(window)
    video = make_video(tmp_path / "v.avi", width=160, height=120, frame_count=4, fps=10, pattern="blobs")
    ready = []
    ctrl.sig_frame_ready.connect(lambda i, g, a: ready.append(i))
    assert window.open_path(video) is True
    qtbot.waitUntil(lambda: ctrl.meta_ready and 0 in ready, timeout=5000)
    qtbot.wait(20)
    return window, ctrl


def test_bottom_tool_window_tabs_resize_collapse_and_hide(qapp, qtbot, tmp_path):
    window, ctrl = _make_window(tmp_path, qtbot)
    try:
        bottom = window.bottom_tool_window
        assert bottom.tab_ids() == ["results", "tasks", "messages"]
        assert bottom.is_collapsed()
        assert bottom.height() == bottom.header_height()
        assert not window.action_results.isChecked()

        # Opening results expands the bottom tool window and can be resized.
        window.action_results.trigger()
        qapp.processEvents()
        assert not bottom.is_collapsed()
        assert bottom.active_tab() == "results"
        assert window.results_dock.isVisible()
        assert window.action_results.isChecked()
        assert window.main_v_splitter.sizes()[1] > 100
        window.main_v_splitter.setSizes([420, 180])
        qapp.processEvents()
        assert bottom.height() >= 140

        # Clicking the active tab collapses the bottom panel back to its tab bar.
        bottom._buttons["results"].click()
        qapp.processEvents()
        assert bottom.is_collapsed()
        assert bottom.height() == bottom.header_height()
        assert not window.action_results.isChecked()

        # Switching to tasks expands and checks the tasks action.
        bottom._buttons["tasks"].click()
        qapp.processEvents()
        assert not bottom.is_collapsed()
        assert bottom.active_tab() == "tasks"
        assert window.task_center.isVisible()
        assert window.action_tasks.isChecked()

        # Hiding removes the entire bottom panel; the view actions reopen it.
        bottom.hide_button.click()
        qapp.processEvents()
        assert not bottom.isVisible()
        window.action_results.trigger()
        qapp.processEvents()
        assert bottom.isVisible()
        assert not bottom.is_collapsed()
        assert bottom.active_tab() == "results"
    finally:
        ctrl.shutdown()
        window.close()


def test_messages_tab_records_toasts_and_unread_badge(qapp, qtbot, tmp_path):
    window, ctrl = _make_window(tmp_path, qtbot)
    try:
        bottom = window.bottom_tool_window
        window._on_toast("warning", "第一条消息")
        qapp.processEvents()
        assert any("第一条消息" in entry[2] for entry in window.message_panel.messages())
        assert bottom._buttons["messages"].text() == "消息 (1)"
        window.action_messages.trigger()
        qapp.processEvents()
        assert not bottom.is_collapsed()
        assert bottom.active_tab() == "messages"
        assert window.message_panel.isVisible()
        assert bottom._buttons["messages"].text() == "消息"
        window.message_panel.clear_button.click()
        qapp.processEvents()
        assert window.message_panel.messages() == []
        assert window.message_panel.list_widget.count() == 0
    finally:
        ctrl.shutdown()
        window.close()


def test_side_tool_windows_collapse_and_restore(qapp, qtbot, tmp_path):
    window, ctrl = _make_window(tmp_path, qtbot)
    try:
        assert window.left_window.isVisible()
        assert window.right_window.isVisible()
        assert not window.left_strip.isVisible()
        assert not window.right_strip.isVisible()
        sizes = window.splitter.sizes()
        assert sizes[0] >= 160 and sizes[2] >= 240
        left_width = sizes[0]

        window.left_window.header.collapse_button.click()
        qapp.processEvents()
        assert not window.left_window.isVisible()
        assert window.left_strip.isVisible()
        assert not window.left_strip.isChecked()
        assert window.splitter.sizes()[0] == 0
        window.left_strip.click()
        qapp.processEvents()
        assert window.left_window.isVisible()
        assert not window.left_strip.isVisible()
        assert window.splitter.sizes()[0] >= left_width - 20

        window.right_window.header.collapse_button.click()
        qapp.processEvents()
        assert not window.right_window.isVisible()
        assert window.right_strip.isVisible()
        assert not window.right_strip.isChecked()
        window.right_strip.click()
        qapp.processEvents()
        assert window.right_window.isVisible()
        assert not window.right_strip.isVisible()
    finally:
        ctrl.shutdown()
        window.close()


def test_workspace_layout_capture_and_restore(qapp, qtbot, tmp_path):
    window, ctrl = _make_window(tmp_path, qtbot)
    try:
        window.left_window.header.collapse_button.click()
        window.action_messages.trigger()
        qapp.processEvents()
        window.main_v_splitter.setSizes([380, 220])
        qapp.processEvents()
        layout = window._capture_workspace_layout()
        assert layout["left_visible"] is False
        assert layout["bottom_tab"] == "messages"
        assert layout["bottom_collapsed"] is False
        assert layout["bottom_height"] >= 120

        window._apply_workspace_layout(
            {
                "left_visible": True,
                "right_visible": True,
                "left_width": 230,
                "right_width": 300,
                "bottom_visible": True,
                "bottom_collapsed": True,
                "bottom_tab": "tasks",
                "bottom_height": 190,
            }
        )
        qapp.processEvents()
        assert window.left_window.isVisible()
        assert window.right_window.isVisible()
        assert not window.left_strip.isVisible()
        assert not window.right_strip.isVisible()
        assert window.bottom_tool_window.active_tab() == "tasks"
        assert window.bottom_tool_window.is_collapsed()
        assert window._bottom_expanded_height == 190
    finally:
        ctrl.shutdown()
        window.close()


def test_toast_stays_at_window_bottom_right_when_results_visible(qapp, qtbot, tmp_path):
    window, ctrl = _make_window(tmp_path, qtbot)
    try:
        window._on_toast("info", "折叠状态消息")
        qapp.processEvents()
        collapsed_y = window.toast_widget.y()
        expected_y = window.height() - window.toast_widget.height() - 42
        assert collapsed_y == expected_y

        window.toast_widget.clear()
        window.action_results.trigger()
        qapp.processEvents()
        assert not window.bottom_tool_window.is_collapsed()
        window._on_toast("info", "结果栏展开时的消息")
        qapp.processEvents()
        expanded_y = window.toast_widget.y()
        assert expanded_y == collapsed_y == expected_y
        assert window.toast_widget.x() + window.toast_widget.width() <= window.width() - 10
    finally:
        ctrl.shutdown()
        window.close()
