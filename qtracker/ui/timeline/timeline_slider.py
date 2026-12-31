"""QSlider subclass highlighting and dragging configured/analyzed frame ranges."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPolygonF
from PySide6.QtWidgets import QSlider, QStyle, QStyleOptionSlider

from qtracker.core.models import FrameRange


class TimelineSlider(QSlider):
    sig_range_changed = Signal(object)
    sig_range_preview = Signal(object)

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self._analyzed_range: tuple[int, int] | None = None
        self._frame_range: FrameRange | None = None
        self._frame_count = 0
        self._drag_handle: str | None = None
        self._drag_original: FrameRange | None = None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setToolTip(self.tr("第 1 帧"))
        self.valueChanged.connect(lambda v: self.setToolTip(self.tr("第 {n} 帧").format(n=int(v) + 1)))

    def set_frame_count(self, count: int) -> None:
        self._frame_count = max(0, int(count))
        self.setRange(0, max(0, self._frame_count - 1))
        self.setEnabled(self._frame_count > 0)
        self.update()

    def set_analyzed_range(self, start: int, end: int) -> None:
        self._analyzed_range = (int(start), int(end))
        self.update()

    def clear_analyzed_range(self) -> None:
        self._analyzed_range = None
        self.update()

    def set_frame_range(self, frame_range: FrameRange | None) -> None:
        self._frame_range = frame_range
        self.update()

    def _current_endpoints(self) -> tuple[int, int]:
        if self._frame_count <= 0:
            return 0, 0
        if self._frame_range is None:
            return 0, self._frame_count - 1
        return (
            max(0, min(self._frame_range.start, self._frame_count - 1)),
            max(0, min(self._frame_range.end - 1, self._frame_count - 1)),
        )

    def _frame_to_x(self, frame: int) -> float:
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        style = self.style()
        groove = style.subControlRect(QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderGroove, self)
        handle = style.subControlRect(QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderHandle, self)
        span = max(1.0, float(groove.width() - handle.width()))
        if self._frame_count <= 1:
            return groove.left() + handle.width() / 2.0
        ratio = max(0.0, min(1.0, frame / float(self._frame_count - 1)))
        return groove.left() + handle.width() / 2.0 + ratio * span

    def _x_to_frame(self, x: float) -> int:
        if self._frame_count <= 1:
            return 0
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        style = self.style()
        groove = style.subControlRect(QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderGroove, self)
        handle = style.subControlRect(QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderHandle, self)
        start_x = groove.left() + handle.width() / 2.0
        span = max(1.0, float(groove.width() - handle.width()))
        ratio = max(0.0, min(1.0, (float(x) - start_x) / span))
        return int(round(ratio * (self._frame_count - 1)))

    def _hit_handle(self, x: float, y: float) -> str | None:
        if self._frame_count <= 0:
            return None
        if y > min(18.0, max(12.0, self.height() * 0.45)):
            return None
        start, end = self._current_endpoints()
        sx = self._frame_to_x(start)
        ex = self._frame_to_x(end)
        ds = abs(float(x) - sx)
        de = abs(float(x) - ex)
        if min(ds, de) > 9.0:
            return None
        return "start" if ds <= de else "end"

    def _frame_tooltip(self) -> str:
        return self.tr("第 {n} 帧").format(n=int(self.value()) + 1)

    def _range_tooltip(self, frame_range: FrameRange | None) -> str:
        if frame_range is None:
            return self.tr("全片 1–{n}").format(n=self._frame_count)
        return self.tr("范围 {a}–{b}（共 {n} 帧）").format(
            a=frame_range.start + 1, b=frame_range.end, n=frame_range.count
        )

    def _emit_preview(self, frame_range: FrameRange | None) -> None:
        self.setToolTip(self._range_tooltip(frame_range))
        self.sig_range_preview.emit(frame_range)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            hit = self._hit_handle(event.position().x(), event.position().y())
            if hit is not None:
                self._drag_handle = hit
                self._drag_original = self._frame_range
                self.setSliderDown(False)
                self.setFocus(Qt.FocusReason.MouseFocusReason)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_handle is not None and self._frame_count > 0:
            frame = self._x_to_frame(event.position().x())
            start, end = self._current_endpoints()
            if self._drag_handle == "start":
                new_start = min(frame, end)
                new_range = FrameRange(new_start, end + 1)
            else:
                new_end = max(frame, start)
                new_range = FrameRange(start, new_end + 1)
            self._frame_range = new_range
            self.update()
            self._emit_preview(new_range)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._drag_handle is not None and event.button() == Qt.MouseButton.LeftButton:
            self._drag_handle = None
            frame_range = self._frame_range
            if (
                self._frame_count > 0
                and frame_range is not None
                and frame_range.start == 0
                and frame_range.end >= self._frame_count
            ):
                frame_range = None
            self._frame_range = frame_range
            changed = frame_range != self._drag_original
            self._drag_original = None
            self.setToolTip(self._frame_tooltip())
            event.accept()
            if changed:
                self.sig_range_changed.emit(frame_range)
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._frame_range is not None:
            self._drag_handle = None
            self._drag_original = None
            self._frame_range = None
            self.update()
            self._emit_preview(None)
            self.setToolTip(self._frame_tooltip())
            self.sig_range_changed.emit(None)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape and self._drag_handle is not None:
            self._drag_handle = None
            self._frame_range = self._drag_original
            self._drag_original = None
            self.update()
            self._emit_preview(self._frame_range)
            self.setToolTip(self._frame_tooltip())
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if self._frame_count <= 0:
            return
        painter = QPainter(self)
        try:
            groove_y = self.height() / 2.0
            h = max(4.0, self.height() * 0.28)
            if self._frame_range is not None:
                x1 = self._frame_to_x(max(0, min(self._frame_range.start, self._frame_count - 1)))
                x2 = self._frame_to_x(max(0, min(self._frame_range.end - 1, self._frame_count - 1)))
                if x1 > 0:
                    painter.fillRect(0, 0, int(x1), self.height(), QColor(0, 0, 0, 38))
                if x2 < self.width():
                    painter.fillRect(int(x2), 0, self.width() - int(x2), self.height(), QColor(0, 0, 0, 38))
            if self._analyzed_range is not None:
                start, end = self._analyzed_range
                x1 = self._frame_to_x(max(0, start))
                x2 = self._frame_to_x(min(self._frame_count - 1, max(start, end)))
                painter.fillRect(int(x1), int(groove_y - h / 2), max(1, int(x2 - x1)), int(h), QColor(34, 204, 74, 60))
            start_frame, end_frame = self._current_endpoints()
            x1 = self._frame_to_x(start_frame)
            x2 = self._frame_to_x(end_frame)
            painter.fillRect(int(x1), 2, max(1, int(x2 - x1)), 3, QColor(77, 163, 255, 180))
            for x, direction in ((x1, 1), (x2, -1)):
                tri = QPolygonF()
                tri.append(self._make_point(x, 2))
                tri.append(self._make_point(x + 7 * direction, 7))
                tri.append(self._make_point(x + 7 * direction, 12))
                tri.append(self._make_point(x, 12))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(77, 163, 255, 230))
                painter.drawPolygon(tri)
        finally:
            painter.end()

    @staticmethod
    def _make_point(x: float, y: float):
        from PySide6.QtCore import QPointF

        return QPointF(x, y)
