"""QSlider subclass highlighting analyzed and configured frame ranges."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QSlider, QStyle, QStyleOptionSlider

from qtracker.core.models import FrameRange


class TimelineSlider(QSlider):
    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self._analyzed_range: tuple[int, int] | None = None
        self._frame_range: FrameRange | None = None
        self._frame_count = 0
        self.setToolTip(self.tr("第 1 帧"))
        self.valueChanged.connect(lambda v: self.setToolTip(self.tr("第 {n} 帧").format(n=int(v) + 1)))

    def set_frame_count(self, count: int) -> None:
        self._frame_count = max(0, int(count))
        self.setRange(0, max(0, self._frame_count - 1))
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

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if self._frame_count > 0 and (self._analyzed_range or self._frame_range):
            painter = QPainter(self)
            try:
                groove_y = self.height() / 2.0
                h = max(4.0, self.height() * 0.28)
                if self._analyzed_range is not None:
                    start, end = self._analyzed_range
                    x1 = self._frame_to_x(max(0, start))
                    x2 = self._frame_to_x(min(self._frame_count - 1, max(start, end)))
                    painter.fillRect(
                        int(x1), int(groove_y - h / 2), max(1, int(x2 - x1)), int(h), QColor(34, 204, 74, 60)
                    )
                if self._frame_range is not None:
                    x1 = self._frame_to_x(max(0, self._frame_range.start))
                    x2 = self._frame_to_x(min(self._frame_count - 1, self._frame_range.end - 1))
                    painter.fillRect(int(x1), 2, max(1, int(x2 - x1)), 3, QColor(77, 163, 255, 180))
            finally:
                painter.end()
