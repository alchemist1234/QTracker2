"""Menu organization, message/result icons and About dialog layout tests."""

from __future__ import annotations

from PySide6.QtWidgets import QDialogButtonBox, QLabel, QPushButton

from qtracker.core.config import AppSettings
from qtracker.ui.controllers import DocumentController
from qtracker.ui.dialogs.about_dialog import AboutDialog
from qtracker.ui.main_window import MainWindow


def test_operations_menu_merges_analysis_and_results(qapp, qtbot, tmp_path):
    ctrl = DocumentController(
        app_settings=AppSettings(auto_analyze_on_open=False, auto_preview=False),
        app_settings_path=tmp_path / "settings.json",
        autosave_dir=tmp_path / "autosave",
        presets_dir=tmp_path / "presets",
    )
    window = MainWindow(ctrl)
    qtbot.addWidget(window)
    try:
        titles = [action.text() for action in window.menuBar().actions()]
        assert "操作" in titles
        assert "分析" not in titles
        assert "结果" not in titles
        operations = window.menu_operations
        assert [act.text() for act in operations.actions()] == ["开始分析", "取消分析", "导出…"]
        assert operations.actions()[0] is window.action_analyze
        assert operations.actions()[1] is window.action_cancel_analysis
        assert operations.actions()[2] is window.action_export
    finally:
        ctrl.shutdown()
        window.close()


def test_view_menu_result_and_messages_icons_match_size(qapp, qtbot, tmp_path):
    ctrl = DocumentController(
        app_settings=AppSettings(auto_analyze_on_open=False, auto_preview=False),
        app_settings_path=tmp_path / "settings.json",
        autosave_dir=tmp_path / "autosave",
        presets_dir=tmp_path / "presets",
    )
    window = MainWindow(ctrl)
    qtbot.addWidget(window)
    try:
        assert not window.action_messages.icon().isNull()
        assert not window.action_results.icon().isNull()
        assert (
            window.action_messages.icon().pixmap(24, 24).toImage()
            != window.action_results.icon().pixmap(24, 24).toImage()
        )
        # The result glyph should fill a similar proportion of its canvas as
        # other menu icons (previously its artwork was too small).
        from PySide6.QtGui import QImage

        def glyph_ratio(name: str) -> float:
            image = QImage(f":/icon/{name}")
            xs, ys = [], []
            for y in range(image.height()):
                for x in range(image.width()):
                    if image.pixelColor(x, y).alpha() > 10:
                        xs.append(x)
                        ys.append(y)
            assert xs and ys
            span = max(max(xs) - min(xs) + 1, max(ys) - min(ys) + 1)
            return span / max(1, max(image.width(), image.height()))

        assert glyph_ratio("result") >= 0.8
        assert abs(glyph_ratio("result") - glyph_ratio("preset_delete")) <= 0.08
    finally:
        ctrl.shutdown()
        window.close()


def test_about_dialog_has_fixed_size_compact_buttons_and_no_paths(qapp, qtbot):
    dialog = AboutDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    qapp.processEvents()
    assert dialog.minimumSize() == dialog.maximumSize()
    assert not hasattr(dialog, "log_dir_label")
    assert not hasattr(dialog, "notice_path_label")
    assert not dialog.findChildren(QDialogButtonBox)
    label_texts = [label.text() for label in dialog.findChildren(QLabel)]
    assert not any("日志目录" in text for text in label_texts)
    assert not any(("第三方许可与声明" in text and ("\\" in text or ":/" in text)) for text in label_texts)
    buttons = [
        dialog.open_log_button,
        dialog.user_guide_button,
        dialog.third_party_button,
    ]
    assert all(isinstance(button, QPushButton) for button in buttons)
    widths = {button.width() for button in buttons}
    assert len(widths) == 1
    ys = {button.geometry().center().y() for button in buttons}
    assert max(ys) - min(ys) <= 2
    # Fixed width (min == max) and buttons fit inside the fixed dialog.
    for button in buttons:
        assert button.minimumWidth() == button.maximumWidth()
        assert dialog.rect().contains(button.geometry())
    # Paths are not shown anywhere in visible labels.
    assert all("QTracker\\QT" not in text for text in label_texts)


def test_home_page_disables_results_tasks_and_messages(qapp, qtbot, tmp_path):
    from tests.fixtures.video_factory import make_video

    ctrl = DocumentController(
        app_settings=AppSettings(auto_analyze_on_open=False, auto_preview=False),
        app_settings_path=tmp_path / "settings.json",
        autosave_dir=tmp_path / "autosave",
        presets_dir=tmp_path / "presets",
    )
    window = MainWindow(ctrl)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    try:
        for action in (window.action_results, window.action_tasks, window.action_messages):
            assert not action.isEnabled(), action.text()
        video = make_video(tmp_path / "v.avi", width=160, height=120, frame_count=3, fps=10, pattern="blobs")
        ready = []
        ctrl.sig_frame_ready.connect(lambda i, g, a: ready.append(i))
        assert window.open_path(video) is True
        qtbot.waitUntil(lambda: ctrl.meta_ready and 0 in ready, timeout=5000)
        qapp.processEvents()
        for action in (window.action_results, window.action_tasks, window.action_messages):
            assert action.isEnabled(), action.text()
    finally:
        ctrl._ask_save_changes = lambda: "discard"
        ctrl.shutdown()
        window.close()


def test_disabled_menu_text_uses_gray_palette(qapp):
    from qtracker.ui.theme import apply_theme

    for mode in ("light", "dark"):
        apply_theme(qapp, mode)
        palette = qapp.palette()
        for role in (
            palette.ColorRole.WindowText,
            palette.ColorRole.Text,
            palette.ColorRole.ButtonText,
        ):
            active = palette.color(palette.ColorGroup.Active, role)
            disabled = palette.color(palette.ColorGroup.Disabled, role)
            assert disabled != active
            # Disabled text is neutral gray, not the high-contrast active color.
            assert (
                max(disabled.red(), disabled.green(), disabled.blue())
                - min(disabled.red(), disabled.green(), disabled.blue())
                <= 20
            )
