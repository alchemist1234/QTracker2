"""Light/dark/system theme application using Fusion style and palettes."""

from __future__ import annotations

import contextlib

from PySide6.QtCore import QLineF, QObject, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QIcon,
    QIconEngine,
    QImage,
    QPainter,
    QPalette,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QApplication, QProxyStyle, QStyleOption

SEMANTIC_COLORS = {
    "accent": "#3d8bfd",
    "success": "#2da44e",
    "warning": "#c98a00",
    "danger": "#d1242f",
    "canvas_bg": "#202020",
}
CANVAS_BACKGROUND = QColor("#202020")

# 禁用态图标颜色：比默认生成的深灰色更浅，和正常图标区分更明显。
DISABLED_ICON_LIGHT = QColor(176, 176, 184)
DISABLED_ICON_DARK = QColor(86, 86, 96)
DISABLED_TEXT_LIGHT = QColor(154, 154, 162)
DISABLED_TEXT_DARK = QColor(120, 120, 132)


class _ThemeStyle(QProxyStyle):
    """Fusion style with lighter generated pixmaps for disabled icons."""

    def __init__(self):
        super().__init__("Fusion")

    def generatedIconPixmap(self, iconMode, pixmap, opt):  # noqa: N802
        if iconMode != QIcon.Mode.Disabled or pixmap.isNull():
            return super().generatedIconPixmap(iconMode, pixmap, opt)
        palette = opt.palette if isinstance(opt, QStyleOption) else QApplication.palette()
        dark = palette.color(QPalette.ColorRole.Window).lightness() < 128
        color = DISABLED_ICON_DARK if dark else DISABLED_ICON_LIGHT
        image = pixmap.toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        painter = QPainter(image)
        try:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
            painter.fillRect(image.rect(), color)
        finally:
            painter.end()
        result = QPixmap.fromImage(image)
        result.setDevicePixelRatio(pixmap.devicePixelRatio())
        return result


def _is_dark_system(app: QApplication) -> bool:
    try:
        hints = app.styleHints()
        scheme = hints.colorScheme()
        if hasattr(scheme, "name"):
            return "Dark" in scheme.name
        return int(scheme) == 2
    except Exception:
        return False


def _set_disabled_text(palette: QPalette, color: QColor) -> None:
    for role in (
        QPalette.ColorRole.WindowText,
        QPalette.ColorRole.Text,
        QPalette.ColorRole.ButtonText,
        QPalette.ColorRole.ToolTipText,
    ):
        palette.setColor(QPalette.ColorGroup.Disabled, role, color)


def _light_palette() -> QPalette:
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(245, 245, 247))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(24, 24, 27))
    palette.setColor(QPalette.ColorRole.Base, QColor(255, 255, 255))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(238, 238, 242))
    palette.setColor(QPalette.ColorRole.Text, QColor(24, 24, 27))
    palette.setColor(QPalette.ColorRole.Button, QColor(236, 236, 240))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(24, 24, 27))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(61, 139, 253))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(255, 255, 255))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(255, 255, 220))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(0, 0, 0))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(138, 138, 148))
    _set_disabled_text(palette, DISABLED_TEXT_LIGHT)
    return palette


def _dark_palette() -> QPalette:
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(37, 37, 40))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(235, 235, 238))
    palette.setColor(QPalette.ColorRole.Base, QColor(27, 27, 30))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(45, 45, 50))
    palette.setColor(QPalette.ColorRole.Text, QColor(235, 235, 238))
    palette.setColor(QPalette.ColorRole.Button, QColor(52, 52, 58))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(235, 235, 238))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(61, 139, 253))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(255, 255, 255))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(45, 45, 52))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(235, 235, 238))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(150, 150, 162))
    _set_disabled_text(palette, DISABLED_TEXT_DARK)
    return palette


def _refresh_widget_styles(app: QApplication) -> None:
    """Re-polish widgets so palette changes reach stylesheet descendants.

    Qt widgets styled through an ancestor stylesheet (e.g. ToolSplitter's
    handle rules) keep the resolved palette from the previous theme until
    they are unpolished and polished again. Re-polish the whole tree after
    every palette change and mark each widget dirty for repaint.
    """
    for widget in list(app.allWidgets()):
        try:
            style = widget.style()
            style.unpolish(widget)
            style.polish(widget)
        except Exception:
            continue
        try:
            widget.update()
        except TypeError:
            # QAbstractItemView.update takes a QModelIndex argument.
            with contextlib.suppress(Exception):
                widget.viewport().update()
        except Exception:
            pass


def apply_theme(app: QApplication, mode: str = "system") -> str:
    """Apply theme and return the resolved mode ('light' or 'dark')."""
    if app is None:
        return "light"
    mode = str(mode or "system")
    dark = mode == "dark" or (mode == "system" and _is_dark_system(app))
    if not getattr(app, "_qtracker_theme_style_installed", False):
        try:
            app.setStyle(_ThemeStyle())
            app._qtracker_theme_style_installed = True
        except Exception:
            try:
                app.setStyle("Fusion")
                app._qtracker_theme_style_installed = True
            except Exception:
                pass
    app.setPalette(_dark_palette() if dark else _light_palette())
    _ICON_PIXMAPS.clear()
    _refresh_widget_styles(app)
    return "dark" if dark else "light"


def canvas_background_color(mode: str = "system") -> QColor:
    return CANVAS_BACKGROUND


_ICON_SOURCES: dict[str, tuple[QImage, bool]] = {}
_ICON_PIXMAPS: dict[tuple, QPixmap] = {}


def _icon_source(name: str) -> tuple[QImage, bool]:
    """Return the source image and whether it is a monochrome mask."""
    cached = _ICON_SOURCES.get(name)
    if cached is not None:
        return cached
    image = QImage(f":/icon/{name}")
    monochrome = False
    if not image.isNull():
        monochrome = True
        for y in range(image.height()):
            for x in range(image.width()):
                color = image.pixelColor(x, y)
                if color.alpha() < 16:
                    continue
                if max(color.red(), color.green(), color.blue()) - min(color.red(), color.green(), color.blue()) > 24:
                    monochrome = False
                    break
            if not monochrome:
                break
    result = (image, monochrome)
    _ICON_SOURCES[name] = result
    return result


def _icon_color(mode: QIcon.Mode) -> QColor:
    palette = QApplication.palette()
    dark = palette.color(QPalette.ColorRole.Window).lightness() < 128
    if mode == QIcon.Mode.Disabled:
        return QColor(DISABLED_ICON_DARK if dark else DISABLED_ICON_LIGHT)
    if mode == QIcon.Mode.Selected:
        return palette.color(QPalette.ColorRole.HighlightedText)
    return palette.color(QPalette.ColorRole.WindowText)


class _ThemedIconEngine(QIconEngine):
    """Tints monochrome line icons with the active palette at paint time."""

    def __init__(self, name: str):
        super().__init__()
        self._name = str(name)

    def clone(self) -> QIconEngine:  # noqa: N802
        return _ThemedIconEngine(self._name)

    def iconName(self) -> str:  # noqa: N802
        return f":/icon/{self._name}"

    def availableSizes(self, mode=QIcon.Mode.Normal, state=QIcon.State.Off):  # noqa: N802
        return [QSize(size, size) for size in (16, 18, 20, 24, 32, 48, 64)]

    def pixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QPixmap:  # noqa: N802
        source, monochrome = _icon_source(self._name)
        if source.isNull():
            return QPixmap()
        width = max(1, int(size.width()))
        height = max(1, int(size.height()))
        color = _icon_color(mode) if monochrome else None
        cache_key = (self._name, width, height, mode.value, color.name() if color else "")
        cached = _ICON_PIXMAPS.get(cache_key)
        if cached is not None:
            return cached
        scaled = source.scaled(
            width,
            height,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        ).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        if monochrome:
            painter = QPainter(scaled)
            try:
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
                painter.fillRect(scaled.rect(), color)
            finally:
                painter.end()
        pixmap = QPixmap.fromImage(scaled)
        _ICON_PIXMAPS[cache_key] = pixmap
        return pixmap

    def paint(self, painter: QPainter, rect, mode: QIcon.Mode, state: QIcon.State) -> None:  # noqa: N802
        pixmap = self.pixmap(rect.size().toSize(), mode, state)
        if not pixmap.isNull():
            painter.drawPixmap(rect.topLeft(), pixmap)


class _VectorIconEngine(QIconEngine):
    """Small monochrome vector glyphs for loop modes and range endpoints."""

    def __init__(self, name: str):
        super().__init__()
        self._name = str(name)

    def clone(self) -> QIconEngine:  # noqa: N802
        return _VectorIconEngine(self._name)

    def iconName(self) -> str:  # noqa: N802
        return f"vector://{self._name}"

    def availableSizes(self, mode=QIcon.Mode.Normal, state=QIcon.State.Off):  # noqa: N802
        return [QSize(size, size) for size in (16, 18, 20, 24, 32, 48, 64)]

    def pixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QPixmap:  # noqa: N802
        width = max(1, int(size.width()))
        height = max(1, int(size.height()))
        color = _icon_color(mode)
        cache_key = ("vector", self._name, width, height, mode.value, color.name())
        cached = _ICON_PIXMAPS.get(cache_key)
        if cached is not None:
            return cached
        if self._name in ("loop_off", "loop_selected"):
            base = _ThemedIconEngine("loop").pixmap(size, mode, state)
            pixmap = QPixmap(base) if not base.isNull() else QPixmap(width, height)
            if base.isNull():
                pixmap.fill(Qt.GlobalColor.transparent)
        else:
            pixmap = QPixmap(width, height)
            pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            if self._name == "loop_off":
                painter.setPen(
                    QPen(color, max(1.4, min(width, height) * 0.09), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
                )
                painter.drawLine(QLineF(width * 0.2, height * 0.2, width * 0.8, height * 0.8))
            elif self._name == "loop_selected":
                painter.setPen(
                    QPen(color, max(1.3, min(width, height) * 0.08), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
                )
                painter.drawLine(QLineF(width * 0.3, height * 0.5, width * 0.7, height * 0.5))
                painter.drawLine(QLineF(width * 0.3, height * 0.38, width * 0.3, height * 0.62))
                painter.drawLine(QLineF(width * 0.7, height * 0.38, width * 0.7, height * 0.62))
            elif self._name in ("range_start", "range_end"):
                start = self._name == "range_start"
                bar_x = width * (0.34 if start else 0.66)
                edge_x = width * (0.68 if start else 0.32)
                painter.setPen(
                    QPen(
                        color,
                        max(1.6, min(width, height) * 0.11),
                        Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap,
                        Qt.PenJoinStyle.RoundJoin,
                    )
                )
                painter.drawLine(QLineF(bar_x, height * 0.16, bar_x, height * 0.84))
                painter.drawLine(QLineF(bar_x, height * 0.18, edge_x, height * 0.18))
                painter.drawLine(QLineF(bar_x, height * 0.82, edge_x, height * 0.82))
        finally:
            painter.end()
        _ICON_PIXMAPS[cache_key] = pixmap
        return pixmap

    def paint(self, painter: QPainter, rect, mode: QIcon.Mode, state: QIcon.State) -> None:  # noqa: N802
        pixmap = self.pixmap(rect.size().toSize(), mode, state)
        if not pixmap.isNull():
            painter.drawPixmap(rect.topLeft(), pixmap)


def themed_icon(name: str) -> QIcon:
    """Create an application icon that follows the current light/dark theme."""
    if name in ("loop_off", "loop_selected", "range_start", "range_end"):
        return QIcon(_VectorIconEngine(name))
    return QIcon(_ThemedIconEngine(name))


class SystemThemeWatcher(QObject):
    """Re-apply theme when the OS colour scheme changes (system mode)."""

    sig_theme_changed = Signal(str)

    def __init__(self, app: QApplication, mode: str = "system", parent: QObject | None = None):
        super().__init__(parent)
        self._app = app
        self._mode = str(mode or "system")
        try:
            hints = app.styleHints()
            if hasattr(hints, "colorSchemeChanged"):
                hints.colorSchemeChanged.connect(self._on_system_changed)
        except Exception:
            pass

    def set_mode(self, mode: str) -> None:
        self._mode = str(mode or "system")

    def _on_system_changed(self, *_args) -> None:
        if self._mode != "system":
            return
        try:
            resolved = apply_theme(self._app, "system")
            self.sig_theme_changed.emit(resolved)
        except Exception:
            pass


def install_system_theme_watcher(app: QApplication, mode: str) -> SystemThemeWatcher | None:
    if app is None:
        return None
    old = getattr(app, "_theme_watcher", None)
    if old is not None:
        try:
            old.set_mode(mode)
            return old
        except Exception:
            with contextlib.suppress(Exception):
                old.deleteLater()
    watcher = SystemThemeWatcher(app, mode)
    app._theme_watcher = watcher
    return watcher
