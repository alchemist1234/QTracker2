"""Reusable IDEA-style tool window chrome: headers, strips, splitters and bottom tabs."""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPalette, QPen
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QSplitter,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)


class ToolSplitter(QSplitter):
    """QSplitter with a clearly visible, theme-neutral draggable separator."""

    def __init__(self, orientation, parent=None):
        super().__init__(orientation, parent)
        self.setHandleWidth(8)
        self.setChildrenCollapsible(False)
        self.setStyleSheet(
            "QSplitter::handle { background-color: rgba(128, 128, 128, 70); }"
            "QSplitter::handle:hover { background-color: rgba(61, 139, 253, 130); }"
            "QSplitter::handle:pressed { background-color: rgba(61, 139, 253, 190); }"
        )


class ToolWindowHeader(QWidget):
    """Title bar shown at the top of side tool windows."""

    sig_collapse_requested = Signal()

    def __init__(self, title: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.setFixedHeight(28)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 0, 4, 0)
        layout.setSpacing(4)
        self.title_label = QLabel(title, self)
        font = self.title_label.font()
        font.setBold(True)
        self.title_label.setFont(font)
        self.collapse_button = QToolButton(self)
        self.collapse_button.setText("−")
        self.collapse_button.setAutoRaise(True)
        self.collapse_button.setFixedSize(20, 20)
        self.collapse_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.collapse_button.setToolTip(self.tr("折叠面板"))
        self.collapse_button.setAccessibleName(self.tr("折叠面板"))
        self.collapse_button.clicked.connect(self.sig_collapse_requested.emit)
        layout.addWidget(self.title_label, 1)
        layout.addWidget(self.collapse_button)

    def set_title(self, title: str) -> None:
        self.title_label.setText(title)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        try:
            palette = self.palette()
            background = QColor(palette.color(QPalette.ColorRole.AlternateBase))
            painter.fillRect(self.rect(), background)
            line = QColor(palette.color(QPalette.ColorRole.Mid))
            line.setAlpha(120)
            painter.setPen(QPen(line, 1))
            painter.drawLine(0, self.height() - 1, self.width(), self.height() - 1)
        finally:
            painter.end()


class ToolWindowFrame(QWidget):
    """Tool window container with a header and subtle 1px frame."""

    sig_collapse_requested = Signal()

    def __init__(self, title: str, content: QWidget, parent: QWidget | None = None):
        super().__init__(parent)
        self._content = content
        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        self.header = ToolWindowHeader(title, self)
        self.header.sig_collapse_requested.connect(self.sig_collapse_requested)
        layout.addWidget(self.header)
        content.setParent(self)
        layout.addWidget(content, 1)
        self.setTitle = self.set_title = self.header.set_title

    def content_widget(self) -> QWidget:
        return self._content

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        try:
            palette = self.palette()
            border = QColor(palette.color(QPalette.ColorRole.Mid))
            border.setAlpha(110)
            painter.fillRect(self.rect(), QColor(palette.color(QPalette.ColorRole.Window)))
            painter.setPen(QPen(border, 1))
            painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        finally:
            painter.end()


def _contains_cjk(text: str) -> bool:
    for ch in text:
        code = ord(ch)
        if (
            0x3040 <= code <= 0x30FF
            or 0x3400 <= code <= 0x4DBF
            or 0x4E00 <= code <= 0x9FFF
            or 0xAC00 <= code <= 0xD7AF
            or 0xF900 <= code <= 0xFAFF
        ):
            return True
    return False


class ToolWindowStripButton(QToolButton):
    """Vertical tool window button on the left/right edge."""

    def __init__(self, title: str, *, side: str = "left", parent: QWidget | None = None):
        super().__init__(parent)
        self._title = title
        self._side = side
        self._hover = False
        self.setCheckable(True)
        self.setFixedWidth(26)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(self.tr("显示/隐藏{t}").format(t=title))
        self.setAccessibleName(title)

    def set_title(self, title: str) -> None:
        self._title = title
        self.setToolTip(self.tr("显示/隐藏{t}").format(t=title))
        self.setAccessibleName(title)
        self.update()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(26, 96)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        try:
            palette = self.palette()
            checked = self.isChecked()
            if checked:
                background = QColor(palette.color(QPalette.ColorRole.AlternateBase))
            elif self._hover:
                background = QColor(palette.color(QPalette.ColorRole.Button))
            else:
                background = QColor(palette.color(QPalette.ColorRole.Window))
            painter.fillRect(self.rect(), background)

            line = QColor(palette.color(QPalette.ColorRole.Mid))
            line.setAlpha(120)
            painter.setPen(QPen(line, 1))
            if self._side == "left":
                painter.drawLine(self.width() - 1, 0, self.width() - 1, self.height())
            else:
                painter.drawLine(0, 0, 0, self.height())
            if checked:
                accent = QColor(palette.color(QPalette.ColorRole.Highlight))
                painter.fillRect(
                    0 if self._side == "left" else self.width() - 3,
                    0,
                    3,
                    self.height(),
                    accent,
                )

            text_color = QColor(
                palette.color(
                    QPalette.ColorRole.Highlight if checked else QPalette.ColorRole.WindowText
                )
            )
            if not checked:
                text_color.setAlpha(210 if self._hover else 165)
            painter.setPen(text_color)
            font = self.font()
            font.setBold(checked)
            title = str(self._title)
            if not title:
                return
            if _contains_cjk(title):
                lines = [ch for ch in title]
                available_h = max(1, self.height() - 8)
                # Stack upright glyphs top-to-bottom (CJK-style vertical label);
                # shrink the font only when the available strip is too short.
                point_size = font.pointSizeF()
                if point_size <= 0:
                    point_size = 10.0
                min_point = 6.0
                spacing = 1.0
                while True:
                    font.setPointSizeF(point_size)
                    painter.setFont(font)
                    metrics = painter.fontMetrics()
                    line_h = metrics.height() + spacing
                    total_h = sum(line_h * (0.5 if ch.isspace() else 1.0) for ch in lines)
                    if total_h <= available_h or point_size <= min_point:
                        break
                    point_size = max(min_point, point_size - 0.5)
                total_h = sum(line_h * (0.5 if ch.isspace() else 1.0) for ch in lines)
                y = (self.height() - total_h) / 2.0
                for ch in lines:
                    cell_h = line_h * (0.5 if ch.isspace() else 1.0)
                    if not ch.isspace():
                        painter.drawText(
                            QRectF(0.0, y, float(self.width()), line_h),
                            Qt.AlignmentFlag.AlignCenter,
                            ch,
                        )
                    y += cell_h
            else:
                # Latin scripts read left-to-right: rotate the whole label as a
                # line instead of stacking upright characters top-to-bottom.
                painter.save()
                try:
                    painter.translate(self.width() / 2.0, self.height() / 2.0)
                    painter.rotate(90.0)
                    available_w = max(1.0, self.height() - 8.0)
                    point_size = font.pointSizeF()
                    if point_size <= 0:
                        point_size = 10.0
                    min_point = 6.0
                    while True:
                        font.setPointSizeF(point_size)
                        painter.setFont(font)
                        if (
                            painter.fontMetrics().horizontalAdvance(title) <= available_w
                            or point_size <= min_point
                        ):
                            break
                        point_size = max(min_point, point_size - 0.5)
                    painter.drawText(
                        QRectF(
                            -self.height() / 2.0,
                            -self.width() / 2.0,
                            float(self.height()),
                            float(self.width()),
                        ),
                        Qt.AlignmentFlag.AlignCenter,
                        title,
                    )
                finally:
                    painter.restore()
        finally:
            painter.end()


class _BottomToolButton(QToolButton):
    def __init__(self, text: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._hover = False
        self.setCheckable(True)
        self.setAutoRaise(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(26)
        self.setText(text)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def sizeHint(self) -> QSize:  # noqa: N802
        metrics = self.fontMetrics()
        return QSize(max(52, metrics.horizontalAdvance(self.text()) + 26), 26)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        try:
            palette = self.palette()
            checked = self.isChecked()
            if checked:
                background = QColor(palette.color(QPalette.ColorRole.AlternateBase))
            elif self._hover:
                background = QColor(palette.color(QPalette.ColorRole.Button))
            else:
                background = QColor(palette.color(QPalette.ColorRole.Window))
            painter.fillRect(self.rect(), background)
            if checked:
                accent = QColor(palette.color(QPalette.ColorRole.Highlight))
                painter.fillRect(0, self.height() - 2, self.width(), 2, accent)
            text_color = QColor(
                palette.color(
                    QPalette.ColorRole.Highlight if checked else QPalette.ColorRole.WindowText
                )
            )
            if not checked:
                text_color.setAlpha(215 if self._hover else 175)
            painter.setPen(text_color)
            font = self.font()
            font.setBold(checked)
            painter.setFont(font)
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text())
        finally:
            painter.end()


class _BottomHeader(QWidget):
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        try:
            palette = self.palette()
            painter.fillRect(
                self.rect(), QColor(palette.color(QPalette.ColorRole.AlternateBase))
            )
            line = QColor(palette.color(QPalette.ColorRole.Mid))
            line.setAlpha(120)
            painter.setPen(QPen(line, 1))
            painter.drawLine(0, self.height() - 1, self.width(), self.height() - 1)
        finally:
            painter.end()


class BottomToolWindow(QWidget):
    """Unified bottom tool window with tab buttons and collapsible content."""

    sig_tab_changed = Signal(str)
    sig_collapsed_changed = Signal(bool)
    sig_hide_requested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("bottom_tool_window")
        self._buttons: dict[str, _BottomToolButton] = {}
        self._tabs: dict[str, QWidget] = {}
        self._titles: dict[str, str] = {}
        self._base_titles: dict[str, str] = {}
        self._active_id: str | None = None
        self._collapsed = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.header = _BottomHeader(self)
        self.header.setFixedHeight(28)
        header_layout = QHBoxLayout(self.header)
        header_layout.setContentsMargins(4, 0, 4, 0)
        header_layout.setSpacing(1)
        self._tab_layout = header_layout
        header_layout.addStretch(1)
        self.collapse_button = QToolButton(self.header)
        self.collapse_button.setText("▾")
        self.collapse_button.setAutoRaise(True)
        self.collapse_button.setFixedSize(22, 22)
        self.collapse_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.collapse_button.setToolTip(self.tr("折叠底部面板"))
        self.collapse_button.setAccessibleName(self.tr("折叠底部面板"))
        self.hide_button = QToolButton(self.header)
        self.hide_button.setText("×")
        self.hide_button.setAutoRaise(True)
        self.hide_button.setFixedSize(22, 22)
        self.hide_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hide_button.setToolTip(self.tr("隐藏底部面板"))
        self.hide_button.setAccessibleName(self.tr("隐藏底部面板"))
        header_layout.addWidget(self.collapse_button)
        header_layout.addWidget(self.hide_button)
        layout.addWidget(self.header)

        self.stack = QStackedWidget(self)
        layout.addWidget(self.stack, 1)

        self.collapse_button.clicked.connect(self._toggle_collapsed)
        self.hide_button.clicked.connect(self.sig_hide_requested.emit)
        self.set_collapsed(True)

    def add_tab(self, tab_id: str, title: str, widget: QWidget) -> None:
        button = _BottomToolButton(title, self.header)
        button.clicked.connect(lambda _checked=False, tid=tab_id: self._on_button_clicked(tid))
        insert_index = len(self._buttons)
        self._tab_layout.insertWidget(insert_index, button)
        self._buttons[tab_id] = button
        self._titles[tab_id] = title
        self._base_titles[tab_id] = title
        self._tabs[tab_id] = widget
        widget.setParent(self.stack)
        self.stack.addWidget(widget)
        if self._active_id is None:
            self.set_active_tab(tab_id)

    def tab_ids(self) -> list[str]:
        return list(self._buttons.keys())

    def active_tab(self) -> str | None:
        return self._active_id

    def set_active_tab(self, tab_id: str) -> None:
        if tab_id not in self._buttons:
            return
        self._active_id = tab_id
        self.stack.setCurrentWidget(self._tabs[tab_id])
        self._sync_checks()
        self.sig_tab_changed.emit(tab_id)

    def set_tab_text(self, tab_id: str, title: str) -> None:
        button = self._buttons.get(tab_id)
        if button is None:
            return
        self._titles[tab_id] = title
        self._base_titles[tab_id] = title
        button.setText(title)
        button.updateGeometry()

    def set_tab_badge(self, tab_id: str, count: int) -> None:
        base_title = self._base_titles.get(tab_id)
        button = self._buttons.get(tab_id)
        if base_title is None or button is None:
            return
        title = base_title if count <= 0 else f"{base_title} ({count})"
        self._titles[tab_id] = title
        button.setText(title)
        button.updateGeometry()

    def _on_button_clicked(self, tab_id: str) -> None:
        if self._collapsed:
            self.set_active_tab(tab_id)
            self.set_collapsed(False)
        elif tab_id == self._active_id:
            self.set_collapsed(True)
        else:
            self.set_active_tab(tab_id)

    def _toggle_collapsed(self) -> None:
        self.set_collapsed(not self._collapsed)

    def is_collapsed(self) -> bool:
        return self._collapsed

    def _sync_checks(self) -> None:
        for tid, button in self._buttons.items():
            button.setChecked((not self._collapsed) and tid == self._active_id)

    def set_collapsed(self, collapsed: bool) -> None:
        collapsed = bool(collapsed)
        if collapsed == self._collapsed:
            self._sync_checks()
            return
        self._collapsed = collapsed
        self.stack.setVisible(not collapsed)
        self.collapse_button.setText("▴" if collapsed else "▾")
        tooltip = self.tr("展开底部面板") if collapsed else self.tr("折叠底部面板")
        self.collapse_button.setToolTip(tooltip)
        self.collapse_button.setAccessibleName(tooltip)
        if collapsed:
            self.setMaximumHeight(self.header.maximumHeight())
        else:
            self.setMaximumHeight(16777215)
        self._sync_checks()
        self.updateGeometry()
        self.sig_collapsed_changed.emit(collapsed)

    def header_height(self) -> int:
        return int(self.header.maximumHeight())
