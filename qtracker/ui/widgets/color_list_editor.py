from __future__ import annotations

import colorsys
import math
import random

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QMimeData,
    QPoint,
    QPropertyAnimation,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QDrag, QPainter, QPen, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from qtracker.core.params import GradientStop
from qtracker.core.util import is_valid_hex_color, normalize_hex_color
from qtracker.ui.widgets.flow_layout import FlowLayout


COLOR_INDEX_MIME = "application/x-qtracker-color-index"


def _srgb_to_lab(color: QColor) -> tuple[float, float, float]:
    def linear(channel: float) -> float:
        value = channel / 255.0
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    r = linear(color.red())
    g = linear(color.green())
    b = linear(color.blue())
    x = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047
    y = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b
    z = (0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883

    def pivot(value: float) -> float:
        return value ** (1.0 / 3.0) if value > 0.008856 else 7.787 * value + 16.0 / 116.0

    fx, fy, fz = pivot(x), pivot(y), pivot(z)
    return 116.0 * fy - 16.0, 500.0 * (fx - fy), 200.0 * (fy - fz)


def _relative_luminance(color: QColor) -> float:
    def linear(channel: float) -> float:
        value = channel / 255.0
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    return (
        0.2126 * linear(color.red())
        + 0.7152 * linear(color.green())
        + 0.0722 * linear(color.blue())
    )


def _contrast_ratio(first: QColor, second: QColor) -> float:
    l1 = _relative_luminance(first)
    l2 = _relative_luminance(second)
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def _delta_e(first: QColor, second: QColor) -> float:
    a = _srgb_to_lab(first)
    b = _srgb_to_lab(second)
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def suggest_distinct_color(
    existing_colors: list[str],
    background: QColor | None = None,
    *,
    rng: random.Random | None = None,
) -> QColor:
    """Pick a random color that stands out from the background and existing colors."""
    generator = rng or random
    background = background if background is not None and background.isValid() else QColor("#f5f5f7")
    existing = [QColor(color) for color in existing_colors if is_valid_hex_color(str(color))]
    existing_labs = [_srgb_to_lab(color) for color in existing]
    best: QColor | None = None
    best_score = -1.0
    fallback: QColor | None = None
    fallback_score = -1.0
    for _ in range(96):
        hue = generator.random()
        sat = generator.uniform(0.55, 0.95)
        val = generator.uniform(0.62, 0.95)
        r, g, b = colorsys.hsv_to_rgb(hue, sat, val)
        candidate = QColor(round(r * 255), round(g * 255), round(b * 255))
        contrast = _contrast_ratio(candidate, background)
        lab = _srgb_to_lab(candidate)
        if existing_labs:
            min_distance = min(
                math.sqrt(sum((x - y) ** 2 for x, y in zip(lab, other)))
                for other in existing_labs
            )
        else:
            min_distance = 120.0
        score = min_distance + min(contrast, 4.5) * 4.0
        if score > fallback_score:
            fallback = candidate
            fallback_score = score
        if contrast < 3.0:
            continue
        if score > best_score:
            best = candidate
            best_score = score
    chosen = best or fallback or QColor("#00A6FF")
    return QColor(chosen.name(QColor.NameFormat.HexRgb).upper())


class _ColorSwatchButton(QToolButton):
    """Small clickable color chip with hover/focus and drag-reorder support."""

    def __init__(self, color: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._color = QColor(color)
        self._index = 0
        self._press_pos = None
        self._drag_started = False
        self._suppress_click = False
        self._drop_highlight = False
        self._editor_token = ""
        self._drag_host = None
        self.setFixedSize(22, 22)
        self.setAutoRaise(True)
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def set_color(self, color: str) -> None:
        self._color = QColor(color)
        self.update()

    def set_index(self, index: int) -> None:
        self._index = index

    def set_editor_token(self, token: str) -> None:
        self._editor_token = token

    def set_drag_host(self, host) -> None:
        self._drag_host = host

    def set_drop_highlight(self, highlighted: bool) -> None:
        if self._drop_highlight != highlighted:
            self._drop_highlight = highlighted
            self.update()

    def color(self) -> str:
        return self._color.name(QColor.NameFormat.HexRgb).upper()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.position().toPoint()
            self._drag_started = False
            self._suppress_click = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if (
            self._press_pos is not None
            and event.buttons() & Qt.MouseButton.LeftButton
            and not self._drag_started
        ):
            delta = event.position().toPoint() - self._press_pos
            if delta.manhattanLength() >= QApplication.startDragDistance():
                self._drag_started = True
                self._suppress_click = True
                self.setDown(False)
                drag = QDrag(self)
                mime = QMimeData()
                mime.setData(COLOR_INDEX_MIME, f"{self._editor_token}:{self._index}".encode("ascii"))
                drag.setMimeData(mime)
                drag.setPixmap(self.grab())
                drag.setHotSpot(event.position().toPoint())
                host = self._drag_host
                if host is not None:
                    host._begin_color_drag()
                try:
                    drag.exec(Qt.DropAction.MoveAction)
                finally:
                    if host is not None:
                        host._end_color_drag()
                self._press_pos = None
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._drag_started or self._suppress_click:
            self._drag_started = False
            self._suppress_click = False
            self._press_pos = None
            event.accept()
            return
        self._press_pos = None
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            if not self.isEnabled():
                painter.setOpacity(0.35)
            rect = self.rect().adjusted(2, 2, -2, -2)
            active = self.underMouse() or self.hasFocus() or self._drop_highlight
            if active:
                border_color = QColor("#3d8bfd")
                pen_width = 2.0 if self._drop_highlight else 1.5
            else:
                if self._color.lightness() > 20:
                    border_color = self._color.darker(130)
                else:
                    border_color = self.palette().color(QPalette.ColorRole.Mid)
                pen_width = 1.0
            painter.setPen(QPen(border_color, pen_width))
            painter.setBrush(self._color)
            painter.drawRoundedRect(rect, 3, 3)
        finally:
            painter.end()


class ColorListEditor(QWidget):
    """Compact row of color swatches with click-to-edit, drag reorder and context actions."""

    changed = Signal(list)

    def __init__(
        self,
        colors: list[str] | None = None,
        parent: QWidget | None = None,
        *,
        minimum: int = 1,
        maximum: int | None = None,
    ):
        super().__init__(parent)
        self._minimum = max(0, int(minimum))
        self._maximum = None if maximum is None else max(self._minimum, int(maximum))
        self._flow = FlowLayout(self, hspacing=4, vspacing=4)
        self._buttons: list[_ColorSwatchButton] = []
        self._add_button = QToolButton(self)
        self._add_button.setText("+")
        self._add_button.setToolTip(self.tr("添加颜色"))
        self._add_button.setFixedSize(22, 22)
        self._add_button.setAutoRaise(True)
        self._add_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._add_button.clicked.connect(self._add)
        self._add_button.setAcceptDrops(True)
        self._add_button.installEventFilter(self)
        self._colors: list[str] = []
        self._initialized = False
        self._editor_token = f"{id(self):x}"
        self._reorder_animations: list[QPropertyAnimation] = []
        self._drag_active = False
        self._drag_delete_hover = False
        self.setAcceptDrops(True)
        self.set_colors(colors or ["#00FF00"])
        self._initialized = True

    def colors(self) -> list[str]:
        return list(self._colors)

    def sizeHint(self) -> QSize:  # noqa: N802
        count = len(self._colors) + (1 if self._can_add() else 0)
        width = max(22, count * 22 + max(0, count - 1) * 4)
        return QSize(width, 22)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(22, 22)

    def set_colors(self, colors) -> None:
        values = [normalize_hex_color(c) for c in (colors or []) if is_valid_hex_color(str(c))]
        if not values:
            values = ["#00FF00"]
        if self._maximum is not None:
            values = values[: self._maximum]
        if values == self._colors and len(self._buttons) == len(self._colors):
            return
        changed = values != self._colors
        self._colors = values
        self._refresh()
        if changed and getattr(self, "_initialized", False):
            self.changed.emit(self.colors())

    def _enclosing_scroll_area(self) -> QScrollArea | None:
        parent = self.parentWidget()
        while parent is not None:
            if isinstance(parent, QScrollArea):
                return parent
            parent = parent.parentWidget()
        return None

    def _can_add(self) -> bool:
        return self._maximum is None or len(self._colors) < self._maximum

    def _can_remove(self) -> bool:
        return len(self._colors) > self._minimum

    def _refresh(self, *, reorder_starts: dict[int, QPoint] | None = None) -> None:
        for animation in self._reorder_animations:
            animation.stop()
        self._reorder_animations = []
        scroll = self._enclosing_scroll_area()
        scroll_bar = scroll.verticalScrollBar() if scroll is not None else None
        scroll_value = scroll_bar.value() if scroll_bar is not None else None
        focused = QApplication.focusWidget()
        focus_index = self._buttons.index(focused) if focused in self._buttons else None
        had_add_focus = focused is self._add_button

        while self._flow.count():
            item = self._flow.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None and widget is not self._add_button:
                widget.removeEventFilter(self)
                widget.setParent(None)
                widget.deleteLater()
        self._buttons = []
        for index, color in enumerate(self._colors):
            button = _ColorSwatchButton(color, self)
            button.set_index(index)
            button.set_editor_token(self._editor_token)
            button.set_drag_host(self)
            button.setToolTip(self._swatch_tooltip(color))
            button.clicked.connect(lambda _checked=False, i=index: self._edit_at(i))
            button.installEventFilter(self)
            self._flow.addWidget(button)
            button.show()
            self._buttons.append(button)
        self._sync_add_button_in_flow()
        self._update_add_button_mode()
        if focus_index is not None and self._buttons:
            target_index = min(focus_index, len(self._buttons) - 1)
            self._buttons[target_index].setFocus(Qt.FocusReason.OtherFocusReason)
        elif had_add_focus and self._add_button.isVisible():
            self._add_button.setFocus(Qt.FocusReason.OtherFocusReason)
        self.updateGeometry()
        if reorder_starts:
            self._flow.setGeometry(self.rect())
            for index, button in enumerate(self._buttons):
                start = reorder_starts.get(index)
                if start is None:
                    continue
                end = button.pos()
                if start == end:
                    continue
                button.move(start)
                animation = QPropertyAnimation(button, b"pos", self)
                animation.setDuration(200)
                animation.setStartValue(start)
                animation.setEndValue(end)
                animation.setEasingCurve(QEasingCurve.Type.OutCubic)
                animation.start()
                self._reorder_animations.append(animation)
        if scroll_bar is not None and scroll_value is not None:
            def restore_scroll() -> None:
                try:
                    scroll_bar.setValue(min(scroll_value, scroll_bar.maximum()))
                except RuntimeError:
                    pass

            restore_scroll()
            QTimer.singleShot(0, restore_scroll)

    def _add_button_flow_index(self) -> int:
        for index in range(self._flow.count()):
            item = self._flow.itemAt(index)
            if item is not None and item.widget() is self._add_button:
                return index
        return -1

    def _sync_add_button_in_flow(self) -> None:
        should_show = self._drag_active or self._can_add()
        flow_index = self._add_button_flow_index()
        if should_show:
            if flow_index < 0:
                self._flow.addWidget(self._add_button)
            self._add_button.show()
        else:
            if flow_index >= 0:
                self._flow.takeAt(flow_index)
            self._add_button.hide()

    def _update_add_button_mode(self) -> None:
        if self._drag_active:
            removable = self._can_remove()
            self._add_button.setText("×")
            self._add_button.setEnabled(removable)
            if removable:
                background = "#e5484d" if self._drag_delete_hover else "#d1242f"
                border = "#a61d26"
                foreground = "#ffffff"
                tooltip = self.tr("拖到此处删除颜色")
            else:
                background = "#c9c9d0"
                border = "#a8a8b0"
                foreground = "#f4f4f6"
                tooltip = self.tr("至少保留一个颜色")
            self._add_button.setStyleSheet(
                "QToolButton {"
                f" background-color: {background}; color: {foreground};"
                f" border: 1px solid {border}; border-radius: 4px;"
                " font-size: 16px; font-weight: bold; padding: 0px;"
                " }"
            )
            self._add_button.setToolTip(tooltip)
        else:
            self._add_button.setText("+")
            self._add_button.setEnabled(True)
            self._add_button.setStyleSheet("")
            self._add_button.setToolTip(self.tr("添加颜色"))

    def _begin_color_drag(self) -> None:
        self._drag_active = True
        self._drag_delete_hover = False
        self._sync_add_button_in_flow()
        self._update_add_button_mode()
        self.updateGeometry()

    def _end_color_drag(self) -> None:
        self._drag_active = False
        self._drag_delete_hover = False
        for button in self._buttons:
            button.set_drop_highlight(False)
        self._sync_add_button_in_flow()
        self._update_add_button_mode()
        self.updateGeometry()

    def _set_delete_hover(self, hover: bool) -> None:
        if self._drag_delete_hover != hover:
            self._drag_delete_hover = hover
            self._update_add_button_mode()

    def _is_over_delete_button(self, pos: QPoint) -> bool:
        return (
            self._drag_active
            and self._add_button.isVisible()
            and self._add_button.geometry().contains(pos)
        )

    def _handle_delete_drop(self, mime) -> bool:
        if not self._drag_active or not self._can_remove():
            return False
        source_index = self._decode_drag_index(mime)
        if source_index is None:
            return False
        self._remove_at(source_index)
        return True

    def _encode_drag_payload(self, index: int) -> bytes:
        return f"{self._editor_token}:{index}".encode("ascii")

    def _decode_drag_index(self, mime) -> int | None:
        if mime is None or not mime.hasFormat(COLOR_INDEX_MIME):
            return None
        try:
            payload = bytes(mime.data(COLOR_INDEX_MIME)).decode("ascii")
            token, sep, index_text = payload.rpartition(":")
            if not sep or token != self._editor_token:
                return None
            index = int(index_text)
        except (TypeError, ValueError, UnicodeDecodeError):
            return None
        if not (0 <= index < len(self._colors)):
            return None
        return index

    def _handle_drop_data(self, mime, target_index: int) -> bool:
        source_index = self._decode_drag_index(mime)
        if source_index is None:
            return False
        self._drop_at(source_index, target_index)
        return True

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self._add_button and self._drag_active:
            event_type = event.type()
            if event_type in (QEvent.Type.DragEnter, QEvent.Type.DragMove):
                if self._can_remove() and self._decode_drag_index(event.mimeData()) is not None:
                    self._set_delete_hover(True)
                    event.acceptProposedAction()
                else:
                    self._set_delete_hover(False)
                    event.ignore()
                return True
            if event_type == QEvent.Type.DragLeave:
                self._set_delete_hover(False)
                return True
            if event_type == QEvent.Type.Drop:
                self._set_delete_hover(False)
                if self._handle_delete_drop(event.mimeData()):
                    event.acceptProposedAction()
                else:
                    event.ignore()
                return True
            return False
        if isinstance(obj, _ColorSwatchButton) and obj in self._buttons:
            event_type = event.type()
            if event_type == QEvent.Type.DragEnter:
                self._set_delete_hover(False)
                if self._decode_drag_index(event.mimeData()) is not None:
                    obj.set_drop_highlight(True)
                    event.acceptProposedAction()
                else:
                    event.ignore()
                return True
            elif event_type == QEvent.Type.DragMove:
                if self._decode_drag_index(event.mimeData()) is not None:
                    event.acceptProposedAction()
                else:
                    event.ignore()
                return True
            elif event_type == QEvent.Type.DragLeave:
                obj.set_drop_highlight(False)
                return True
            elif event_type == QEvent.Type.Drop:
                obj.set_drop_highlight(False)
                if self._handle_drop_data(event.mimeData(), self._buttons.index(obj)):
                    event.acceptProposedAction()
                else:
                    event.ignore()
                return True
        return super().eventFilter(obj, event)

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if self._decode_drag_index(event.mimeData()) is not None:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if self._decode_drag_index(event.mimeData()) is None:
            event.ignore()
            return
        pos = event.position().toPoint()
        if self._is_over_delete_button(pos):
            if self._can_remove():
                self._set_delete_hover(True)
                event.acceptProposedAction()
            else:
                self._set_delete_hover(False)
                event.ignore()
            return
        self._set_delete_hover(False)
        event.acceptProposedAction()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self._set_delete_hover(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        pos = event.position().toPoint()
        if self._is_over_delete_button(pos):
            self._set_delete_hover(False)
            if self._handle_delete_drop(event.mimeData()):
                event.acceptProposedAction()
            else:
                event.ignore()
            return
        if self._decode_drag_index(event.mimeData()) is None:
            event.ignore()
            return
        target_index = len(self._colors)
        for index, button in enumerate(self._buttons):
            if pos.x() < button.geometry().center().x():
                target_index = index
                break
        if self._handle_drop_data(event.mimeData(), target_index):
            event.acceptProposedAction()
        else:
            event.ignore()

    def _drop_at(self, source_index: int, target_index: int) -> None:
        if not (0 <= source_index < len(self._colors)):
            return
        target_index = max(0, min(int(target_index), len(self._colors)))
        if source_index == target_index:
            return
        old_order = list(self._colors)
        old_positions = [button.pos() for button in self._buttons]
        color = self._colors.pop(source_index)
        insert_index = target_index if source_index >= target_index else min(target_index, len(self._colors))
        self._colors.insert(insert_index, color)
        if self._colors == old_order:
            return
        # Map each new swatch to the old position of the same color so moved
        # swatches can animate smoothly from their old slot to the new one.
        starts_by_color: dict[str, list[QPoint]] = {}
        for old_color, position in zip(old_order, old_positions):
            starts_by_color.setdefault(old_color, []).append(position)
        reorder_starts: dict[int, QPoint] = {}
        for index, new_color in enumerate(self._colors):
            positions = starts_by_color.get(new_color)
            if positions:
                reorder_starts[index] = positions.pop(0)
        self._refresh(reorder_starts=reorder_starts)
        self.changed.emit(self.colors())

    def _commit(self) -> None:
        self._refresh()
        self.changed.emit(self.colors())

    def _pick_color(self, initial: str) -> QColor:
        return QColorDialog.getColor(QColor(initial), self, self.tr("选择颜色"))

    def _suggest_add_color(self) -> str:
        background = self.palette().color(QPalette.ColorRole.Window)
        return suggest_distinct_color(self._colors, background).name(QColor.NameFormat.HexRgb).upper()

    def _swatch_tooltip(self, color: str) -> str:
        hint = self.tr("拖动排序，点击编辑，右键更多")
        return f"{color} · {hint}"

    def _edit_at(self, index: int) -> None:
        if not (0 <= index < len(self._colors)):
            return
        color = self._pick_color(self._colors[index])
        if color.isValid():
            new_color = color.name(QColor.NameFormat.HexRgb).upper()
            if new_color == self._colors[index]:
                return
            self._colors[index] = new_color
            button = self._buttons[index] if index < len(self._buttons) else None
            if button is not None:
                button.set_color(new_color)
                button.setToolTip(self._swatch_tooltip(new_color))
                self.changed.emit(self.colors())
            else:
                self._commit()

    def _add(self) -> None:
        if not self._can_add():
            return
        color = self._pick_color(self._suggest_add_color())
        if color.isValid():
            self._colors.append(color.name(QColor.NameFormat.HexRgb).upper())
            self._commit()

    def _remove_at(self, index: int) -> None:
        if not self._can_remove() or not (0 <= index < len(self._colors)):
            return
        del self._colors[index]
        self._commit()

    def setEnabled(self, enabled: bool) -> None:  # noqa: N802
        super().setEnabled(enabled)
        for button in self._buttons:
            button.setEnabled(enabled)
        self._add_button.setEnabled(enabled)
        self.update()


class GradientEditorDialog(QDialog):
    def __init__(self, stops: list[GradientStop] | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("编辑速度渐变"))
        self._stops = list(stops or [
            GradientStop(pos=0.0, color="#0000FF"),
            GradientStop(pos=0.5, color="#00FF00"),
            GradientStop(pos=1.0, color="#FF0000"),
        ])
        layout = QVBoxLayout(self)
        self.preview_label = QLabel(self)
        self.preview_label.setMinimumHeight(24)
        layout.addWidget(self.preview_label)
        self.list_widget = QListWidget(self)
        layout.addWidget(self.list_widget)
        row = QHBoxLayout()
        self.pos_spin = QDoubleSpinBox(self)
        self.pos_spin.setRange(0.0, 1.0)
        self.pos_spin.setSingleStep(0.05)
        self.pos_spin.setDecimals(3)
        self.color_combo = QComboBox(self)
        self.color_combo.setEditable(True)
        self.color_combo.addItems(["#0000FF", "#00FF00", "#FF0000", "#FFFFFF", "#000000"])
        self.add_button = QPushButton(self.tr("添加"), self)
        self.remove_button = QPushButton(self.tr("删除"), self)
        self.pick_button = QPushButton(self.tr("选择颜色…"), self)
        row.addWidget(QLabel(self.tr("位置"), self))
        row.addWidget(self.pos_spin)
        row.addWidget(self.color_combo)
        row.addWidget(self.pick_button)
        row.addWidget(self.add_button)
        row.addWidget(self.remove_button)
        layout.addLayout(row)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, parent=self
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.add_button.clicked.connect(self._add)
        self.remove_button.clicked.connect(self._remove)
        self.pick_button.clicked.connect(self._pick)
        self._refresh()

    def _refresh(self) -> None:
        self.list_widget.clear()
        for stop in sorted(self._stops, key=lambda s: s.pos):
            self.list_widget.addItem(f"{stop.pos:g}  {stop.color}")
        try:
            from qtracker.render import _qcolor  # type: ignore
        except Exception:
            _qcolor = None
        self.preview_label.setText("  ".join(f"{s.pos:g}:{s.color}" for s in sorted(self._stops, key=lambda s: s.pos)))
        self.preview_label.setStyleSheet(
            "QLabel { color: white; background: qlineargradient(x1:0,y1:0,x2:1,y2:0, "
            + ", ".join(f"stop:{s.pos:g} {s.color}" for s in sorted(self._stops, key=lambda s: s.pos))
            + "); border: 1px solid #888; }"
        )

    def _pick(self) -> None:
        color = QColorDialog.getColor(QColor(self.color_combo.currentText()), self, self.tr("选择颜色"))
        if color.isValid():
            self.color_combo.setCurrentText(color.name(QColor.NameFormat.HexRgb).upper())

    def _add(self) -> None:
        color = self.color_combo.currentText().strip()
        if not is_valid_hex_color(color):
            return
        pos = float(self.pos_spin.value())
        self._stops = [s for s in self._stops if abs(s.pos - pos) > 1e-6]
        self._stops.append(GradientStop(pos=pos, color=normalize_hex_color(color)))
        self._refresh()

    def _remove(self) -> None:
        row = self.list_widget.currentRow()
        ordered = sorted(self._stops, key=lambda s: s.pos)
        if 0 <= row < len(ordered) and len(ordered) > 1:
            ordered.pop(row)
            self._stops = ordered
            self._refresh()

    def stops(self) -> list[GradientStop]:
        return sorted(self._stops, key=lambda s: s.pos)
