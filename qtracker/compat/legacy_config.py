"""Import legacy v2 QSettings INI configuration into v3 core models."""

from __future__ import annotations

import configparser
import io
import logging
import math
import pickle
from contextlib import contextmanager
from dataclasses import dataclass, field
import sys
import types
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSettings
from PySide6.QtGui import QColor, QFont

from qtracker.core.models import Calibration
from qtracker.core.params import (
    AnalysisParams,
    BilateralParams,
    DetectionMode,
    DetectionParams,
    DisplaySettings,
    GradientStop,
    TrackingParams,
    default_speed_gradient,
)
from qtracker.core.util import is_valid_hex_color, normalize_hex_color

logger = logging.getLogger(__name__)


@dataclass
class LegacyImportResult:
    analysis: AnalysisParams
    display: DisplaySettings
    warnings: list[str] = field(default_factory=list)
    source_keys: dict[str, Any] = field(default_factory=dict)
    calibration: Calibration = field(default_factory=Calibration)


_FRAME_LABEL_POS = {
    0: "left_top",
    1: "left_bottom",
    2: "right_top",
    3: "right_bottom",
}




@contextmanager
def _legacy_pickle_compat():
    """Temporarily alias old ``src.model.models.GradientColor`` for legacy QSettings pickles."""
    created: list[str] = []
    module_name = "src.model.models"
    try:
        if module_name not in sys.modules:
            for name in ("src", "src.model", module_name):
                if name not in sys.modules:
                    module = types.ModuleType(name)
                    if name == "src":
                        module.__path__ = []  # type: ignore[attr-defined]
                    if name == "src.model":
                        module.__path__ = []  # type: ignore[attr-defined]
                    sys.modules[name] = module
                    created.append(name)
            @dataclass
            class GradientColor:
                pos: float = 0.0
                color: QColor | None = None
            GradientColor.__name__ = "GradientColor"
            GradientColor.__qualname__ = "GradientColor"
            setattr(sys.modules[module_name], "GradientColor", GradientColor)
        yield
    finally:
        for name in reversed(created):
            sys.modules.pop(name, None)

_INI_ESCAPES = {
    "a": 7,
    "b": 8,
    "f": 12,
    "n": 10,
    "r": 13,
    "t": 9,
    "v": 11,
    '"': 34,
    "?": 63,
    "'": 39,
    "\\": 92,
}
_OCTAL_DIGITS = set("01234567")
_HEX_DIGITS = set("0123456789abcdefABCDEF")
_PICKLE_MARKER = "PySide::PyObjectWrapper"
_ALLOWED_PICKLE_GLOBALS = {
    ("src.model.models", "GradientColor"),
    ("PySide6.QtGui", "QColor"),
}


def _unescape_ini_text(text: str) -> str:
    """Mirror Qt's INI unescaping (hex/octal escapes, line continuations)."""
    result: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch != "\\":
            result.append(ch)
            i += 1
            continue
        i += 1
        if i >= len(text):
            break
        ch = text[i]
        if ch == "x":
            i += 1
            value = 0
            digits = 0
            while i < len(text) and text[i] in _HEX_DIGITS:
                value = (value << 4) + int(text[i], 16)
                digits += 1
                i += 1
            if digits:
                result.append(chr(value & 0xFFFF))
        elif ch in _OCTAL_DIGITS:
            value = 0
            while i < len(text) and text[i] in _OCTAL_DIGITS:
                value = (value << 3) + int(text[i], 8)
                i += 1
            result.append(chr(value & 0xFFFF))
        elif ch in _INI_ESCAPES:
            result.append(chr(_INI_ESCAPES[ch]))
            i += 1
        elif ch in "\r\n":
            i += 1
            if i < len(text) and text[i] in "\r\n" and text[i] != ch:
                i += 1
        else:
            i += 1  # Qt skips unknown escapes
    return "".join(result)


def _find_pickle_start(data: bytes) -> int | None:
    for index in range(len(data) - 1):
        if data[index] == 0x80 and 2 <= data[index + 1] <= 5:
            return index
    return None


class _LegacyUnpickler(pickle.Unpickler):
    """Only allow the classes that legacy configs legitimately contain."""

    def find_class(self, module: str, name: str):
        if (module, name) not in _ALLOWED_PICKLE_GLOBALS:
            raise pickle.UnpicklingError(f"旧配置包含不允许的对象: {module}.{name}")
        return super().find_class(module, name)


def _decode_legacy_pyobjects(text: str) -> list[Any]:
    """Recover Python objects from ``@Variant(...PySide::PyObjectWrapper...)`` text.

    PySide6 6.12 refuses to deserialize non-builtin Python objects from
    QSettings, so the wrapper payload is unescaped and unpickled directly.
    """
    objects: list[Any] = []
    pos = 0
    while (index := text.find(_PICKLE_MARKER, pos)) >= 0:
        pos = index + len(_PICKLE_MARKER)
        data = _unescape_ini_text(text[pos:]).encode("latin-1", "replace")
        start = _find_pickle_start(data)
        if start is None:
            continue
        try:
            objects.append(_LegacyUnpickler(io.BytesIO(data[start:])).load())
        except Exception:
            logger.debug("旧配置中的 Python 对象无法反序列化", exc_info=True)
    return objects


def _read_ini_raw_value(path: str, key: str) -> str | None:
    section, _, option = key.partition("/")
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str  # type: ignore[assignment]
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            parser.read_file(handle)
    except (OSError, configparser.Error):
        return None
    if not parser.has_section(section):
        return None
    if parser.has_option(section, option):
        return parser.get(section, option, raw=True)
    lowered = option.lower()
    for name in parser.options(section):
        if name.lower() == lowered:
            return parser.get(section, name, raw=True)
    return None


class _Reader:
    def __init__(self, settings: QSettings):
        self.settings = settings
        self.raw: dict[str, Any] = {}
        self._legacy_objects: dict[str, list[Any]] = {}
        try:
            self.all_keys = {str(key) for key in settings.allKeys()}
        except Exception:
            self.all_keys = set()

    def _recover_legacy_objects(self, key: str) -> list[Any]:
        if key not in self._legacy_objects:
            raw_text = _read_ini_raw_value(self.settings.fileName(), key)
            self._legacy_objects[key] = _decode_legacy_pyobjects(raw_text) if raw_text else []
        return self._legacy_objects[key]

    def value(self, key: str, default=None):
        try:
            value = self.settings.value(key, default)
        except Exception:
            # Qt 6.12: the first read after allKeys() may fail while lazily
            # deserializing legacy values; the error is one-shot and a retry
            # returns the actual value.
            try:
                value = self.settings.value(key, default)
            except Exception:
                value = default
        if value is None or (isinstance(value, list) and any(item is None for item in value)):
            recovered = self._recover_legacy_objects(key)
            if recovered:
                value = recovered
        self.raw[key] = value
        return value

    def has(self, key: str) -> bool:
        return key in self.all_keys


def _to_int(value, default: int) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return default
        try:
            return int(value)
        except (ValueError, OverflowError):
            return default
    if isinstance(value, str):
        text = value.strip()
        try:
            return int(text)
        except ValueError:
            try:
                parsed = float(text)
            except ValueError:
                return default
            if not math.isfinite(parsed):
                return default
            try:
                return int(parsed)
            except (ValueError, OverflowError):
                return default
    return default


def _to_float(value, default: float) -> float:
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        parsed = float(value)
        return parsed if math.isfinite(parsed) else default
    if isinstance(value, str):
        try:
            parsed = float(value.strip())
        except ValueError:
            return default
        return parsed if math.isfinite(parsed) else default
    return default


def _to_bool(value, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("true", "1", "yes", "on"):
            return True
        if text in ("false", "0", "no", "off"):
            return False
    return default


def _color_to_hex(value) -> str | None:
    if isinstance(value, QColor):
        color = value
    elif isinstance(value, str):
        text = value.strip()
        if is_valid_hex_color(text):
            return normalize_hex_color(text)
        color = QColor(text)
    else:
        return None
    if not color.isValid():
        return None
    if color.alpha() != 255:
        return color.name(QColor.NameFormat.HexArgb).upper()
    return color.name(QColor.NameFormat.HexRgb).upper()


def _read_color_list(reader: _Reader, key: str, default: list[str], warnings: list[str]) -> list[str]:
    raw = reader.value(key, default)
    items = raw if isinstance(raw, list) else [raw]
    result: list[str] = []
    for item in items:
        text = _color_to_hex(item)
        if text is not None:
            result.append(text)
    if not result:
        warnings.append(f"旧显示设置 {key} 无法解析，已使用默认颜色")
        return list(default)
    return result


def _read_font_family(reader: _Reader, key: str, warnings: list[str] | None = None) -> str:
    raw = reader.value(key, "")
    if isinstance(raw, QFont):
        family = raw.family()
        if family:
            return family
    if isinstance(raw, str) and raw and not raw.startswith("@Variant"):
        return raw
    if warnings is not None and raw not in ("", None):
        warnings.append(f"旧显示设置 {key} 无法解析字体，已使用默认字体")
    return ""


def _to_gradient_stops(value) -> list[GradientStop]:
    items = value if isinstance(value, list) else [value] if value is not None else []
    stops: list[GradientStop] = []
    for item in items:
        if isinstance(item, dict):
            pos = item.get("pos")
            color = item.get("color")
        else:
            pos = getattr(item, "pos", None)
            color = getattr(item, "color", None)
        color_hex = _color_to_hex(color)
        if pos is None or color_hex is None:
            continue
        try:
            pos_value = float(pos)
        except (TypeError, ValueError):
            continue
        if not (0.0 <= pos_value <= 1.0):
            continue
        stops.append(GradientStop(pos=pos_value, color=color_hex))
    if not stops:
        raise ValueError("empty or invalid gradient")
    stops.sort(key=lambda stop: stop.pos)
    return stops


def _normalize_odd(
    value: int, minimum: int, name: str, warnings: list[str]
) -> int:
    """Normalize legacy kernel sizes to valid odd values, recording a warning."""
    if value <= 0:
        return 0
    original = value
    if value < minimum:
        value = minimum if minimum % 2 == 1 else minimum + 1
    elif value % 2 == 0:
        value -= 1
    if value != original:
        warnings.append(f"旧参数 {name}={original} 不是有效奇数核，已调整为 {value}")
    return value


def _ignored_key_warnings(reader: _Reader) -> list[str]:
    ignored = [
        "analyze/show_binary_image",
        "analyze/fit_to_screen",
        "analyze/frame_quality",
        "analyze/file_path",
        "analyze/dir_path",
        "main/width",
        "main/height",
        "display/index_filter",
    ]
    present = [key for key in ignored if reader.has(key)]
    if present:
        return ["以下旧设置项未迁移或已废弃：" + "、".join(present)]
    return []


def _build_analysis(reader: _Reader, warnings: list[str]) -> AnalysisParams:
    median_raw = _to_int(reader.value("analyze/median_blur", 1), 1)
    median_blur = 0 if median_raw <= 1 else _normalize_odd(median_raw, 3, "median_blur", warnings)
    gaussian_raw = _to_int(reader.value("analyze/gaussian_blur", 3), 3)
    gaussian_blur = 0 if gaussian_raw <= 0 else _normalize_odd(gaussian_raw, 1, "gaussian_blur", warnings)

    opening_raw = _to_int(reader.value("analyze/opening_size", 1), 1)
    opening_size = 0 if opening_raw <= 1 else _normalize_odd(opening_raw, 3, "opening_size", warnings)
    closing_raw = _to_int(reader.value("analyze/closing_size", 1), 1)
    closing_size = 0 if closing_raw <= 1 else _normalize_odd(closing_raw, 3, "closing_size", warnings)

    apply_hist_eq = _to_bool(reader.value("analyze/apply_hist_eq", False), False)
    adaptive_limit_raw = _to_int(reader.value("analyze/adaptive_hist_limit", 0), 0)
    clahe_clip = float(adaptive_limit_raw) if adaptive_limit_raw > 0 else None

    bilateral_raw = _to_int(reader.value("analyze/bilateral_size", 6), 6)
    if bilateral_raw > 0:
        diameter = _normalize_odd(bilateral_raw, 1, "bilateral_size", warnings)
        if diameter < 1:
            diameter = 1
        sigma_color = _to_int(reader.value("analyze/bilateral_color", 75), 75)
        sigma_space = _to_int(reader.value("analyze/bilateral_space", 75), 75)
        if sigma_color < 1:
            warnings.append("旧参数 bilateral_color 无效，已调整为 1")
            sigma_color = 1
        if sigma_space < 1:
            warnings.append("旧参数 bilateral_space 无效，已调整为 1")
            sigma_space = 1
        bilateral = BilateralParams(
            diameter=diameter, sigma_color=sigma_color, sigma_space=sigma_space, enabled=True
        )
    else:
        bilateral = None

    search_radius = _to_float(reader.value("analyze/search_radius", 40), 40.0)
    if search_radius <= 0:
        warnings.append("旧参数 search_radius 无效，已使用默认 40")
        search_radius = 40.0

    min_area = _to_float(reader.value("analyze/minimum_area_for_detection", 30), 30.0)
    max_area = _to_float(reader.value("analyze/maximum_area_for_detection", 3000), 3000.0)
    if min_area < 0 or max_area <= 0 or min_area >= max_area:
        warnings.append("旧面积阈值 min/max 无效，已使用默认 30/3000")
        min_area, max_area = 30.0, 3000.0

    memory_frames = _to_int(reader.value("analyze/memory_frames", 40), 40)
    if memory_frames < 0:
        warnings.append("旧参数 memory_frames 无效，已使用默认 40")
        memory_frames = 40

    threshold = _to_int(reader.value("analyze/threshold", 175), 175)
    if not (0 <= threshold <= 255):
        warnings.append(f"旧参数 threshold={threshold} 超出范围，已截断到 0..255")
        threshold = max(0, min(255, threshold))

    derivative_order = _to_int(reader.value("analyze/derivative_order", 1), 1)
    if derivative_order not in (1, 2):
        warnings.append(f"旧参数 derivative_order={derivative_order} 无效，已使用 1")
        derivative_order = 1

    kernel_raw = _to_int(reader.value("analyze/kernel_size", 5), 5)
    sobel_kernel_size = _normalize_odd(kernel_raw, 3, "kernel_size", warnings)
    if sobel_kernel_size < 3:
        sobel_kernel_size = 3
    sobel_threshold = float(kernel_raw if kernel_raw >= 0 else 5)

    split_enabled = _to_bool(reader.value("analyze/split_circular_particles", False), False)
    split_radius = _to_float(reader.value("analyze/split_radius", 10), 10.0)
    if split_radius <= 0:
        warnings.append("旧参数 split_radius 无效，已使用默认 10")
        split_radius = 10.0

    start_frame = _to_int(reader.value("analyze/start_frame", 1), 1)
    stop_frame = _to_int(reader.value("analyze/stop_frame", 0), 0)
    if start_frame != 1 or stop_frame > 0:
        warnings.append(
            f"旧帧范围设置（start_frame={start_frame}, stop_frame={stop_frame}）未迁入预设，"
            "请在项目中重新设置帧范围"
        )

    warnings.append(
        "旧配置中的 threshold 在 v2 未生效；v3 新分析引擎将按 threshold 生效（兼容 gradient 模式暂仍用 sobel_threshold）"
    )
    if split_enabled:
        warnings.append("旧配置中的粒子分裂设置已迁移，v3 新分析引擎起将真实生效")
    warnings.append(
        "旧版轨迹速度颜色阈值单位为 px/帧，迁移后记录为 px/s，显示效果可能需要重新调整阈值"
    )

    detection = DetectionParams(
        mode=DetectionMode.GRADIENT,
        threshold=threshold,
        invert=False,
        apply_hist_eq=apply_hist_eq,
        clahe_clip=clahe_clip,
        gaussian_blur=gaussian_blur,
        median_blur=median_blur,
        bilateral=bilateral,
        background_correction=False,
        background_kernel=51,
        opening_size=opening_size,
        closing_size=closing_size,
        min_area=min_area,
        max_area=max_area,
        split_enabled=split_enabled,
        split_radius=split_radius,
        subpixel=True,
        adaptive_block_size=31,
        adaptive_c=2.0,
        sobel_kernel_size=sobel_kernel_size,
        sobel_threshold=sobel_threshold,
        derivative_order=derivative_order,
    )
    tracking = TrackingParams(
        search_radius_px=search_radius,
        max_missing_frames=memory_frames,
        min_confirm_frames=1,
        prediction="constant_velocity",
        adaptive_gate=False,
        appearance_weight=0.0,
    )
    return AnalysisParams(detection=detection, tracking=tracking)


def _build_display(reader: _Reader, warnings: list[str]) -> DisplaySettings:
    particle_colors = _read_color_list(
        reader, "display/particle_color", ["#00FF00"], warnings
    )
    mark_colors = _read_color_list(reader, "display/mark_color", ["#FF0000"], warnings)
    trajectory_colors = _read_color_list(
        reader, "display/trajectory_color", ["#0000FF"], warnings
    )
    frame_label_colors = _read_color_list(
        reader, "display/frame_label_color", ["#0000FF"], warnings
    )

    particle_size = _to_float(reader.value("display/particle_size", 4), 4.0)
    if particle_size <= 0:
        warnings.append("旧参数 particle_size 无效，已使用默认 4")
        particle_size = 4.0
    mark_size = _to_float(reader.value("display/mark_size", 4), 4.0)
    if mark_size <= 0:
        warnings.append("旧参数 mark_size 无效，已使用默认 10")
        mark_size = 10.0
    trajectory_width = _to_float(reader.value("display/trajectory_size", 2), 2.0)
    if trajectory_width <= 0:
        warnings.append("旧参数 trajectory_size 无效，已使用默认 2")
        trajectory_width = 2.0
    frame_label_size = _to_float(reader.value("display/frame_label_size", 18), 18.0)
    if frame_label_size <= 0:
        warnings.append("旧参数 frame_label_size 无效，已使用默认 18")
        frame_label_size = 18.0

    min_color_speed = _to_float(reader.value("display/min_color_speed", 0), 0.0)
    max_color_speed = _to_float(reader.value("display/max_color_speed", 100), 100.0)
    if min_color_speed >= max_color_speed:
        warnings.append("旧速度颜色范围无效，已使用默认 0..100")
        min_color_speed, max_color_speed = 0.0, 100.0

    raw_gradient = reader.value("display/trajectory_speed_color", None)
    try:
        if raw_gradient is None and reader.has("display/trajectory_speed_color"):
            raise ValueError("gradient value could not be deserialized")
        speed_gradient = _to_gradient_stops(raw_gradient) if raw_gradient is not None else default_speed_gradient()
    except Exception:
        warnings.append("旧渐变色设置无法解析，已使用默认渐变（蓝-绿-红）")
        speed_gradient = default_speed_gradient()

    frame_label_pos_raw = _to_int(reader.value("display/frame_label_pos", 0), 0)
    if frame_label_pos_raw not in _FRAME_LABEL_POS:
        warnings.append(f"旧参数 frame_label_pos={frame_label_pos_raw} 无效，已使用左上角")
        frame_label_pos_raw = 0

    return DisplaySettings(
        show_particles=_to_bool(reader.value("display/show_particle", True), True),
        show_marks=_to_bool(reader.value("display/show_mark", True), True),
        show_trajectories=_to_bool(reader.value("display/show_trajectory", True), True),
        show_frame_label=_to_bool(reader.value("display/show_frame_label", True), True),
        show_scale_bar=False,
        particle_colors=particle_colors,
        particle_size_px=particle_size,
        mark_colors=mark_colors,
        mark_size_pt=mark_size,
        mark_font=_read_font_family(reader, "display/mark_font", warnings),
        same_mark_color_with_particle=_to_bool(
            reader.value("display/same_mark_color_with_particle", False), False
        ),
        trajectory_colors=trajectory_colors,
        trajectory_width_px=trajectory_width,
        same_trajectory_color_with_particle=_to_bool(
            reader.value("display/same_trajectory_color_with_particle", False), False
        ),
        trajectory_color_with_speed=_to_bool(
            reader.value("display/trajectory_color_change_with_speed", False), False
        ),
        speed_gradient=speed_gradient,
        min_color_speed=min_color_speed,
        max_color_speed=max_color_speed,
        speed_units="px",
        frame_label_colors=frame_label_colors,
        frame_label_size_pt=frame_label_size,
        frame_label_font=_read_font_family(reader, "display/frame_label_font", warnings),
        frame_label_pos=_FRAME_LABEL_POS[frame_label_pos_raw],
        trail_mode="all",
        trail_n_frames=30,
    )


def _default_result(warnings: list[str]) -> LegacyImportResult:
    return LegacyImportResult(
        analysis=AnalysisParams(
            detection=DetectionParams(mode=DetectionMode.GRADIENT),
        ),
        display=DisplaySettings(trail_mode="all"),
        warnings=list(warnings),
        source_keys={},
        calibration=Calibration(),
    )


def import_legacy_config(legacy_path: str | Path) -> LegacyImportResult:
    """Read a legacy v2 config.ini and convert it to v3 core models.

    Never raises for missing/corrupt files: returns valid defaults + warnings.
    """
    path = Path(legacy_path)
    if not path.is_file():
        return _default_result([f"旧配置文件不存在: {path}"])

    warnings: list[str] = []
    with _legacy_pickle_compat():
        try:
            settings = QSettings(str(path), QSettings.Format.IniFormat)
            settings.setFallbacksEnabled(False)
            reader = _Reader(settings)
            warnings.extend(_ignored_key_warnings(reader))
        except Exception as exc:
            logger.warning("读取旧配置失败: %s", exc)
            return _default_result([f"读取旧配置文件失败: {path} ({exc})"])

        try:
            analysis = _build_analysis(reader, warnings)
        except Exception as exc:
            logger.warning("迁移旧分析参数失败: %s", exc)
            warnings.append(f"旧分析参数迁移失败，已使用默认分析参数: {exc}")
            analysis = AnalysisParams(detection=DetectionParams(mode=DetectionMode.GRADIENT))

        try:
            display = _build_display(reader, warnings)
        except Exception as exc:
            logger.warning("迁移旧显示设置失败: %s", exc)
            warnings.append(f"旧显示设置迁移失败，已使用默认显示设置: {exc}")
            display = DisplaySettings(trail_mode="all")

        scale_raw = reader.value("analyze/scale", 0)
        scale = _to_float(scale_raw, 0.0)
        if scale > 0:
            calibration = Calibration(px_per_um=scale)
        else:
            calibration = Calibration()
            if scale < 0:
                warnings.append("旧参数 scale 无效（为负），已忽略")

        return LegacyImportResult(
            analysis=analysis,
            display=display,
            warnings=warnings,
            source_keys=dict(reader.raw),
            calibration=calibration,
        )


from dataclasses import dataclass as _dataclass


@_dataclass
class LegacyStartupResult:
    migrated: bool
    warnings: list[str]
    preset_path: Path | None = None
    settings_path: Path | None = None
    backup_path: Path | None = None
    legacy_path: Path | None = None


def first_run_migration(
    settings_path: str | Path,
    presets_dir: str | Path,
    legacy_candidates: list[str | Path] | None = None,
    *,
    bundled_presets_dir: str | Path | None = None,
) -> LegacyStartupResult:
    """First-run migration: import legacy INI as legacy-v2 preset + AppSettings."""
    from qtracker import app_paths
    from qtracker.core.config import AppSettings, Preset, save_app_settings, save_preset

    settings_path = Path(settings_path)
    if settings_path.exists():
        return LegacyStartupResult(False, [])
    candidates = [Path(p) for p in (legacy_candidates or app_paths.legacy_config_candidates())]
    legacy_path = next((p for p in candidates if p.is_file()), None)
    if legacy_path is None:
        try:
            save_app_settings(settings_path, AppSettings())
        except Exception:
            logger.warning("无法写入默认设置文件: %s", settings_path, exc_info=True)
        return LegacyStartupResult(False, [], settings_path=settings_path)
    result = import_legacy_config(legacy_path)
    warnings = list(result.warnings)
    if result.calibration.px_per_um is not None:
        warnings.append(
            f"旧比例尺 scale={result.calibration.px_per_um} 未迁入预设，请在项目中重新标定"
        )
    preset = Preset(
        name="旧版配置（v2 迁移）",
        description=f"从旧配置文件 {legacy_path.name} 自动迁移",
        analysis=result.analysis,
        display=result.display,
    )
    try:
        preset_path = save_preset(presets_dir, "legacy-v2", preset)
    except Exception as exc:
        logger.warning("写入 legacy-v2 预设失败: %s", exc)
        preset_path = None
        warnings.append("旧配置预设 legacy-v2 写入失败，已回退到默认预设")
    settings = AppSettings(
        schema_version=1,
        auto_analyze_on_open=True,
        auto_preview=True,
        default_preset="legacy-v2" if preset_path is not None else "default",
        pending_migration_notice="\n".join(warnings),
    )
    try:
        save_app_settings(settings_path, settings)
    except Exception:
        logger.warning("无法写入设置文件: %s", settings_path, exc_info=True)
    backup_path = legacy_path.with_name(legacy_path.name + ".v2.bak")
    backup_ok = False
    try:
        import shutil
        if not backup_path.exists():
            shutil.copyfile(legacy_path, backup_path)
        backup_ok = True
    except OSError as exc:
        logger.warning("备份旧配置失败: %s", exc)
    return LegacyStartupResult(
        migrated=True,
        warnings=warnings,
        preset_path=preset_path,
        settings_path=settings_path,
        backup_path=backup_path if backup_ok else None,
        legacy_path=legacy_path,
    )
