"""Tests for compact responsive display settings panel."""

from __future__ import annotations

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QListWidget, QScrollArea

import resources_rc  # noqa: F401

from qtracker.ui.panels.display_panel import DisplayPanel
from qtracker.ui.widgets.color_list_editor import ColorListEditor


def _switch_rows(panel: DisplayPanel) -> list[list[str]]:
    rows: dict[int, list[str]] = {}
    for checkbox in (
        panel.show_particles_check,
        panel.show_marks_check,
        panel.show_trajectories_check,
        panel.show_frame_label_check,
        panel.show_scale_bar_check,
    ):
        y = checkbox.geometry().center().y()
        rows.setdefault(y, []).append(checkbox.text())
    return [rows[y] for y in sorted(rows)]


def test_display_switches_reflow_with_panel_width(qapp, qtbot):
    panel = DisplayPanel()
    qtbot.addWidget(panel)
    panel.resize(240, 700)
    panel.show()
    qtbot.waitExposed(panel)
    qapp.processEvents()
    narrow_rows = _switch_rows(panel)
    assert len(narrow_rows) >= 2
    assert max(len(row) for row in narrow_rows) >= 2

    panel.resize(360, 700)
    qapp.processEvents()
    wide_rows = _switch_rows(panel)
    assert len(wide_rows) < len(narrow_rows)
    assert max(len(row) for row in wide_rows) >= 3


def test_display_color_editors_are_compact_and_no_overflow(qapp, qtbot):
    panel = DisplayPanel()
    qtbot.addWidget(panel)
    panel.resize(240, 700)
    panel.show()
    qtbot.waitExposed(panel)
    qapp.processEvents()
    assert not panel.findChildren(QListWidget)
    for editor in (
        panel.particle_colors_editor,
        panel.mark_colors_editor,
        panel.trajectory_colors_editor,
        panel.frame_label_colors_editor,
        panel.scale_bar_color_editor,
    ):
        assert editor.height() <= 48
        assert not editor.findChildren(QListWidget)
    assert len(panel.scale_bar_color_editor._buttons) == 1
    assert not panel.scale_bar_color_editor._add_button.isVisible()
    scroll = panel.findChild(QScrollArea)
    assert scroll.horizontalScrollBar().maximum() == 0
    assert panel.minimumSizeHint().width() <= 240


def test_color_list_editor_edit_add_move_and_remove(qapp, qtbot, monkeypatch):
    from qtracker.ui.widgets import color_list_editor as module

    editor = ColorListEditor(["#FF0000", "#00FF00"], minimum=1)
    qtbot.addWidget(editor)
    editor.show()
    qtbot.waitExposed(editor)
    emitted = []
    editor.changed.connect(emitted.append)
    colors = iter([QColor("#0000FF"), QColor("#FFFF00")])
    monkeypatch.setattr(module.QColorDialog, "getColor", staticmethod(lambda *a, **k: next(colors)))
    assert len(editor._buttons) == 2
    editor._buttons[0].click()
    assert editor.colors() == ["#0000FF", "#00FF00"]
    assert emitted[-1] == ["#0000FF", "#00FF00"]
    editor._add_button.click()
    assert editor.colors() == ["#0000FF", "#00FF00", "#FFFF00"]
    editor._drop_at(2, 1)
    assert editor.colors() == ["#0000FF", "#FFFF00", "#00FF00"]
    editor._remove_at(1)
    assert editor.colors() == ["#0000FF", "#00FF00"]
    editor._remove_at(0)
    assert editor.colors() == ["#00FF00"]


def test_color_list_editor_respects_maximum(qapp, qtbot, monkeypatch):
    from qtracker.ui.widgets import color_list_editor as module

    editor = ColorListEditor(["#FF0000"], maximum=1)
    qtbot.addWidget(editor)
    editor.show()
    qtbot.waitExposed(editor)
    assert len(editor._buttons) == 1
    assert not editor._add_button.isVisible()
    monkeypatch.setattr(
        module.QColorDialog, "getColor", staticmethod(lambda *a, **k: QColor("#00FF00"))
    )
    editor._buttons[0].click()
    assert editor.colors() == ["#00FF00"]
    editor.set_colors(["#111111", "#222222"])
    assert editor.colors() == ["#111111"]


def test_color_changes_keep_scroll_position_at_top(qapp, qtbot, monkeypatch):
    from PySide6.QtGui import QColor

    from qtracker.ui.widgets import color_list_editor as module

    panel = DisplayPanel()
    panel.resize(280, 400)
    panel.sig_display_changed.connect(panel.set_display)
    qtbot.addWidget(panel)
    panel.show()
    qtbot.waitExposed(panel)
    qapp.processEvents()
    scroll = panel.findChild(QScrollArea)
    bar = scroll.verticalScrollBar()
    assert bar.maximum() > 0

    editor = panel.frame_label_colors_editor
    editor.set_colors(["#00FF00", "#FF0000", "#0000FF"])
    qapp.processEvents()
    bar.setValue(0)
    qapp.processEvents()
    assert bar.value() == 0

    colors = iter([QColor("#112233"), QColor("#445566")])
    monkeypatch.setattr(
        module.QColorDialog, "getColor", staticmethod(lambda *a, **k: next(colors))
    )
    editor._buttons[1].setFocus()
    qapp.processEvents()
    editor._buttons[1].click()
    qapp.processEvents()
    assert bar.value() == 0

    editor._drop_at(2, 1)
    qapp.processEvents()
    assert bar.value() == 0

    editor._remove_at(0)
    qapp.processEvents()
    assert bar.value() == 0

    bar.setValue(0)
    editor._add_button.click()
    qapp.processEvents()
    assert bar.value() == 0


def test_unchanged_colors_do_not_rebuild_swatches(qapp, qtbot):
    editor = ColorListEditor(["#FF0000", "#00FF00"])
    qtbot.addWidget(editor)
    editor.show()
    qtbot.waitExposed(editor)
    first = list(editor._buttons)
    editor.set_colors(["#FF0000", "#00FF00"])
    assert editor._buttons == first


def test_color_list_editor_drag_reorder(qapp, qtbot):
    editor = ColorListEditor(["#FF0000", "#00FF00", "#0000FF"])
    qtbot.addWidget(editor)
    editor.show()
    qtbot.waitExposed(editor)
    assert all(button.acceptDrops() for button in editor._buttons)
    editor._drop_at(0, 2)
    assert editor.colors() == ["#00FF00", "#0000FF", "#FF0000"]
    editor._drop_at(2, 0)
    assert editor.colors() == ["#FF0000", "#00FF00", "#0000FF"]
    emitted = []
    editor.changed.connect(emitted.append)
    editor._drop_at(1, 1)
    assert emitted == []


def test_add_color_uses_random_distinct_suggestion(qapp, qtbot, monkeypatch):
    from qtracker.ui.widgets import color_list_editor as module

    editor = ColorListEditor(["#00FF00", "#FF0000"])
    qtbot.addWidget(editor)
    editor.show()
    qtbot.waitExposed(editor)
    captured = []
    monkeypatch.setattr(
        module, "suggest_distinct_color", lambda *a, **k: QColor("#112233")
    )

    def choose(initial, *args, **kwargs):
        captured.append(initial)
        return QColor("#123456")

    monkeypatch.setattr(module.QColorDialog, "getColor", staticmethod(choose))
    editor._add_button.click()
    assert captured[0].name().upper() == "#112233"
    assert editor.colors()[-1] == "#123456"


def test_suggest_distinct_color_contrast_and_distance():
    import random

    from PySide6.QtGui import QColor

    from qtracker.ui.widgets.color_list_editor import (
        _contrast_ratio,
        _delta_e,
        suggest_distinct_color,
    )

    backgrounds = [QColor("#F5F5F7"), QColor("#252528")]
    existing = ["#00FF00", "#FF0000", "#0000FF"]
    for bg in backgrounds:
        for seed in range(12):
            color = suggest_distinct_color(existing, bg, rng=random.Random(seed))
            assert _contrast_ratio(color, bg) >= 3.0
            assert color.name().upper() not in {c.upper() for c in existing}
            distances = [_delta_e(QColor(c), color) for c in existing]
            assert min(distances) > 30.0


def test_color_swatch_flat_style_matches_across_colors(qapp, qtbot):
    editor = ColorListEditor(["#FF0000", "#00FF00", "#0000FF"])
    qtbot.addWidget(editor)
    editor.show()
    qtbot.waitExposed(editor)
    images = [button.grab().toImage() for button in editor._buttons]
    for image in images[1:]:
        assert [
            (x, y)
            for y in range(image.height())
            for x in range(image.width())
            if image.pixelColor(x, y).alpha() > 0
        ] == [
            (x, y)
            for y in range(images[0].height())
            for x in range(images[0].width())
            if images[0].pixelColor(x, y).alpha() > 0
        ]
    # Border colors are derived from each fill color instead of a gray shadow.
    red_border = images[0].pixelColor(11, 2)
    green_border = images[1].pixelColor(11, 2)
    blue_border = images[2].pixelColor(11, 2)
    assert red_border.red() > red_border.green()
    assert green_border.green() > green_border.red()
    assert blue_border.blue() > blue_border.red()


def test_color_drag_is_scoped_to_same_editor(qapp, qtbot):
    from PySide6.QtCore import QMimeData

    from qtracker.ui.widgets.color_list_editor import COLOR_INDEX_MIME

    first = ColorListEditor(["#FF0000", "#00FF00", "#0000FF"])
    second = ColorListEditor(["#111111", "#222222"])
    qtbot.addWidget(first)
    qtbot.addWidget(second)
    first.show()
    second.show()
    qtbot.waitExposed(first)
    qtbot.waitExposed(second)
    mime = QMimeData()
    mime.setData(COLOR_INDEX_MIME, first._encode_drag_payload(2))
    assert second._handle_drop_data(mime, 0) is False
    assert first.colors() == ["#FF0000", "#00FF00", "#0000FF"]
    assert second.colors() == ["#111111", "#222222"]
    assert first._handle_drop_data(mime, 0) is True
    assert first.colors() == ["#0000FF", "#FF0000", "#00FF00"]
    assert second.colors() == ["#111111", "#222222"]


def test_color_drag_reorder_animates_swatches(qapp, qtbot):
    editor = ColorListEditor(["#FF0000", "#00FF00", "#0000FF"])
    editor.resize(160, 22)
    qtbot.addWidget(editor)
    editor.show()
    qtbot.waitExposed(editor)
    qapp.processEvents()
    editor._drop_at(2, 0)
    assert editor.colors() == ["#0000FF", "#FF0000", "#00FF00"]
    animations = editor._reorder_animations
    assert len(animations) >= 2
    assert all(animation.duration() == 200 for animation in animations)
    assert any(
        animation.startValue() != animation.endValue() for animation in animations
    )
    from PySide6.QtCore import QAbstractAnimation

    qtbot.waitUntil(
        lambda: all(
            animation.state() == QAbstractAnimation.State.Stopped
            for animation in animations
        ),
        timeout=1500,
    )
    assert [button.pos().x() for button in editor._buttons] == [0, 26, 52]


def test_trajectory_speed_limits_share_one_row(qapp, qtbot):
    panel = DisplayPanel()
    qtbot.addWidget(panel)
    panel.resize(280, 760)
    panel.show()
    qtbot.waitExposed(panel)
    qapp.processEvents()
    for width in (240, 280, 360):
        panel.resize(width, 760)
        qapp.processEvents()
        low = panel.min_speed_spin.geometry()
        high = panel.max_speed_spin.geometry()
        unit = panel.speed_unit_label.geometry()
        assert abs(low.center().y() - high.center().y()) <= 2
        assert abs(low.center().y() - unit.center().y()) <= 2
        assert panel.findChild(QScrollArea).horizontalScrollBar().maximum() == 0


def test_drag_color_onto_delete_button_removes_it(qapp, qtbot):
    from PySide6.QtCore import QMimeData

    from qtracker.ui.widgets.color_list_editor import COLOR_INDEX_MIME

    editor = ColorListEditor(["#FF0000", "#00FF00", "#0000FF"])
    qtbot.addWidget(editor)
    editor.show()
    qtbot.waitExposed(editor)
    editor._begin_color_drag()
    assert editor._add_button.text() == "×"
    assert editor._add_button.isEnabled()
    assert editor._add_button.isVisible()
    assert "#d1242f" in editor._add_button.styleSheet()
    mime = QMimeData()
    mime.setData(COLOR_INDEX_MIME, editor._encode_drag_payload(1))
    assert editor._handle_delete_drop(mime) is True
    assert editor.colors() == ["#FF0000", "#0000FF"]
    editor._end_color_drag()
    assert editor._add_button.text() == "+"
    assert editor._add_button.isEnabled()
    assert editor._add_button.styleSheet() == ""
    assert editor._add_button.toolTip() == "添加颜色"


def test_single_color_delete_target_is_disabled(qapp, qtbot):
    from PySide6.QtCore import QMimeData

    from qtracker.ui.widgets.color_list_editor import COLOR_INDEX_MIME

    editor = ColorListEditor(["#FF0000"])
    qtbot.addWidget(editor)
    editor.show()
    qtbot.waitExposed(editor)
    editor._begin_color_drag()
    assert editor._add_button.text() == "×"
    assert editor._add_button.isVisible()
    assert not editor._add_button.isEnabled()
    assert "#c9c9d0" in editor._add_button.styleSheet()
    mime = QMimeData()
    mime.setData(COLOR_INDEX_MIME, editor._encode_drag_payload(0))
    assert editor._handle_delete_drop(mime) is False
    assert editor.colors() == ["#FF0000"]
    editor._end_color_drag()
    assert editor._add_button.text() == "+"
    assert editor._add_button.isEnabled()


def test_drag_delete_rejects_other_editor_payload(qapp, qtbot):
    from PySide6.QtCore import QMimeData

    from qtracker.ui.widgets.color_list_editor import COLOR_INDEX_MIME

    first = ColorListEditor(["#FF0000", "#00FF00"])
    second = ColorListEditor(["#0000FF", "#FFFF00"])
    qtbot.addWidget(first)
    qtbot.addWidget(second)
    first.show()
    second.show()
    qtbot.waitExposed(first)
    qtbot.waitExposed(second)
    first._begin_color_drag()
    mime = QMimeData()
    mime.setData(COLOR_INDEX_MIME, second._encode_drag_payload(0))
    assert first._handle_delete_drop(mime) is False
    assert first.colors() == ["#FF0000", "#00FF00"]
    assert second.colors() == ["#0000FF", "#FFFF00"]
    first._end_color_drag()
