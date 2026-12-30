"""Font fallback resolution shared by UI and export."""

from __future__ import annotations

import contextlib

from PySide6.QtGui import QFont

from qtracker.render import DEFAULT_FONT_FALLBACKS, resolve_ui_font


def resolve_font_family(requested: str = "", fallbacks=None) -> str:
    chain = list(fallbacks) if fallbacks else list(DEFAULT_FONT_FALLBACKS)
    font = resolve_ui_font(requested, chain)
    return font.family() or (chain[0] if chain else "Arial")


def resolve_ui_font_for(family: str = "", fallbacks=None) -> QFont:
    chain = list(fallbacks) if fallbacks else list(DEFAULT_FONT_FALLBACKS)
    return resolve_ui_font(family, chain)


def apply_default_font(app, family: str = "") -> str:
    chosen = resolve_font_family(family)
    if app is not None:
        font = QFont(chosen)
        font.setPointSize(10)
        with contextlib.suppress(Exception):
            app.setFont(font)
    return chosen
