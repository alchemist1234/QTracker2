"""Qt rendering layer shared by the on-screen canvas and offscreen export.

This package only imports PySide6.QtGui (never QtWidgets) so offscreen rendering
can run inside worker threads.
"""

from qtracker.render.qpainter_backend import (
    DEFAULT_FONT_FALLBACKS,
    ResolvedFonts,
    paint_display_list,
    render_offscreen,
    resolve_fonts,
    resolve_fonts_for_display_list,
    resolve_ui_font,
)

__all__ = [
    "DEFAULT_FONT_FALLBACKS",
    "ResolvedFonts",
    "paint_display_list",
    "render_offscreen",
    "resolve_fonts",
    "resolve_fonts_for_display_list",
    "resolve_ui_font",
]
