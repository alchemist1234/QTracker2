"""Layout helpers for display lists: text estimation and nice scale bar lengths."""

from __future__ import annotations

import math


def estimate_text_size(text: str, font_size_pt: float) -> tuple[float, float]:
    """Estimate rendered text box in image pixels (matches core label boundary rules)."""
    width = len(str(text)) * float(font_size_pt) * 0.62 + 2.0
    height = float(font_size_pt) * 1.2
    return width, height


def nice_number(value: float) -> float:
    """Largest 1/2/5 * 10^n value not greater than ``value``."""
    if value <= 0:
        return 0.0
    exponent = math.floor(math.log10(value))
    fraction = value / (10.0 ** exponent)
    if fraction >= 5.0:
        nice = 5.0
    elif fraction >= 2.0:
        nice = 2.0
    else:
        nice = 1.0
    return nice * (10.0 ** exponent)


def nice_scale_bar_length(
    target_px: float, px_per_um: float | None = None
) -> tuple[float, str]:
    """Choose a nice physical/pixel length not exceeding ``target_px``.

    Returns ``(length_px, label)`` where label uses µm when calibrated.
    """
    if target_px <= 0:
        raise ValueError(f"target_px 必须大于 0: {target_px}")
    if px_per_um is not None and px_per_um > 0:
        target_um = target_px / float(px_per_um)
        value_um = nice_number(target_um)
        if value_um <= 0:
            value_um = target_um
        length_px = value_um * float(px_per_um)
        return length_px, f"{value_um:g} µm"
    length_px = nice_number(target_px)
    return length_px, f"{length_px:g} px"
