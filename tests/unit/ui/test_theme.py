"""Theme switching updates every widget, including stylesheet descendants."""

from __future__ import annotations

from collections import Counter

from PySide6.QtGui import QIcon, QPalette
from PySide6.QtWidgets import QLabel

from qtracker.core.config import AppSettings
from qtracker.ui.controllers import DocumentController
from qtracker.ui.main_window import MainWindow
from qtracker.ui.theme import apply_theme


def _colors(widget):
    palette = widget.palette()
    return (
        palette.color(QPalette.ColorRole.Window).name(),
        palette.color(QPalette.ColorRole.WindowText).name(),
    )


def _dominant_rgb(image):
    counts = Counter()
    for y in range(image.height()):
        for x in range(image.width()):
            color = image.pixelColor(x, y)
            if color.alpha() == 255:
                counts[(color.red(), color.green(), color.blue())] += 1
    return counts.most_common(1)[0][0]


def test_theme_toggle_updates_stylesheet_descendants(qapp, qtbot, tmp_path):
    apply_theme(qapp, "light")
    ctrl = DocumentController(
        app_settings=AppSettings(theme="light", auto_analyze_on_open=False, auto_preview=False),
        app_settings_path=tmp_path / "settings.json",
        autosave_dir=tmp_path / "autosave",
        presets_dir=tmp_path / "presets",
    )
    window = MainWindow(ctrl)
    qtbot.addWidget(window)
    try:
        window.show()
        qapp.processEvents()
        title = next(
            label for label in window.welcome_page.findChildren(QLabel) if label.text() == "QTracker"
        )
        targets = (
            window.particle_list,
            window.left_window,
            window.parameter_panel,
            window.right_window,
            window.bottom_tool_window,
            window.tool_status_label,
            title,
        )
        light = ("#f5f5f7", "#18181b")
        dark = ("#252528", "#ebebee")
        assert all(_colors(widget) == light for widget in targets)

        apply_theme(qapp, "dark")
        qapp.processEvents()
        assert all(_colors(widget) == dark for widget in targets)

        apply_theme(qapp, "light")
        qapp.processEvents()
        assert all(_colors(widget) == light for widget in targets)

        # Placeholder text follows the palette instead of staying black.
        placeholder_role = QPalette.ColorRole.PlaceholderText
        filter_edit = window.particle_list.filter_edit
        assert filter_edit.palette().color(placeholder_role).lightness() < 170

        # Line icons tint with the active theme at paint time.
        icon = window.action_undo.icon()
        assert _dominant_rgb(icon.pixmap(32, 32, QIcon.Mode.Normal).toImage()) == (24, 24, 27)
        apply_theme(qapp, "dark")
        qapp.processEvents()
        assert _dominant_rgb(icon.pixmap(32, 32, QIcon.Mode.Normal).toImage()) == (235, 235, 238)
        assert filter_edit.palette().color(placeholder_role).lightness() > 120
        assert _colors(title) == dark
    finally:
        ctrl.shutdown()
        window.close()
        apply_theme(qapp, "light")
