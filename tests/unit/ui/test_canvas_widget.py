import numpy as np
import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QMouseEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from qtracker.core.models import ROI
from qtracker.core.render import DisplayList, DrawLabel, DrawPoint, DrawPolyline
from qtracker.ui.canvas import CanvasTool, CanvasWidget, ViewTransform


def _image(w=200, h=100, color=(20, 40, 60)):
    array = np.zeros((h, w, 3), dtype=np.uint8)
    array[:, :] = color
    return array


def _make_widget(qtbot, w=200, h=100, zoom_one=True):
    widget = CanvasWidget()
    qtbot.addWidget(widget)
    widget.resize(400, 300)
    widget.set_frame_size(w, h)
    widget.set_image(_image(w, h), frame_index=0)
    widget.fit_to_window()
    widget.show()
    qtbot.waitExposed(widget)
    if zoom_one:
        _one_to_one(widget)
    return widget


def _one_to_one(widget):
    widget._scale = 1.0
    widget._offset = QPointF(0.0, 0.0)
    widget._fit_mode = False
    widget.update()


def _display_list(w=200, h=100, points=None, extra=()):
    primitives = []
    for tid, x, y in points or []:
        primitives.append(DrawPoint(x, y, 4.0, "#FF0000", None, 0.0, tid))
    primitives.extend(extra)
    return DisplayList(
        frame_index=0,
        image_width=w,
        image_height=h,
        primitives=tuple(primitives),
        build_revision=1,
    )


def test_fit_to_window_roundtrip_and_zoom_anchor(qtbot):
    widget = CanvasWidget()
    qtbot.addWidget(widget)
    widget.resize(400, 300)
    widget.set_frame_size(200, 100)
    widget.fit_to_window()
    widget.show()
    QApplication.processEvents()
    scale = widget.current_scale()
    assert scale == pytest.approx(min(400 / 200, 300 / 100) * 0.98)
    tl = widget.image_to_view(QPointF(0, 0))
    br = widget.image_to_view(QPointF(200, 100))
    assert tl.x() >= 0 and tl.y() >= 0
    assert br.x() <= 400 and br.y() <= 300
    for point in (QPointF(0, 0), QPointF(123.4, 56.7), QPointF(200, 100)):
        back = widget.view_to_image(widget.image_to_view(point))
        assert back.x() == pytest.approx(point.x())
        assert back.y() == pytest.approx(point.y())
    # round trip via pure transform as well
    t = widget.view_transform()
    assert isinstance(t, ViewTransform)
    assert t.to_image(*t.to_view(12.0, 34.0)) == pytest.approx((12.0, 34.0))

    anchor = QPointF(150.0, 120.0)
    anchor_image_before = widget.view_to_image(anchor)
    widget.zoom_by(1.5, anchor)
    anchor_after = widget.image_to_view(anchor_image_before)
    assert anchor_after.x() == pytest.approx(anchor.x(), abs=0.5)
    assert anchor_after.y() == pytest.approx(anchor.y(), abs=0.5)
    assert widget.current_scale() > scale
    assert widget.view_to_image(anchor).x() == pytest.approx(anchor_image_before.x())
    assert widget.view_to_image(anchor).y() == pytest.approx(anchor_image_before.y())

    # wheel event also anchors zoom at cursor
    image_pt = widget.view_to_image(QPointF(100, 80))
    event = QWheelEvent(
        QPointF(100, 80),
        QPointF(100, 80),
        QPoint(0, 0),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(widget, event)
    after = widget.image_to_view(image_pt)
    assert after.x() == pytest.approx(100, abs=0.5)
    assert after.y() == pytest.approx(80, abs=0.5)

    # fit on F key and resize keeps fit mode
    widget.keyPressEvent(
        __import__("PySide6.QtGui", fromlist=["QKeyEvent"]).QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_F, Qt.KeyboardModifier.NoModifier
        )
    )
    assert widget._fit_mode is True
    old_scale = widget.current_scale()
    widget.resize(500, 300)
    QApplication.processEvents()
    assert widget.current_scale() != old_scale


def test_pan_middle_and_space_drag(qtbot):
    widget = _make_widget(qtbot)
    _one_to_one(widget)
    offset0 = QPointF(widget._offset)
    QTest.mousePress(widget, Qt.MouseButton.MiddleButton, Qt.KeyboardModifier.NoModifier, QPoint(100, 100))
    QTest.mouseMove(widget, QPoint(140, 125))
    QTest.mouseRelease(widget, Qt.MouseButton.MiddleButton, Qt.KeyboardModifier.NoModifier, QPoint(140, 125))
    assert widget._offset.x() == pytest.approx(offset0.x() + 40)
    assert widget._offset.y() == pytest.approx(offset0.y() + 25)
    assert widget._fit_mode is False

    # space + left drag pans too
    offset1 = QPointF(widget._offset)
    widget.keyPressEvent(
        __import__("PySide6.QtGui", fromlist=["QKeyEvent"]).QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier
        )
    )
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(50, 50))
    QTest.mouseMove(widget, QPoint(30, 20))
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(30, 20))
    widget.keyReleaseEvent(
        __import__("PySide6.QtGui", fromlist=["QKeyEvent"]).QKeyEvent(
            QEvent.Type.KeyRelease, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier
        )
    )
    assert widget._offset.x() == pytest.approx(offset1.x() - 20)
    assert widget._offset.y() == pytest.approx(offset1.y() - 30)


def test_select_click_multi_and_box(qtbot):
    widget = _make_widget(qtbot)
    _one_to_one(widget)
    widget.set_display_list(_display_list(points=[(1, 50, 50), (2, 100, 50)]))
    selections = []
    widget.sig_selection_changed.connect(selections.append)

    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(50, 50))
    assert widget.selection() == frozenset({1})
    assert selections[-1] == frozenset({1})

    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, QPoint(100, 50))
    assert widget.selection() == frozenset({1, 2})
    # ctrl click toggles off
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, QPoint(100, 50))
    assert widget.selection() == frozenset({1})

    # click empty clears
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(10, 10))
    assert widget.selection() == frozenset()

    # box selection
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(20, 20))
    QTest.mouseMove(widget, QPoint(130, 80))
    assert widget._selection_box is not None
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(130, 80))
    assert widget.selection() == frozenset({1, 2})
    assert widget._selection_box is None

    # additive box selection adds
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(5, 5))
    assert widget.selection() == frozenset()
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(40, 30))
    QTest.mouseMove(widget, QPoint(70, 70))
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(70, 70))
    assert widget.selection() == frozenset({1})
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, QPoint(90, 30))
    QTest.mouseMove(widget, QPoint(130, 70))
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, QPoint(130, 70))
    assert widget.selection() == frozenset({1, 2})


def test_drag_move_and_clamping_and_arrow_nudges(qtbot):
    widget = _make_widget(qtbot)
    _one_to_one(widget)
    widget.set_display_list(_display_list(points=[(1, 50, 50), (2, 100, 50)]))
    moves = []
    widget.sig_move_requested.connect(moves.append)

    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(50, 50))
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(50, 50))
    QTest.mouseMove(widget, QPoint(70, 60))
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(70, 60))
    assert len(moves) == 1
    assert moves[-1] == {1: pytest.approx((20.0, 10.0))}

    # boundary clamp: move point near right/bottom edge far outside
    widget.set_display_list(_display_list(points=[(3, 198, 98)]))
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(198, 98))
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(198, 98))
    QTest.mouseMove(widget, QPoint(350, 250))
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(350, 250))
    assert moves[-1] == {3: pytest.approx((1.0, 1.0))}

    # arrow keys emit 1px and shift 10px
    widget.set_display_list(_display_list(points=[(1, 50, 50)]))
    widget.set_selection({1})
    widget.setFocus()
    QTest.keyClick(widget, Qt.Key.Key_Right)
    assert moves[-1] == {1: (1.0, 0.0)}
    QTest.keyClick(widget, Qt.Key.Key_Up, Qt.KeyboardModifier.ShiftModifier)
    assert moves[-1] == {1: (0.0, -10.0)}
    QTest.keyClick(widget, Qt.Key.Key_Left)
    QTest.keyClick(widget, Qt.Key.Key_Down)
    assert moves[-1] == {1: (0.0, 1.0)}


def test_add_tool_image_coords_and_clamp(qtbot):
    widget = _make_widget(qtbot)
    _one_to_one(widget)
    widget.set_tool(CanvasTool.ADD)
    adds = []
    widget.sig_frame_image_clicked_add.connect(lambda x, y: adds.append((x, y)))
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(70, 30))
    assert adds[-1] == pytest.approx((70.0, 30.0))
    # continues adding without switching tools
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(20, 80))
    assert len(adds) == 2
    # out-of-bounds clamps to image pixel bounds
    press = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(-20, -10),
        QPointF(-20, -10),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    widget.mousePressEvent(press)
    assert adds[-1] == pytest.approx((0.0, 0.0))
    press2 = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(500, 400),
        QPointF(500, 400),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    widget.mousePressEvent(press2)
    assert adds[-1] == pytest.approx((199.0, 99.0))


def test_roi_tool_create_move_resize_clear(qtbot):
    widget = _make_widget(qtbot)
    _one_to_one(widget)
    widget.set_tool(CanvasTool.ROI)
    widget.set_tool_options(roi_kind="export")
    changes = []
    widget.sig_roi_changed.connect(lambda kind, roi, finished: changes.append((kind, roi, finished)))
    # create by dragging
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(20, 20))
    QTest.mouseMove(widget, QPoint(100, 80))
    assert changes and changes[-1][0] == "export" and changes[-1][2] is False
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(100, 80))
    roi = widget.rois()["export"]
    assert roi is not None
    assert (roi.x, roi.y, roi.w, roi.h) == pytest.approx((20, 20, 80, 60), abs=1)
    assert changes[-1][2] is True

    # move interior
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(60, 50))
    QTest.mouseMove(widget, QPoint(70, 55))
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(70, 55))
    moved = widget.rois()["export"]
    assert (moved.x, moved.y) == pytest.approx((30, 25), abs=1)
    assert (moved.w, moved.h) == pytest.approx((80, 60), abs=1)

    # resize via se handle
    br = (moved.x + moved.w, moved.y + moved.h)
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(*br))
    QTest.mouseMove(widget, QPoint(br[0] + 10, br[1] - 5))
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(br[0] + 10, br[1] - 5))
    resized = widget.rois()["export"]
    assert (resized.x + resized.w, resized.y + resized.h) == pytest.approx((br[0] + 10, br[1] - 5), abs=1)
    assert resized.x == pytest.approx(moved.x, abs=1)

    # Esc cancels drag and restores previous ROI
    before = widget.rois()["export"]
    QTest.mousePress(
        widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(before.x + 10, before.y + 10)
    )
    QTest.mouseMove(widget, QPoint(before.x + 40, before.y + 30))
    assert widget.rois()["export"].x != before.x
    widget.keyPressEvent(
        __import__("PySide6.QtGui", fromlist=["QKeyEvent"]).QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier
        )
    )
    assert widget.rois()["export"] == before

    # right-click menu clear ROI
    widget.show_context_menu(QPointF(60, 50))
    menu = widget.context_menu()
    clear_action = next(a for a in menu.actions() if a.text() == "清除 ROI")
    clear_action.trigger()
    assert widget.rois()["export"] is None
    assert changes[-1] == ("export", None, True)

    # Esc without drag also clears ROI
    widget.set_overlay_state(rois={"export": ROI(10, 10, 30, 30)})
    widget.keyPressEvent(
        __import__("PySide6.QtGui", fromlist=["QKeyEvent"]).QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier
        )
    )
    assert widget.rois()["export"] is None
    # right-click clear menu works via context event path too
    widget.set_overlay_state(rois={"export": ROI(10, 10, 30, 30)})
    widget.show_context_menu(QPointF(20, 20))
    next(a for a in widget.context_menu().actions() if a.text() == "清除 ROI").trigger()
    assert widget.rois()["export"] is None


def test_measure_tool_and_escape(qtbot):
    widget = _make_widget(qtbot)
    _one_to_one(widget)
    widget.set_tool(CanvasTool.MEASURE)
    measured = []
    widget.sig_measure_finished.connect(lambda *args: measured.append(args))
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(30, 30))
    QTest.mouseMove(widget, QPoint(100, 50))
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(100, 50))
    assert measured[-1] == pytest.approx((30.0, 30.0, 100.0, 50.0), abs=1)
    assert widget.measure_line() is not None
    # Esc clears line
    widget.keyPressEvent(
        __import__("PySide6.QtGui", fromlist=["QKeyEvent"]).QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier
        )
    )
    assert widget.measure_line() is None


def test_context_menu_actions_and_cursor_signal(qtbot):
    widget = _make_widget(qtbot)
    _one_to_one(widget)
    widget.set_display_list(_display_list(points=[(1, 50, 50), (2, 100, 50)]))
    widget.set_selection({1, 2})
    actions = []
    widget.sig_context_action.connect(lambda name, payload: actions.append((name, payload)))
    widget.show_context_menu(QPointF(100, 50))
    menu = widget.context_menu()
    assert menu is not None
    labels = [a.text() for a in menu.actions()]
    assert "删除所选观测" in labels and "合并所选粒子" in labels and "指定编号添加…" in labels
    delete_action = next(a for a in menu.actions() if a.text() == "删除所选观测")
    delete_action.trigger()
    assert actions and actions[-1][0] == "delete_observations"
    assert actions[-1][1]["track_id"] == 2
    assert actions[-1][1]["selection"] == frozenset({1, 2})
    assert actions[-1][1]["image_pos"] == pytest.approx((100.0, 50.0))

    widget.show_context_menu(QPointF(50, 50))
    split_action = next((a for a in widget.context_menu().actions() if a.text() == "在所选粒子处拆分轨迹"), None)
    assert split_action is not None
    split_action.trigger()
    assert actions[-1][0] == "split_track" and actions[-1][1]["track_id"] == 1

    # right click on point via context menu signal
    emitted = []
    widget.sig_context_action.connect(lambda n, p: emitted.append(n))
    widget.customContextMenuRequested.emit(QPoint(100, 50))
    assert widget.context_menu() is not None

    # close popup menus before testing hover
    if widget.context_menu() is not None:
        widget.context_menu().close()
    popup = QApplication.activePopupWidget()
    if popup is not None:
        popup.close()
    QApplication.processEvents()
    # cursor signal
    cursor_events = []
    widget.sig_cursor_moved.connect(lambda x, y, inside: cursor_events.append((x, y, inside)))
    move_event = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(150.0, 50.0),
        QPointF(150.0, 50.0),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    widget.mouseMoveEvent(move_event)
    assert cursor_events[-1][0] == pytest.approx(150.0, abs=1)
    assert cursor_events[-1][2] is True
    # outside image area
    move_event2 = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(350.0, 250.0),
        QPointF(350.0, 250.0),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    widget.mouseMoveEvent(move_event2)
    assert cursor_events[-1][2] is False


def test_grab_smoke_and_pixmap_cache_and_empty(qtbot):
    widget = _make_widget(qtbot)
    _one_to_one(widget)
    image = widget.image()
    assert widget._pixmap_cache is not None
    cached_pixmap = widget._pixmap_cache[1]
    widget.set_image(image, frame_index=0)
    assert widget._pixmap_cache is not None and widget._pixmap_cache[1] is cached_pixmap
    widget.set_display_list(
        _display_list(
            points=[(1, 100, 50)],
            extra=[
                DrawPolyline(((50, 20), (150, 20)), None, "#00FF00", 3.0, 1),
                DrawLabel(5, 5, "7", "", 10, "#FFFFFF"),
            ],
        )
    )
    pixmap = widget.grab()
    assert not pixmap.isNull()
    grabbed = pixmap.toImage()
    # center of point at image (100,50) should be red-ish
    color = QColor(grabbed.pixel(100, 50))
    assert color.red() > 180 and color.green() < 100
    # background image pixel visible away from overlays
    bg = QColor(grabbed.pixel(10, 70))
    assert (bg.red(), bg.green(), bg.blue()) == (20, 40, 60)

    # empty canvas grabs without error
    empty = CanvasWidget()
    qtbot.addWidget(empty)
    empty.resize(100, 80)
    empty.show()
    assert not empty.grab().isNull()


def test_fit_overlay_appears_after_zoom_or_pan_and_restores_fit(qtbot):
    widget = CanvasWidget()
    qtbot.addWidget(widget)
    widget.resize(400, 300)
    widget.set_frame_size(200, 100)
    widget.set_image(_image(200, 100), frame_index=0)
    widget.fit_to_window()
    widget.show()
    qtbot.waitExposed(widget)
    QApplication.processEvents()
    assert not widget.fit_overlay_button.isVisible()
    fit_scale = widget.current_scale()
    fit_offset = QPointF(widget._offset)

    event = QWheelEvent(
        QPointF(200, 150),
        QPointF(200, 150),
        QPoint(0, 0),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(widget, event)
    QApplication.processEvents()
    assert widget.current_scale() > fit_scale
    assert widget._fit_mode is False
    assert widget.fit_overlay_button.isVisible()
    assert widget.fit_overlay_button.text() == "适配窗口"
    assert "当前缩放" in widget.fit_overlay_button.toolTip()
    rect = widget.fit_overlay_button.geometry()
    assert rect.right() <= widget.width() - 10
    assert rect.bottom() <= widget.height() - 10

    QTest.mouseClick(widget.fit_overlay_button, Qt.MouseButton.LeftButton)
    QApplication.processEvents()
    assert widget._fit_mode is True
    assert widget.current_scale() == pytest.approx(fit_scale)
    assert widget._offset.x() == pytest.approx(fit_offset.x())
    assert widget._offset.y() == pytest.approx(fit_offset.y())
    assert not widget.fit_overlay_button.isVisible()

    # Panning also leaves the fit state and shows the restore entry.
    QTest.mousePress(widget, Qt.MouseButton.MiddleButton, Qt.KeyboardModifier.NoModifier, QPoint(100, 100))
    QTest.mouseMove(widget, QPoint(140, 125))
    QTest.mouseRelease(widget, Qt.MouseButton.MiddleButton, Qt.KeyboardModifier.NoModifier, QPoint(140, 125))
    QApplication.processEvents()
    assert widget._fit_mode is False
    assert widget.fit_overlay_button.isVisible()
    widget.fit_overlay_button.click()
    QApplication.processEvents()
    assert widget._fit_mode is True
    assert widget.current_scale() == pytest.approx(fit_scale)
    assert widget._offset.x() == pytest.approx(fit_offset.x())
    assert widget._offset.y() == pytest.approx(fit_offset.y())


def test_pan_tool_drags_with_left_mouse_and_uses_hand_cursor(qtbot):
    widget = _make_widget(qtbot)
    widget.set_zoom(1.0, QPointF(200, 150))
    widget.set_tool(CanvasTool.PAN)
    assert widget.cursor().shape() == Qt.CursorShape.OpenHandCursor
    offset0 = QPointF(widget._offset)
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(100, 100))
    assert widget.cursor().shape() == Qt.CursorShape.ClosedHandCursor
    QTest.mouseMove(widget, QPoint(135, 120))
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(135, 120))
    assert widget._offset.x() == pytest.approx(offset0.x() + 35)
    assert widget._offset.y() == pytest.approx(offset0.y() + 20)
    assert widget._fit_mode is False
    assert widget.fit_overlay_button.isVisible()
    assert widget.cursor().shape() == Qt.CursorShape.OpenHandCursor
