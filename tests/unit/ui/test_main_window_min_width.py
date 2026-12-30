"""Tests for reduced minimum window width."""

from __future__ import annotations

from qtracker.core.config import AppSettings
from qtracker.ui.controllers import DocumentController
from qtracker.ui.main_window import MainWindow
from tests.fixtures.video_factory import make_video


def test_main_window_minimum_width_fits_compact_screen(qapp, qtbot, tmp_path):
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

        minimum = window.minimumSizeHint()
        assert minimum.width() <= 880
        window.resize(minimum.width(), 700)
        qapp.processEvents()
        assert window.width() == minimum.width()
        sizes = window.splitter.sizes()
        assert all(size > 0 for size in sizes)
        assert sizes[0] >= 150 and sizes[1] >= 300 and sizes[2] >= 240
        # Sidebar content must not overflow horizontally at minimum window width.
        panel = window.parameter_panel
        assert panel._simple_scroll.horizontalScrollBar().maximum() == 0
        assert window.canvas.width() >= 120

        # Drag-expanding the sidebar is capped at its maximum width.
        from PySide6.QtCore import QPoint
        from PySide6.QtCore import Qt as QtCore
        from PySide6.QtTest import QTest

        assert panel.maximumWidth() == 360
        window.resize(1300, 720)
        qapp.processEvents()
        handle = window.splitter.handle(2)
        center = handle.rect().center()
        QTest.mousePress(handle, QtCore.MouseButton.LeftButton, QtCore.KeyboardModifier.NoModifier, center)
        QTest.mouseMove(handle, QPoint(-500, center.y()))
        QTest.mouseRelease(
            handle, QtCore.MouseButton.LeftButton, QtCore.KeyboardModifier.NoModifier, QPoint(-500, center.y())
        )
        qapp.processEvents()
        assert panel.width() <= 360
        assert panel.width() >= 240
        assert window.right_window.geometry().right() + 1 == window.splitter.width()
    finally:
        ctrl._ask_save_changes = lambda: "discard"
        ctrl.shutdown()
        window.close()
