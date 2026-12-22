"""Timeline playback controls and frame navigation."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QSpinBox, QToolButton, QWidget

from qtracker.core.models import FrameRange
from qtracker.ui.timeline.timeline_slider import TimelineSlider


class TimelineBar(QWidget):
    sig_frame_requested = Signal(int)
    sig_play_toggled = Signal()
    sig_speed_changed = Signal(float)
    sig_loop_changed = Signal(bool)
    sig_slider_pressed = Signal()

    def _make_icon_button(self, icon_name: str, text: str, tooltip: str) -> QToolButton:
        button = QToolButton(self)
        button.setIcon(QIcon(f":/icon/{icon_name}"))
        button.setIconSize(QSize(18, 18))
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        button.setAutoRaise(True)
        button.setText(text)
        button.setToolTip(tooltip)
        button.setAccessibleName(text)
        button.setFixedSize(26, 26)
        return button

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(3)
        self.play_button = self._make_icon_button("play", self.tr("播放"), self.tr("播放/暂停 (Space)"))
        self.prev_button = self._make_icon_button("skip_previous", self.tr("上一帧"), self.tr("上一帧"))
        self.next_button = self._make_icon_button("skip_next", self.tr("下一帧"), self.tr("下一帧"))
        self.speed_combo = QComboBox(self)
        for label, value in (("0.25×", 0.25), ("0.5×", 0.5), ("1×", 1.0), ("2×", 2.0), ("4×", 4.0)):
            self.speed_combo.addItem(label, value)
        self.speed_combo.setCurrentIndex(2)
        self.speed_combo.setFixedWidth(66)
        self.loop_button = self._make_icon_button("loop", self.tr("循环"), self.tr("循环"))
        self.loop_button.setCheckable(True)
        self.slider = TimelineSlider(self)
        self.frame_spin = QSpinBox(self)
        self.frame_spin.setRange(1, 1)
        self.frame_spin.setPrefix(self.tr("第 "))
        self.frame_spin.setSuffix(self.tr(" 帧"))
        self.total_label = QLabel(self.tr("共 0 帧"), self)
        self.range_label = QLabel("", self)
        layout.addWidget(self.play_button)
        layout.addWidget(self.prev_button)
        layout.addWidget(self.next_button)
        layout.addWidget(self.speed_combo)
        layout.addWidget(self.loop_button)
        layout.addWidget(self.slider, 1)
        layout.addWidget(self.frame_spin)
        layout.addWidget(self.total_label)
        layout.addWidget(self.range_label)

        self._frame_count = 0
        self._current_frame = 0
        self._updating = False
        self.play_button.clicked.connect(self.sig_play_toggled)
        self.prev_button.clicked.connect(lambda: self._step(-1))
        self.next_button.clicked.connect(lambda: self._step(1))
        self.speed_combo.currentIndexChanged.connect(self._on_speed)
        self.loop_button.toggled.connect(self.sig_loop_changed)
        self.slider.sliderPressed.connect(self.sig_slider_pressed)
        self.slider.valueChanged.connect(self._on_slider_changed)
        self.frame_spin.editingFinished.connect(self._on_spin_committed)

    @property
    def current_frame(self) -> int:
        return self._current_frame

    @property
    def frame_count(self) -> int:
        return self._frame_count

    def set_frame_count(self, count: int) -> None:
        self._frame_count = max(0, int(count))
        self._updating = True
        try:
            self.slider.set_frame_count(self._frame_count)
            self.frame_spin.setRange(1, max(1, self._frame_count))
            if self._frame_count <= 0:
                self.frame_spin.setValue(1)
            self.total_label.setText(self.tr("共 {n} 帧").format(n=self._frame_count))
            self._current_frame = max(0, min(self._current_frame, max(0, self._frame_count - 1)))
            self.slider.setValue(self._current_frame)
            self.frame_spin.setValue(self._current_frame + 1)
        finally:
            self._updating = False

    def set_current_frame(self, frame: int) -> None:
        if self._frame_count <= 0:
            self._current_frame = 0
            return
        frame = max(0, min(int(frame), self._frame_count - 1))
        if frame == self._current_frame:
            return
        self._current_frame = frame
        self._updating = True
        try:
            self.slider.setValue(frame)
            self.frame_spin.setValue(frame + 1)
        finally:
            self._updating = False

    def set_playing(self, playing: bool) -> None:
        self.play_button.setText(self.tr("暂停") if playing else self.tr("播放"))
        self.play_button.setIcon(QIcon(":/icon/pause" if playing else ":/icon/play"))
        self.play_button.setAccessibleName(self.play_button.text())

    def set_speed(self, speed: float) -> None:
        self._updating = True
        try:
            for i in range(self.speed_combo.count()):
                if abs(float(self.speed_combo.itemData(i)) - float(speed)) < 1e-6:
                    self.speed_combo.setCurrentIndex(i)
                    break
        finally:
            self._updating = False

    def set_loop(self, enabled: bool) -> None:
        self.loop_button.setChecked(bool(enabled))

    def set_analyzed_range(self, start: int, end: int) -> None:
        self.slider.set_analyzed_range(start, end)

    def clear_analyzed_range(self) -> None:
        self.slider.clear_analyzed_range()

    def set_frame_range(self, frame_range: FrameRange | None) -> None:
        self.slider.set_frame_range(frame_range)
        if frame_range is None or self._frame_count <= 0:
            self.range_label.setText("")
            return
        self.range_label.setText(
            self.tr("范围 {a}–{b}").format(a=frame_range.start + 1, b=min(frame_range.end, self._frame_count))
        )

    def _step(self, delta: int) -> None:
        if self._frame_count <= 0:
            return
        target = max(0, min(self._current_frame + int(delta), self._frame_count - 1))
        if target != self._current_frame:
            self._current_frame = target
            self._updating = True
            try:
                self.slider.setValue(target)
                self.frame_spin.setValue(target + 1)
            finally:
                self._updating = False
            self.sig_frame_requested.emit(target)

    def _on_slider_changed(self, value: int) -> None:
        if self._updating:
            return
        self._current_frame = int(value)
        self._updating = True
        try:
            self.frame_spin.setValue(self._current_frame + 1)
        finally:
            self._updating = False
        self.sig_frame_requested.emit(self._current_frame)

    def _on_spin_committed(self) -> None:
        if self._updating or self._frame_count <= 0:
            return
        target = max(0, min(int(self.frame_spin.value()) - 1, self._frame_count - 1))
        if target != self._current_frame:
            self.set_current_frame(target)
            self.sig_frame_requested.emit(target)

    def _on_speed(self, _index: int) -> None:
        if self._updating:
            return
        value = self.speed_combo.currentData()
        if value is not None:
            self.sig_speed_changed.emit(float(value))
