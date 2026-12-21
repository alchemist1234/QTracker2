"""Compatibility shim: color controls now live in ``color_widgets.py``."""

from src.view.color_widgets import (
    ColorItem,
    ColorLabel,
    GradientItem,
    GradientLabel,
    Ui_ColorItem,
    Ui_GradientItem,
)

__all__ = [
    "ColorItem",
    "ColorLabel",
    "GradientItem",
    "GradientLabel",
    "Ui_ColorItem",
    "Ui_GradientItem",
]
