"""Tests for upright vertical side tool window strip buttons."""

from __future__ import annotations

from qtracker.ui.widgets.tool_window import ToolWindowStripButton


def test_strip_button_renders_text_upright_top_to_bottom(qapp, qtbot):
    button = ToolWindowStripButton("粒子列表", side="left")
    button.resize(26, 160)
    qtbot.addWidget(button)
    button.show()
    qtbot.waitExposed(button)
    qapp.processEvents()
    image = button.grab().toImage()
    dark = []
    for y in range(image.height()):
        for x in range(image.width()):
            color = image.pixelColor(x, y)
            if color.red() < 100 and color.green() < 100 and color.blue() < 100:
                dark.append((x, y))
    assert dark
    xs = [point[0] for point in dark]
    ys = [point[1] for point in dark]
    span_x = max(xs) - min(xs) + 1
    span_y = max(ys) - min(ys) + 1
    # Vertical CJK text stack should be much taller than wide, never rotated sideways.
    assert span_y > span_x * 2
