"""Timeline playback controls and frame navigation."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QToolButton,
    QWidget,
)

from qtracker.core.models import FrameRange
from qtracker.ui.playback import LoopMode
from qtracker.ui.theme import themed_icon
from qtracker.ui.timeline.timeline_slider import TimelineSlider


class TimelineBar(QWidget):
    sig_frame_requested = Signal(int)
    sig_play_toggled = Signal()
    sig_speed_changed = Signal(float)
    sig_loop_changed = Signal(bool)
    sig_loop_mode_changed = Signal(object)
    sig_slider_pressed = Signal()
    sig_range_changed = Signal(object)
    sig_set_start_requested = Signal()
    sig_set_end_requested = Signal()

    def _make_icon_button(self, icon_name: str, text: str, tooltip: str) -> QToolButton:
        button = QToolButton(self)
        button.setIcon(themed_icon(icon_name))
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
        layout.setSpacing(1)
        self.play_button = self._make_icon_button("play", self.tr("播放"), self.tr("播放/暂停 (Space)"))
        self.prev_button = self._make_icon_button("skip_previous", self.tr("上一帧"), self.tr("上一帧"))
        self.next_button = self._make_icon_button("skip_next", self.tr("下一帧"), self.tr("下一帧"))
        self.speed_combo = QComboBox(self)
        for label, value in (("0.25×", 0.25), ("0.5×", 0.5), ("1×", 1.0), ("2×", 2.0), ("4×", 4.0)):
            self.speed_combo.addItem(label, value)
        self.speed_combo.setCurrentIndex(2)
        self.speed_combo.setFixedWidth(66)
        self.loop_button = self._make_icon_button("loop", self.tr("循环"), self.tr("循环：不循环"))
        self.loop_button.setCheckable(True)
        self.loop_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.loop_menu = QMenu(self)
        self.loop_action_group = QActionGroup(self)
        self.loop_action_group.setExclusive(True)
        self.loop_actions: dict[LoopMode, object] = {}
        loop_labels = (
            (LoopMode.OFF, self.tr("不循环")),
            (LoopMode.ALL, self.tr("全片循环")),
            (LoopMode.SELECTED, self.tr("所选部分循环")),
        )
        for mode, label in loop_labels:
            action = self.loop_menu.addAction(label)
            action.setCheckable(True)
            action.setData(mode)
            action.triggered.connect(lambda _checked=False, m=mode: self._on_loop_action(m))
            self.loop_action_group.addAction(action)
            self.loop_actions[mode] = action
        self.loop_button.setMenu(self.loop_menu)
        self.set_start_button = QToolButton(self)
        self.set_start_button.setText(self.tr("起点"))
        self.set_start_button.setToolTip(self.tr("将当前帧设为分析起始帧 (Alt+[)"))
        self.set_start_button.setAccessibleName(self.tr("设为起点"))
        self.set_start_button.setFixedSize(34, 22)
        self.set_end_button = QToolButton(self)
        self.set_end_button.setText(self.tr("终点"))
        self.set_end_button.setToolTip(self.tr("将当前帧设为分析结束帧 (Alt+])"))
        self.set_end_button.setAccessibleName(self.tr("设为终点"))
        self.set_end_button.setFixedSize(34, 22)
        self.slider = TimelineSlider(self)
        self.slider.setMinimumWidth(26)
        self.frame_spin = QSpinBox(self)
        self.frame_spin.setRange(1, 1)
        self.frame_spin.setPrefix(self.tr("第 "))
        self.frame_spin.setSuffix(self.tr(" 帧"))
        self.frame_spin.setFixedWidth(64)
        self.total_label = QLabel(self.tr("共 0 帧"), self)
        self.range_button = QToolButton(self)
        self.range_button.setToolTip(self.tr("编辑分析/导出帧范围"))
        self.range_button.setFixedSize(44, 22)
        self.range_label = self.range_button
        layout.addWidget(self.play_button)
        layout.addWidget(self.prev_button)
        layout.addWidget(self.next_button)
        layout.addWidget(self.speed_combo)
        layout.addWidget(self.loop_button)
        layout.addWidget(self.set_start_button)
        layout.addWidget(self.set_end_button)
        layout.addWidget(self.slider, 1)
        layout.addWidget(self.frame_spin)
        layout.addWidget(self.total_label)
        layout.addWidget(self.range_button)

        self._frame_count = 0
        self._current_frame = 0
        self._frame_range: FrameRange | None = None
        self._loop_mode = LoopMode.OFF
        self._updating = False
        self.play_button.clicked.connect(self.sig_play_toggled)
        self.prev_button.clicked.connect(lambda: self._step(-1))
        self.next_button.clicked.connect(lambda: self._step(1))
        self.speed_combo.currentIndexChanged.connect(self._on_speed)
        self.slider.sliderPressed.connect(self.sig_slider_pressed)
        self.slider.valueChanged.connect(self._on_slider_changed)
        self.slider.sig_range_preview.connect(self._on_range_preview)
        self.slider.sig_range_changed.connect(self._on_range_changed)
        self.frame_spin.editingFinished.connect(self._on_spin_committed)
        self.set_start_button.clicked.connect(self.sig_set_start_requested)
        self.set_end_button.clicked.connect(self.sig_set_end_requested)
        self.range_button.clicked.connect(self._open_range_editor)
        self.set_loop_mode(LoopMode.OFF)

    @property
    def current_frame(self) -> int:
        return self._current_frame

    @property
    def frame_count(self) -> int:
        return self._frame_count

    @property
    def loop_mode(self) -> LoopMode:
        return self._loop_mode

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
            self.set_start_button.setEnabled(self._frame_count > 0)
            self.set_end_button.setEnabled(self._frame_count > 0)
            self.slider.setEnabled(self._frame_count > 0)
        finally:
            self._updating = False
        self._update_range_text()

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
        self.play_button.setIcon(themed_icon("pause" if playing else "play"))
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

    def set_loop_mode(self, mode: LoopMode | str) -> None:
        try:
            mode = LoopMode(mode) if not isinstance(mode, LoopMode) else mode
        except ValueError:
            mode = LoopMode.OFF
        if mode == LoopMode.SELECTED and self._frame_range is None:
            mode = LoopMode.OFF
        self._loop_mode = mode
        self.loop_button.setChecked(mode != LoopMode.OFF)
        for m, action in self.loop_actions.items():
            action.setChecked(m == mode)
        selected_action = self.loop_actions[LoopMode.SELECTED]
        selected_action.setEnabled(self._frame_range is not None)
        if self._frame_range is not None:
            selected_action.setText(
                self.tr("所选部分循环（{a}–{b}）").format(a=self._frame_range.start + 1, b=self._frame_range.end)
            )
        else:
            selected_action.setText(self.tr("所选部分循环"))
        labels = {
            LoopMode.OFF: self.tr("循环：不循环"),
            LoopMode.ALL: self.tr("循环：全片"),
            LoopMode.SELECTED: self.tr("循环：所选范围 {a}–{b}").format(
                a=(self._frame_range.start + 1) if self._frame_range else 1,
                b=self._frame_range.end if self._frame_range else self._frame_count,
            ),
        }
        self.loop_button.setToolTip(labels[mode])
        self.loop_button.setAccessibleName(labels[mode])

    def set_loop(self, enabled: bool) -> None:
        self.set_loop_mode(LoopMode.ALL if enabled else LoopMode.OFF)

    def _on_loop_action(self, mode: LoopMode) -> None:
        self.set_loop_mode(mode)
        normalized = self._loop_mode
        self.sig_loop_mode_changed.emit(normalized)
        self.sig_loop_changed.emit(normalized != LoopMode.OFF)

    def set_analyzed_range(self, start: int, end: int) -> None:
        self.slider.set_analyzed_range(start, end)

    def clear_analyzed_range(self) -> None:
        self.slider.clear_analyzed_range()

    def _set_range_tooltip(self, frame_range: FrameRange | None) -> None:
        if frame_range is None:
            self.range_button.setToolTip(self.tr("帧范围：全片 1–{n}").format(n=self._frame_count))
        else:
            self.range_button.setToolTip(
                self.tr("帧范围：第 {a}–{b} 帧（共 {n} 帧）").format(
                    a=frame_range.start + 1,
                    b=frame_range.end,
                    n=frame_range.count,
                )
            )

    def _update_range_text(self, frame_range: FrameRange | None = None, *, preview: bool = False) -> None:
        if frame_range is not None:
            if preview:
                self.range_button.setText(f"{frame_range.start + 1}–{frame_range.end}")
                self._set_range_tooltip(frame_range)
            return
        if self._frame_count <= 0:
            self.range_button.setText(self.tr("范围"))
            self.range_button.setToolTip(self.tr("编辑分析/导出帧范围"))
            self.range_button.setEnabled(False)
            return
        self.range_button.setEnabled(True)
        if self._frame_range is None:
            self.range_button.setText(self.tr("全片"))
        else:
            self.range_button.setText(f"{self._frame_range.start + 1}–{self._frame_range.end}")
        self._set_range_tooltip(self._frame_range)

    def set_frame_range(self, frame_range: FrameRange | None) -> None:
        self._frame_range = frame_range
        self.slider.set_frame_range(frame_range)
        self._update_range_text()
        self.set_loop_mode(self._loop_mode)

    def _on_range_preview(self, frame_range) -> None:
        if frame_range is not None:
            self._update_range_text(frame_range, preview=True)
        else:
            self._update_range_text()

    def _apply_range_commit(self, frame_range) -> None:
        if (
            isinstance(frame_range, FrameRange)
            and self._frame_count > 0
            and frame_range.start == 0
            and frame_range.end >= self._frame_count
        ):
            frame_range = None
        self.set_frame_range(frame_range)
        self.sig_range_changed.emit(frame_range)

    def _on_range_changed(self, frame_range) -> None:
        self._apply_range_commit(frame_range)

    def _open_range_editor(self) -> None:
        if self._frame_count <= 0:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(self.tr("编辑帧范围"))
        layout = QFormLayout(dialog)
        start_spin = QSpinBox(dialog)
        end_spin = QSpinBox(dialog)
        start_spin.setRange(1, self._frame_count)
        end_spin.setRange(1, self._frame_count)
        current = self._frame_range
        start_spin.setValue((current.start + 1) if current is not None else 1)
        end_spin.setValue(current.end if current is not None else self._frame_count)
        layout.addRow(self.tr("起始帧"), start_spin)
        layout.addRow(self.tr("结束帧"), end_spin)
        layout.addRow("", QLabel(self.tr("总帧数：{n}").format(n=self._frame_count), dialog))
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=dialog,
        )
        full_button = QPushButton(self.tr("全片"), dialog)
        buttons.addButton(full_button, QDialogButtonBox.ButtonRole.ResetRole)
        layout.addRow(buttons)
        result: dict[str, object] = {"range": None, "accepted": False}

        def on_full() -> None:
            result["range"] = None
            result["accepted"] = True
            dialog.accept()

        def on_accept() -> None:
            start = int(start_spin.value())
            end = int(end_spin.value())
            if start > end:
                QMessageBox.warning(dialog, self.tr("帧范围无效"), self.tr("起始帧不能大于结束帧"))
                return
            if start == 1 and end == self._frame_count:
                result["range"] = None
            else:
                result["range"] = FrameRange(start - 1, end)
            result["accepted"] = True
            dialog.accept()

        full_button.clicked.connect(on_full)
        buttons.accepted.connect(on_accept)
        buttons.rejected.connect(dialog.reject)
        if dialog.exec() == QDialog.DialogCode.Accepted and result["accepted"]:
            self._apply_range_commit(result["range"])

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
