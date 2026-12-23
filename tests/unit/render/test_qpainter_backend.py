import ast
import threading
from pathlib import Path

import numpy as np
import pytest

from qtracker.core.models import ROI
from qtracker.core.params import DisplaySettings
from qtracker.core.render import (
    DisplayList,
    DrawLabel,
    DrawLine,
    DrawPoint,
    DrawPolyline,
    DrawRect,
    DrawScaleBar,
)
from qtracker.render import (
    ResolvedFonts,
    paint_display_list,
    render_offscreen,
    resolve_fonts,
    resolve_fonts_for_display_list,
    resolve_ui_font,
)


def _dl(primitives, w=40, h=30):
    return DisplayList(frame_index=0, image_width=w, image_height=h, primitives=tuple(primitives), build_revision=0)


def _bg(w=40, h=30, color=(0, 0, 0)):
    image = np.zeros((h, w, 3), dtype=np.uint8)
    image[:, :] = color
    return image


def test_render_empty_display_list_equals_background(qapp):
    bg = _bg(40, 30, (10, 20, 30))
    dl = _dl([])
    out = render_offscreen(bg, dl)
    assert out.shape == bg.shape and out.dtype == np.uint8
    assert np.array_equal(out, bg)
    out_none = render_offscreen(bg, None)
    assert np.array_equal(out_none, bg)


def test_render_point_polyline_labels_and_out_of_bounds(qapp):
    bg = _bg(40, 30)
    dl = _dl(
        [
            DrawPoint(10, 10, 3, "#FF0000", None, 0.0, 1),
            DrawPolyline(((5, 20), (15, 20), (25, 20)), ("#00FF00", "#0000FF"), None, 2.0, 2),
            DrawLine(2, 2, 38, 2, "#FFFF00", 1.0),
            DrawRect(30, 4, 6, 6, "#00FFFF", None, 1.0, True),
        ]
    )
    out = render_offscreen(bg, dl)
    assert tuple(out[10, 10]) == (255, 0, 0)
    assert tuple(out[0, 0]) == (0, 0, 0)
    assert tuple(out[20, 10])[1] == 255  # first green segment midpoint (x5..15)
    assert tuple(out[20, 20])[2] == 255  # second blue segment midpoint (x15..25)
    assert out[2, 20][0] > 100 and out[2, 20][1] > 100 and out[2, 20][2] == 0
    # out-of-bounds point must not crash and leaves background unchanged
    dl_out = _dl([DrawPoint(100, 100, 4, "#FFFFFF", None, 0.0, 1)])
    out2 = render_offscreen(bg, dl_out)
    assert np.array_equal(out2, bg)


def test_render_labels_and_scale_bar_smoke(qapp):
    bg = _bg(80, 50)
    dl = _dl(
        [
            DrawLabel(10, 10, "HELLO", "", 12, "#FFFFFF", "left_top"),
            DrawLabel(78, 48, "12", "", 10, "#FF0000", "right_bottom"),
            DrawScaleBar(4, 40, 20, 3, "#00FF00", "10 µm", "", 9),
        ],
        w=80,
        h=50,
    )
    out = render_offscreen(bg, dl)
    assert np.any(out != 0)  # something was drawn
    # scale bar filled rectangle pixels are green
    assert tuple(out[41, 10]) == (0, 255, 0)
    # right-bottom anchored label must remain inside image bounds (non-black pixels near bottom-right)
    region = out[35:50, 55:80]
    assert np.any(region[:, :, 0] > 100)
    # labels are clamped inside bounds even with negative origin
    dl_neg = _dl([DrawLabel(-50, -50, "X", "", 12, "#FFFFFF", "left_top")], w=80, h=50)
    out_neg = render_offscreen(_bg(80, 50), dl_neg)
    assert np.any(out_neg != 0)


def test_render_offscreen_crop_and_scale_alignment(qapp):
    # 20x20 image: quadrants colors
    bg = np.zeros((20, 20, 3), dtype=np.uint8)
    bg[0:10, 0:10] = (255, 0, 0)
    bg[0:10, 10:20] = (0, 255, 0)
    bg[10:20, 0:10] = (0, 0, 255)
    bg[10:20, 10:20] = (255, 255, 0)
    crop = ROI(10, 0, 10, 10)  # top-right green quadrant
    dl = _dl([], w=20, h=20)
    out = render_offscreen(bg, dl, crop=crop)
    assert out.shape == (10, 10, 3)
    assert np.all(out == np.array([0, 255, 0], dtype=np.uint8))

    # scale crop 10x10 -> 5x5
    out_small = render_offscreen(bg, dl, crop=crop, output_size=(5, 5))
    assert out_small.shape == (5, 5, 3)
    assert np.all(out_small == np.array([0, 255, 0], dtype=np.uint8))

    # Checkerboard 4x4 crop 1..3 scaled to 4x4 -> each source pixel becomes 2x2 block
    board = np.zeros((4, 4, 3), dtype=np.uint8)
    for y in range(4):
        for x in range(4):
            board[y, x] = (x * 50, y * 50, 10)
    crop2 = ROI(1, 1, 2, 2)
    out_board = render_offscreen(board, _dl([], w=4, h=4), crop=crop2, output_size=(4, 4))
    # top-left 2x2 block from source (1,1) = (50,50,10)
    assert np.all(out_board[0:2, 0:2] == np.array([50, 50, 10], dtype=np.uint8))
    # bottom-right block from source (2,2) = (100,100,10)
    assert np.all(out_board[2:4, 2:4] == np.array([100, 100, 10], dtype=np.uint8))

    # Overlay point mapping under crop+scale
    dl_point = _dl([DrawPoint(10.5, 0.5, 1.0, "#FF00FF", None, 0.0, 1)], w=20, h=20)
    out_point = render_offscreen(bg, dl_point, crop=crop, output_size=(20, 20))
    # source (10,0.5) -> output ((10-10)*2, 0.5*2) = (1,1)
    assert tuple(out_point[1, 1]) == (255, 0, 255)

    with pytest.raises(ValueError):
        render_offscreen(bg, dl, crop=ROI(15, 15, 10, 10))
    with pytest.raises(ValueError):
        render_offscreen(bg.astype(np.float32), dl)
    with pytest.raises(ValueError):
        render_offscreen("bad", dl)  # type: ignore[arg-type]


def test_paint_display_list_on_existing_qimage(qapp):
    from PySide6.QtGui import QImage, QPainter, QColor

    image = QImage(20, 20, QImage.Format.Format_RGB888)
    image.fill(QColor(0, 0, 0))
    painter = QPainter(image)
    try:
        paint_display_list(
            painter,
            _dl([DrawPoint(10, 10, 2, "#00FF00", None, 0.0, 1)], w=20, h=20),
            clip=None,
        )
    finally:
        painter.end()
    assert image.pixelColor(10, 10).green() == 255
    assert image.pixelColor(0, 0).red() == 0


def test_font_resolution_helpers(qapp):
    font = resolve_ui_font("")
    assert font.family()
    resolved = resolve_fonts(DisplaySettings(mark_font="", frame_label_font=""))
    assert resolved.family_for("mark", "")
    dl = _dl([DrawLabel(1, 1, "1", "", 10, "#FFFFFF")], w=20, h=20)
    resolved2 = resolve_fonts_for_display_list(dl)
    assert resolved2.font("label", "", 10).family()
    assert isinstance(resolved, ResolvedFonts)


def test_backend_does_not_import_qt_widgets():
    path = Path(__file__).resolve().parents[3] / "qtracker" / "render" / "qpainter_backend.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("PySide6.QtWidgets"), node.module
        elif isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("PySide6.QtWidgets"), alias.name


def test_offscreen_render_in_worker_thread(qapp):
    bg = _bg(40, 30, (5, 5, 5))
    dl = _dl([DrawPoint(10, 10, 3, "#FF0000", None, 0.0, 1)])
    expected = render_offscreen(bg, dl)
    result = {}

    def worker():
        try:
            result["image"] = render_offscreen(bg, dl)
        except Exception as exc:  # pragma: no cover
            result["error"] = exc

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join(timeout=10)
    assert "error" not in result, result.get("error")
    assert np.array_equal(result["image"], expected)


def test_selected_point_has_highlight_ring_and_halo(qapp):
    bg = _bg(40, 30)
    unselected = render_offscreen(
        bg, _dl([DrawPoint(20, 15, 3, "#FF0000", None, 0.0, 1, selected=False)])
    )
    selected = render_offscreen(
        bg, _dl([DrawPoint(20, 15, 3, "#FF0000", None, 0.0, 1, selected=True)])
    )
    assert not np.array_equal(selected, unselected)
    # Outside the particle radius but inside the halo/selection ring.
    assert np.any(selected[15, 24:28] != 0)
    assert np.all(unselected[15, 24:28] == 0)
    # Selection highlight uses a bright ring color visible on light and dark scenes.
    ring = selected[15, 24:28]
    assert np.any(ring[:, 2] > 100)
