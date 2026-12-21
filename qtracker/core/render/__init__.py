"""Platform-independent rendering data structures."""

from qtracker.core.render.display_list import (
    DisplayList,
    DrawLabel,
    DrawLine,
    DrawPoint,
    DrawPolyline,
    DrawRect,
    DrawScaleBar,
    Primitive,
    ViewState,
    build_display_list,
    interpolate_gradient,
    prepare_gradient,
    sample_gradient,
)
from qtracker.core.render.layout import (
    estimate_text_size,
    nice_number,
    nice_scale_bar_length,
)
from qtracker.core.util import (
    hex_to_rgb,
    hex_to_rgba,
    normalize_hex_color,
    rgb_to_hex,
    rgba_to_hex,
)

__all__ = [
    "DisplayList",
    "DrawLabel",
    "DrawLine",
    "DrawPoint",
    "DrawPolyline",
    "DrawRect",
    "DrawScaleBar",
    "Primitive",
    "ViewState",
    "build_display_list",
    "estimate_text_size",
    "interpolate_gradient",
    "prepare_gradient",
    "sample_gradient",
    "nice_number",
    "nice_scale_bar_length",
    "hex_to_rgb",
    "hex_to_rgba",
    "normalize_hex_color",
    "rgb_to_hex",
    "rgba_to_hex",
]
