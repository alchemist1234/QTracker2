"""Bridge legacy QSettings-style display settings to core DisplaySettings."""

from __future__ import annotations

from fractions import Fraction

from PySide6.QtGui import QColor, QFont

from qtracker.core.models import Calibration, VideoMeta
from qtracker.core.params import DisplaySettings, GradientStop, default_speed_gradient
from qtracker.core.timebase import TimeBase

_FRAME_POS = ("left_top", "left_bottom", "right_top", "right_bottom")


def _color_to_hex(value, fallback: str) -> str:
    try:
        if isinstance(value, QColor):
            color = value
        else:
            color = QColor(value)
        if not color.isValid():
            return fallback
        if color.alpha() == 255:
            return color.name(QColor.NameFormat.HexRgb).upper()
        return color.name(QColor.NameFormat.HexArgb).upper()
    except Exception:
        return fallback


def _color_list(value, fallback: list[str]) -> list[str]:
    try:
        values = list(value) if not isinstance(value, (str, QColor)) else [value]
    except TypeError:
        values = [value]
    result = []
    for index, item in enumerate(values):
        fb = fallback[index % len(fallback)] if fallback else "#FFFFFF"
        if isinstance(item, str) and item.startswith("#"):
            result.append(item.upper())
        else:
            result.append(_color_to_hex(item, fb))
    return result or list(fallback)


def _font_family(value, fallback: str = "") -> str:
    try:
        if isinstance(value, QFont):
            family = value.family()
        elif hasattr(value, "family"):
            family = value.family()
        elif isinstance(value, str):
            family = value
        else:
            family = str(value) if value is not None else ""
        return family or fallback
    except Exception:
        return fallback


def _value(settings, key):
    try:
        return settings.value(key)
    except Exception:
        return key.value.default_value


def _int_value(settings, key):
    try:
        return int(settings.int_value(key))
    except Exception:
        try:
            return int(_value(settings, key))
        except Exception:
            return int(key.value.default_value)


def _float_value(settings, key):
    try:
        return float(settings.float_value(key))
    except Exception:
        try:
            return float(_value(settings, key))
        except Exception:
            return float(key.value.default_value)


def _bool_value(settings, key):
    try:
        return bool(settings.boolean_value(key))
    except Exception:
        value = _value(settings, key)
        if isinstance(value, str):
            return value.lower() == "true"
        return bool(value)


def _gradient_stops(settings, key) -> list[GradientStop]:
    raw = _value(settings, key)
    try:
        values = list(raw) if not isinstance(raw, (str, bytes)) else [raw]
    except TypeError:
        values = [raw]
    stops: list[GradientStop] = []
    for item in values:
        pos = None
        color = None
        if hasattr(item, "pos") and hasattr(item, "color"):
            pos = getattr(item, "pos")
            color = getattr(item, "color")
        elif isinstance(item, (tuple, list)) and len(item) >= 2:
            pos, color = item[0], item[1]
        elif isinstance(item, dict):
            pos = item.get("pos")
            color = item.get("color")
        if pos is None or color is None:
            continue
        try:
            pos_float = min(max(0.0, float(pos)), 1.0)
        except (TypeError, ValueError):
            continue
        hex_color = _color_to_hex(color, "#FFFFFF")
        try:
            stops.append(GradientStop(pos=pos_float, color=hex_color))
        except Exception:
            continue
    return stops or default_speed_gradient()


def display_settings_from_legacy(
    settings,
    meta: VideoMeta | None = None,
    calibration: Calibration | None = None,
    timebase: TimeBase | None = None,
) -> DisplaySettings:
    """Convert legacy Settings-like object to a validated DisplaySettings.

    Legacy trajectory color thresholds are expressed in px/frame; the bridge
    multiplies by fps to render identically in px/s. Legacy UI shows all
    history, so ``trail_mode`` is mapped to ``"all"``.
    """
    from src.settings.default_settings import SettingKey

    fallback_speed = default_speed_gradient()
    particle_colors = _color_list(
        _value(settings, SettingKey.particle_color), ["#00FF00"]
    )
    mark_colors = _color_list(_value(settings, SettingKey.mark_color), ["#FF0000"])
    trajectory_colors = _color_list(
        _value(settings, SettingKey.trajectory_color), ["#0000FF"]
    )
    frame_label_colors = _color_list(
        _value(settings, SettingKey.frame_label_color), ["#0000FF"]
    )
    speed_gradient = _gradient_stops(settings, SettingKey.trajectory_speed_color)
    if not speed_gradient:
        speed_gradient = fallback_speed

    fps = 0.0
    if meta is not None and meta.fps > 0:
        fps = float(meta.fps)
    elif timebase is not None and timebase.fps > 0:
        fps = float(timebase.fps)
    elif calibration is not None and calibration.fps_override:
        fps = float(calibration.fps_override)
    if fps <= 0:
        fps = 1.0

    min_speed = float(_float_value(settings, SettingKey.min_color_speed)) * fps
    max_speed = float(_float_value(settings, SettingKey.max_color_speed)) * fps
    if max_speed <= min_speed:
        max_speed = min_speed + max(1.0, fps)

    pos_index = _int_value(settings, SettingKey.frame_label_pos)
    frame_label_pos = _FRAME_POS[pos_index] if 0 <= pos_index < len(_FRAME_POS) else "left_top"

    mark_font = _font_family(_value(settings, SettingKey.mark_font), "")
    frame_label_font = _font_family(_value(settings, SettingKey.frame_label_font), "")

    return DisplaySettings(
        show_particles=_bool_value(settings, SettingKey.show_particle),
        show_marks=_bool_value(settings, SettingKey.show_mark),
        show_trajectories=_bool_value(settings, SettingKey.show_trajectory),
        show_frame_label=_bool_value(settings, SettingKey.show_frame_label),
        show_scale_bar=False,
        particle_colors=particle_colors,
        particle_size_px=max(0.1, float(_float_value(settings, SettingKey.particle_size))),
        mark_colors=mark_colors,
        mark_size_pt=max(0.1, float(_float_value(settings, SettingKey.mark_size))),
        mark_font=mark_font,
        same_mark_color_with_particle=_bool_value(
            settings, SettingKey.same_mark_color_with_particle
        ),
        trajectory_colors=trajectory_colors,
        trajectory_width_px=max(0.1, float(_float_value(settings, SettingKey.trajectory_width))),
        same_trajectory_color_with_particle=_bool_value(
            settings, SettingKey.same_trajectory_color_with_particle
        ),
        trajectory_color_with_speed=_bool_value(
            settings, SettingKey.trajectory_color_with_speed
        ),
        speed_gradient=speed_gradient,
        min_color_speed=min_speed,
        max_color_speed=max_speed,
        speed_units="px",
        frame_label_colors=frame_label_colors,
        frame_label_size_pt=max(0.1, float(_float_value(settings, SettingKey.frame_label_size))),
        frame_label_font=frame_label_font,
        frame_label_pos=frame_label_pos,
        scale_bar_color="#FFFFFF",
        scale_bar_font_size_pt=10.0,
        trail_mode="all",
        trail_n_frames=30,
    )
