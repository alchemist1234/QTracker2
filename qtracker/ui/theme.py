"""Light/dark/system theme application using Fusion style and palettes."""

from __future__ import annotations

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPalette, QPixmap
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
    _set_disabled_text(palette, DISABLED_TEXT_DARK)
    return palette


def apply_theme(app: QApplication, mode: str = "system") -> str:
    """Apply theme and return the resolved mode ('light' or 'dark')."""
    if app is None:
        return "light"
    mode = str(mode or "system")
    dark = mode == "dark" or (mode == "system" and _is_dark_system(app))
    try:
        app.setStyle(_ThemeStyle())
    except Exception:
        try:
            app.setStyle("Fusion")
        except Exception:
            pass
    app.setPalette(_dark_palette() if dark else _light_palette())
    return "dark" if dark else "light"


def canvas_background_color(mode: str = "system") -> QColor:
    return CANVAS_BACKGROUND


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
            try:
                old.deleteLater()
            except Exception:
                pass
    watcher = SystemThemeWatcher(app, mode)
    setattr(app, "_theme_watcher", watcher)
    return watcher
