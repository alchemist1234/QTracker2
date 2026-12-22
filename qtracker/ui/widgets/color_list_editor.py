"""Hex color list editor and gradient editor dialog."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QColorDialog,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QComboBox,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from qtracker.core.params import GradientStop
from qtracker.core.util import is_valid_hex_color, normalize_hex_color


def _swatch_icon(hex_color: str, size: int = 16) -> QIcon:
    pixmap = QPixmap(size, size)
    pixmap.fill(QColor(hex_color))
    return QIcon(pixmap)


class ColorListEditor(QWidget):
    changed = Signal(list)

    def __init__(self, colors: list[str] | None = None, parent: QWidget | None = None, *, minimum: int = 1):
        super().__init__(parent)
        self._minimum = max(0, int(minimum))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.list_widget = QListWidget(self)
        self.list_widget.setMaximumHeight(96)
        layout.addWidget(self.list_widget)
        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
        row1.setSpacing(4)
        self.add_button = QPushButton(self.tr("添加"), self)
        self.edit_button = QPushButton(self.tr("编辑颜色"), self)
        row1.addWidget(self.add_button, 1)
        row1.addWidget(self.edit_button, 1)
        layout.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 0)
        row2.setSpacing(4)
        self.up_button = QPushButton(self.tr("上移"), self)
        self.down_button = QPushButton(self.tr("下移"), self)
        self.remove_button = QPushButton(self.tr("删除"), self)
        row2.addWidget(self.up_button, 1)
        row2.addWidget(self.down_button, 1)
        row2.addWidget(self.remove_button, 1)
        layout.addLayout(row2)
        for button in (
            self.add_button,
            self.edit_button,
            self.up_button,
            self.down_button,
            self.remove_button,
        ):
            button.setMinimumWidth(40)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.add_button.clicked.connect(self._add)
        self.remove_button.clicked.connect(self._remove)
        self.up_button.clicked.connect(lambda: self._move(-1))
        self.down_button.clicked.connect(lambda: self._move(1))
        self.edit_button.clicked.connect(self._edit_selected)
        self.list_widget.itemDoubleClicked.connect(lambda _item: self._edit_selected())
        self._colors: list[str] = []
        self._initialized = False
        self.set_colors(colors or ["#00FF00"])
        self._initialized = True

    def colors(self) -> list[str]:
        return list(self._colors)

    def set_colors(self, colors) -> None:
        values = [normalize_hex_color(c) for c in (colors or []) if is_valid_hex_color(str(c))]
        if not values:
            values = ["#00FF00"]
        changed = values != self._colors
        self._colors = values
        self._refresh()
        if changed and getattr(self, "_initialized", False):
            self.changed.emit(self.colors())

    def _refresh(self) -> None:
        self.list_widget.clear()
        for color in self._colors:
            item = QListWidgetItem(_swatch_icon(color), color)
            item.setData(Qt.ItemDataRole.UserRole, color)
            self.list_widget.addItem(item)

    def _commit(self) -> None:
        self._refresh()
        self.changed.emit(self.colors())

    def _add(self) -> None:
        color = QColorDialog.getColor(QColor("#00FF00"), self, self.tr("选择颜色"))
        if color.isValid():
            self._colors.append(color.name(QColor.NameFormat.HexRgb).upper())
            self._commit()

    def _remove(self) -> None:
        row = self.list_widget.currentRow()
        if len(self._colors) <= self._minimum:
            return
        if 0 <= row < len(self._colors):
            del self._colors[row]
            self._commit()

    def _move(self, delta: int) -> None:
        row = self.list_widget.currentRow()
        new_row = row + delta
        if row < 0 or new_row < 0 or new_row >= len(self._colors):
            return
        self._colors[row], self._colors[new_row] = self._colors[new_row], self._colors[row]
        self._commit()
        self.list_widget.setCurrentRow(new_row)

    def _edit_selected(self) -> None:
        row = self.list_widget.currentRow()
        if not (0 <= row < len(self._colors)):
            return
        color = QColorDialog.getColor(QColor(self._colors[row]), self, self.tr("选择颜色"))
        if color.isValid():
            self._colors[row] = color.name(QColor.NameFormat.HexRgb).upper()
            self._commit()

    def setEnabled(self, enabled: bool) -> None:  # noqa: N802
        super().setEnabled(enabled)
        for child in self.findChildren(QPushButton):
            child.setEnabled(enabled)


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
