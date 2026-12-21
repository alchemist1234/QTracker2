"""Color swatch and gradient widgets for legacy settings dialogs."""

from typing import Union, List

from PySide6.QtCore import Qt, Signal, QPropertyAnimation
from PySide6.QtGui import QBrush, QPainter, QPixmap, QMouseEvent, QColor, QLinearGradient
from PySide6.QtWidgets import QLabel, QWidget, QHBoxLayout, QListView, QSizePolicy, QSpacerItem

from src.model.models import GradientColor


class ColorLabel(QLabel):
    """
    色块标签
    """
    clicked = Signal(QMouseEvent)

    def __init__(self, parent=None):
        super(ColorLabel, self).__init__(parent=parent)
        self.brush = QBrush()
        self.brush.setStyle(Qt.BrushStyle.SolidPattern)
        self.painter = QPainter()
        self._colors = []

    @property
    def colors(self) -> List[QColor]:
        """
        当前颜色
        :return: 颜色列表
        """
        return self._colors

    def set_color(self, colors: Union[List[QColor], QColor]) -> None:
        """
        设置颜色并更新显示
        :param colors: 需要更新的颜色
        """
        if not isinstance(colors, list):
            colors = [colors]
        self._colors = colors
        size = len(colors)
        base_color_width = int(self.width() / size)
        base_color_width = 1 if base_color_width < 1 else base_color_width
        unfilled_width = self.width() - base_color_width * size
        pixmap = QPixmap(self.width(), self.height())
        filled_width = 0
        self.painter.begin(pixmap)
        for color in colors:
            color_width = base_color_width
            if unfilled_width > 0:
                color_width += 1
                unfilled_width -= 1
            self.brush.setColor(color)
            self.painter.fillRect(filled_width, 0, color_width, self.height(), self.brush)
            filled_width += color_width
        self.painter.end()
        self.setPixmap(pixmap)

    def mousePressEvent(self, ev: QMouseEvent) -> None:
        """
        标签点击事件
        :param ev: QMouseEvent
        """
        self.clicked.emit(ev)
        super(ColorLabel, self).mousePressEvent(ev)


class Ui_ColorItem(object):
    def __init__(self, parent: QWidget, color: QColor, height: int):
        """
        ListWidget中用来显示颜色的Item UI
        :param parent: 父对象
        :param color: 颜色
        :param height: 色块高度
        """
        margin = 4
        self.layout = QHBoxLayout(parent)
        self.layout.setContentsMargins(margin, margin, margin, margin)
        self.layout.setSpacing(margin)
        self.color_name = QColor(color).name()
        self.lb_color = ColorLabel(parent)
        self.lb_color.setFixedSize(64, height - 2 * margin)
        self.lb_color.set_color([color])
        self.lb_color_name = QLabel(parent)
        self.lb_color_name.setText(self.color_name)
        self.layout.addWidget(self.lb_color)
        self.layout.addWidget(self.lb_color_name)
        self.layout.addItem(QSpacerItem(20, height, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding))


class ColorItem(QWidget):
    def __init__(self, parent: QListView, color: QColor, height: int):
        """
        ListWidget中用来显示颜色的Item
        :param parent: ListWidget父对象
        :param color: 颜色
        :param height: 色块高度
        """
        super().__init__(parent)
        self.ui = Ui_ColorItem(self, color, height)
        self.color = color
        self.color_name = QColor(color).name()

    def update_color(self, color: QColor) -> None:
        """
        更新颜色
        :param color: 颜色
        """
        self.color = color
        self.color_name = QColor(color).name()
        self.ui.lb_color.set_color(color)
        self.ui.lb_color_name.setText(self.color_name)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        """
        双击事件
        :param event: QMouseEvent
        """
        self.parent().mouseDoubleClickEvent(event)


class GradientLabel(QLabel):
    clicked = Signal(QMouseEvent)
    max_interpolated_duration = 1000

    def __init__(self, parent=None):
        super(GradientLabel, self).__init__(parent=parent)
        self.brush = QBrush()
        self.brush.setStyle(Qt.BrushStyle.LinearGradientPattern)
        self.painter = QPainter()
        self.interpolated = QPropertyAnimation()
        self._colors = []
        self.__init_interpolated()

    @property
    def colors(self) -> List[GradientColor]:
        return self._colors

    def __init_interpolated(self):
        self.interpolated = QPropertyAnimation()
        self.interpolated.setDuration(self.max_interpolated_duration)

    def get_color_at(self, pos: float):
        real_pos = max(pos, 0)
        real_pos = min(real_pos, 1)
        self.interpolated.setCurrentTime(int(real_pos * self.max_interpolated_duration))
        return self.interpolated.currentValue()

    def set_gradient(self, gradient_colors: Union[List[GradientColor], GradientColor]) -> None:
        if not isinstance(gradient_colors, list):
            gradient_colors = [gradient_colors]
        self._colors = gradient_colors
        self.interpolated = QPropertyAnimation()
        gradient = QLinearGradient(0, 0, self.width(), 0)
        for gradient_color in gradient_colors:
            self.interpolated.setKeyValueAt(gradient_color.pos, gradient_color.color)
            gradient.setColorAt(gradient_color.pos, gradient_color.color)
        self.brush = QBrush(gradient)
        pixmap = QPixmap(self.width(), self.height())
        self.painter.begin(pixmap)
        self.painter.setBrush(self.brush)
        self.painter.drawRect(0, 0, self.width(), self.height())
        self.painter.end()
        self.setPixmap(pixmap)

    def mousePressEvent(self, ev: QMouseEvent) -> None:
        self.clicked.emit(ev)
        super(GradientLabel, self).mousePressEvent(ev)


class Ui_GradientItem(object):
    def __init__(self, parent: QWidget, gradient_color: GradientColor, height: int):
        """
        ListWidget中用来显示颜色的Item UI
        :param parent: 父对象
        :param gradient_color: 颜色
        :param height: 色块高度
        """
        margin = 4
        self.layout = QHBoxLayout(parent)
        self.layout.setContentsMargins(margin, margin, margin, margin)
        self.layout.setSpacing(margin)
        self.lb_pos = QLabel()
        self.lb_pos.setText(str(gradient_color.pos))
        self.color_name = QColor(gradient_color.color).name()
        self.lb_color = GradientLabel(parent)
        self.lb_color.setFixedSize(64, height - 2 * margin)
        self.lb_color.set_gradient([gradient_color])
        self.lb_color_name = QLabel(parent)
        self.lb_color_name.setText(self.color_name)
        self.layout.addWidget(self.lb_pos)
        self.layout.addWidget(self.lb_color)
        self.layout.addWidget(self.lb_color_name)
        self.layout.addItem(QSpacerItem(20, height, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding))


class GradientItem(QWidget):
    def __init__(self, parent: QListView, gradient_color: GradientColor, height: int):
        """
        ListWidget中用来显示颜色的Item
        :param parent: ListWidget父对象
        :param gradient_color: 颜色
        :param height: 色块高度
        """
        super().__init__(parent)
        self.ui = Ui_GradientItem(self, gradient_color, height)
        self.gradient_color = gradient_color
        self.color_name = QColor(gradient_color.color).name()

    def update_color(self, gradient_color: GradientColor) -> None:
        """
        更新颜色
        :param gradient_color: 颜色
        """
        self.gradient_color = gradient_color
        self.color_name = QColor(gradient_color.color).name()
        self.ui.lb_color.set_gradient(gradient_color)
        self.ui.lb_color_name.setText(self.color_name)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        """
        双击事件
        :param event: QMouseEvent
        """
        self.parent().mouseDoubleClickEvent(event)


