"""Shared QPainter rendering backend for DisplayList (screen and export)."""

from __future__ import annotations

from functools import lru_cache
from typing import Sequence

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QFontMetricsF,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QTransform,
)

from qtracker.core.models import ROI
from qtracker.core.params import DisplaySettings
from qtracker.core.render.display_list import (
    DisplayList,
    DrawLabel,
    DrawLine,
    DrawPoint,
    DrawPolyline,
    DrawRect,
    DrawScaleBar,
)

DEFAULT_FONT_FALLBACKS = [
    "Microsoft YaHei UI",
    "Microsoft YaHei",
    "PingFang SC",
    "Noto Sans CJK SC",
    "WenQuanYi Micro Hei",
    "Arial",
]


@lru_cache(maxsize=512)
def _qcolor(value: str) -> QColor:
    color = QColor(value)
    if not color.isValid():
        raise ValueError(f"无效的颜色值: {value!r}")
    return color


@lru_cache(maxsize=256)
def _font_for_family(family: str, size_pt: float) -> QFont:
    font = QFont(family or DEFAULT_FONT_FALLBACKS[0])
    font.setPointSizeF(float(size_pt))
    return font


class ResolvedFonts:
    """Maps requested font families (including empty default) to installed families."""

    def __init__(self, families: dict[str, str] | None = None):
        self._families = dict(families or {})

    def family_for(self, kind: str, requested: str) -> str:
        requested = requested or ""
        key = f"{kind}:{requested}" if kind else requested
        if key in self._families:
            return self._families[key]
        if requested in self._families:
            return self._families[requested]
        if "" in self._families:
            return self._families[""]
        return requested or DEFAULT_FONT_FALLBACKS[0]

    def font(self, kind: str, requested: str, size_pt: float) -> QFont:
        return _font_for_family(self.family_for(kind, requested), float(size_pt))


def _available_families() -> list[str]:
    try:
        return list(QFontDatabase.families())
    except Exception:
        return []


def _resolve_family(requested: str, families: Sequence[str] | None = None) -> str:
    installed = set(families if families is not None else _available_families())
    if requested and requested in installed:
        return requested
    for candidate in DEFAULT_FONT_FALLBACKS:
        if candidate in installed:
            return candidate
    if installed:
        return sorted(installed)[0]
    return requested or DEFAULT_FONT_FALLBACKS[0]


def resolve_ui_font(family: str, fallback_chain: Sequence[str] | None = None) -> QFont:
    families = _available_families()
    installed = set(families)
    chosen = None
    if family and family in installed:
        chosen = family
    else:
        chain = list(fallback_chain) if fallback_chain is not None else DEFAULT_FONT_FALLBACKS
        for candidate in chain:
            if candidate in installed:
                chosen = candidate
                break
        if chosen is None:
            chosen = _resolve_family(family, families)
    return QFont(chosen)


def resolve_fonts(display: DisplaySettings) -> ResolvedFonts:
    """Resolve all display font requests on the main thread."""
    families = _available_families()
    mapping: dict[str, str] = {"": _resolve_family("", families)}
    for requested in {display.mark_font, display.frame_label_font}:
        mapping[requested] = _resolve_family(requested, families)
    mapping["mark:" + display.mark_font] = _resolve_family(display.mark_font, families)
    mapping["frame:" + display.frame_label_font] = _resolve_family(display.frame_label_font, families)
    mapping["scalebar:"] = _resolve_family("", families)
    return ResolvedFonts(mapping)


def resolve_fonts_for_display_list(dl: DisplayList) -> ResolvedFonts:
    families = _available_families()
    mapping: dict[str, str] = {"": _resolve_family("", families)}
    for primitive in dl.primitives:
        if isinstance(primitive, DrawLabel):
            mapping[primitive.font_family] = _resolve_family(primitive.font_family, families)
        elif isinstance(primitive, DrawScaleBar):
            mapping[primitive.font_family] = _resolve_family(primitive.font_family, families)
    return ResolvedFonts(mapping)


def _resolve_label_rect(
    x: float, y: float, width: float, height: float, anchor: str, image_w: int, image_h: int
) -> tuple[float, float]:
    if anchor == "left_top":
        tx, ty = x, y
    elif anchor == "left_bottom":
        tx, ty = x, y - height
    elif anchor == "right_top":
        tx, ty = x - width, y
    else:
        tx, ty = x - width, y - height
    if image_w > 0:
        tx = min(max(0.0, tx), max(0.0, float(image_w) - width))
    if image_h > 0:
        ty = min(max(0.0, ty), max(0.0, float(image_h) - height))
    return tx, ty


@lru_cache(maxsize=1024)
def _plain_pen(color: str, width: float) -> QPen:
    pen = QPen(_qcolor(color))
    pen.setWidthF(float(width))
    return pen


@lru_cache(maxsize=2048)
def _stroke_pen(color: str, width: float, round_join: bool = True) -> QPen:
    pen = QPen(_qcolor(color))
    pen.setWidthF(float(width))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin if round_join else Qt.PenJoinStyle.BevelJoin)
    return pen


@lru_cache(maxsize=1024)
def _polygon_from_points(points: tuple[tuple[float, float], ...]) -> QPolygonF:
    return QPolygonF([QPointF(x, y) for x, y in points])


@lru_cache(maxsize=1024)
def _segmented_polygons(
    points: tuple[tuple[float, float], ...], colors: tuple[str, ...]
) -> tuple[tuple[str, QPolygonF], ...]:
    if len(points) < 2:
        return ()
    if not colors:
        colors = ("#FFFFFF",)
    runs: list[tuple[str, list[QPointF]]] = []
    for i in range(len(points) - 1):
        color = colors[i] if i < len(colors) else colors[-1]
        p1 = QPointF(points[i][0], points[i][1])
        p2 = QPointF(points[i + 1][0], points[i + 1][1])
        if runs and runs[-1][0] == color:
            runs[-1][1].append(p2)
        else:
            runs.append((color, [p1, p2]))
    return tuple((color, QPolygonF(pts)) for color, pts in runs)


@lru_cache(maxsize=4096)
def _measure_text(family: str, size_pt: float, text: str) -> tuple[float, float, float]:
    font = _font_for_family(family, size_pt)
    metrics = QFontMetricsF(font)
    return metrics.horizontalAdvance(text), metrics.height(), metrics.ascent()


def paint_display_list(
    painter: QPainter,
    dl: DisplayList,
    *,
    transform: QTransform | None = None,
    clip: QRectF | None = None,
    resolved_fonts: ResolvedFonts | None = None,
) -> None:
    """Paint a display list onto painter. Caller owns background drawing."""
    painter.save()
    try:
        if transform is not None:
            painter.setTransform(transform)
        if clip is not None:
            painter.setClipRect(clip)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        scale = abs(float(painter.worldTransform().m11()))
        if scale <= 1e-9:
            scale = 1.0

        def pen_width(width: float) -> float:
            return max(float(width), 1.0 / scale)

        image_w = dl.image_width
        image_h = dl.image_height

        # 1. Selected halos
        for prim in dl.primitives:
            if isinstance(prim, DrawPoint) and prim.selected:
                halo = QColor(_qcolor(prim.fill))
                halo.setAlpha(105)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(halo)
                r = prim.radius + 4.0
                painter.drawEllipse(QPointF(prim.x, prim.y), r, r)

        # 2. Trajectories
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for prim in dl.primitives:
            if not isinstance(prim, DrawPolyline):
                continue
            if len(prim.points) < 2:
                continue
            width = pen_width(prim.width)
            if prim.colors is None:
                color = prim.color or "#FFFFFF"
                painter.setPen(_stroke_pen(color, width, False))
                painter.drawPolyline(_polygon_from_points(prim.points))
            else:
                runs = _segmented_polygons(prim.points, prim.colors)
                if len(runs) == 1:
                    painter.setPen(_stroke_pen(runs[0][0], width, False))
                    painter.drawPolyline(runs[0][1])
                else:
                    for color, polygon in runs:
                        painter.setPen(_stroke_pen(color, width, True))
                        painter.drawPolyline(polygon)

        # 3. Points
        for prim in dl.primitives:
            if not isinstance(prim, DrawPoint):
                continue
            if prim.outline:
                painter.setPen(
                    _plain_pen(
                        prim.outline,
                        pen_width(prim.outline_width if prim.outline_width > 0 else 1.0),
                    )
                )
            else:
                painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_qcolor(prim.fill))
            painter.drawEllipse(QPointF(prim.x, prim.y), prim.radius, prim.radius)

        # 3.5 Selection rings keep selected particles visible on both dark
        # and bright backgrounds regardless of the particle fill color.
        painter.setBrush(Qt.BrushStyle.NoBrush)
        ring_pen = _plain_pen("#00E5FF", pen_width(1.8))
        for prim in dl.primitives:
            if isinstance(prim, DrawPoint) and prim.selected:
                painter.setPen(ring_pen)
                r = prim.radius + 4.0
                painter.drawEllipse(QPointF(prim.x, prim.y), r, r)

        # 4. Labels
        for prim in dl.primitives:
            if not isinstance(prim, DrawLabel):
                continue
            if resolved_fonts is not None:
                family = resolved_fonts.family_for("label", prim.font_family)
                font = resolved_fonts.font("label", prim.font_family, prim.font_size_pt)
            else:
                family = prim.font_family or DEFAULT_FONT_FALLBACKS[0]
                font = _font_for_family(family, prim.font_size_pt)
            text_w, text_h, ascent = _measure_text(family, float(prim.font_size_pt), prim.text)
            tx, ty = _resolve_label_rect(
                prim.x, prim.y, text_w, text_h, prim.anchor, image_w, image_h
            )
            painter.setFont(font)
            painter.setPen(_qcolor(prim.color))
            painter.drawText(QPointF(tx, ty + ascent), prim.text)

        # 5. Rectangles and lines
        for prim in dl.primitives:
            if isinstance(prim, DrawRect):
                if prim.fill:
                    painter.setBrush(_qcolor(prim.fill))
                else:
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                if prim.stroke:
                    pen = QPen(_qcolor(prim.stroke))
                    pen.setWidthF(pen_width(prim.stroke_width))
                    if prim.dashed:
                        pen.setStyle(Qt.PenStyle.DashLine)
                    painter.setPen(pen)
                else:
                    painter.setPen(Qt.PenStyle.NoPen)
                painter.drawRect(QRectF(prim.x, prim.y, prim.w, prim.h))
            elif isinstance(prim, DrawLine):
                pen = QPen(_qcolor(prim.color))
                pen.setWidthF(pen_width(prim.width))
                painter.setPen(pen)
                painter.drawLine(QPointF(prim.x1, prim.y1), QPointF(prim.x2, prim.y2))

        # 6. Scale bars
        for prim in dl.primitives:
            if not isinstance(prim, DrawScaleBar):
                continue
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_qcolor(prim.color))
            painter.drawRect(QRectF(prim.x, prim.y, prim.length_px, prim.thickness))
            if resolved_fonts is not None:
                family = resolved_fonts.family_for("scalebar", prim.font_family)
                font = resolved_fonts.font("scalebar", prim.font_family, prim.font_size_pt)
            else:
                family = prim.font_family or DEFAULT_FONT_FALLBACKS[0]
                font = _font_for_family(family, prim.font_size_pt)
            text_w, text_h, ascent = _measure_text(family, float(prim.font_size_pt), prim.label)
            tx = max(0.0, min(prim.x, max(0.0, float(image_w) - text_w)))
            ty = prim.y - text_h - 2.0
            if ty < 0:
                ty = prim.y + prim.thickness + 2.0
            painter.setFont(font)
            painter.setPen(_qcolor(prim.color))
            painter.drawText(QPointF(tx, ty + ascent), prim.label)
    finally:
        painter.restore()


def render_offscreen(
    background_rgb: np.ndarray,
    dl: DisplayList | None,
    *,
    crop: ROI | None = None,
    output_size: tuple[int, int] | None = None,
    resolved_fonts: ResolvedFonts | None = None,
) -> np.ndarray:
    """Render background + display list offscreen (optionally cropped/scaled) to RGB uint8."""
    if not isinstance(background_rgb, np.ndarray):
        raise ValueError("background_rgb 必须是 numpy 数组")
    if background_rgb.dtype != np.uint8 or background_rgb.ndim != 3 or background_rgb.shape[2] != 3:
        raise ValueError("background_rgb 必须为 H×W×3 uint8 RGB 图像")
    background = np.ascontiguousarray(background_rgb)
    height, width = background.shape[:2]

    if crop is not None:
        if not isinstance(crop, ROI):
            raise ValueError("crop 必须是 ROI 实例")
        if crop.x < 0 or crop.y < 0 or crop.x1 > width or crop.y1 > height:
            raise ValueError(f"crop {crop.to_list()} 超出图像画面 {width}x{height}")
        crop_x, crop_y, crop_w, crop_h = crop.x, crop.y, crop.w, crop.h
    else:
        crop_x, crop_y, crop_w, crop_h = 0, 0, width, height

    if output_size is None:
        out_w, out_h = crop_w, crop_h
    else:
        out_w, out_h = int(output_size[0]), int(output_size[1])
    if out_w <= 0 or out_h <= 0:
        raise ValueError(f"输出尺寸无效: {(out_w, out_h)}")

    background_image = QImage(
        background.data, width, height, width * 3, QImage.Format.Format_RGB888
    )
    output_image = QImage(out_w, out_h, QImage.Format.Format_RGB888)
    output_image.fill(QColor(0, 0, 0))

    sx = out_w / float(crop_w)
    sy = out_h / float(crop_h)
    transform = QTransform(sx, 0.0, 0.0, sy, -crop_x * sx, -crop_y * sy)

    painter = QPainter(output_image)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, sx < 1.0 or sy < 1.0)
        painter.save()
        try:
            painter.setTransform(transform)
            painter.setClipRect(QRectF(crop_x, crop_y, crop_w, crop_h))
            painter.drawImage(QPointF(0.0, 0.0), background_image)
        finally:
            painter.restore()
        if dl is not None:
            paint_display_list(
                painter,
                dl,
                transform=transform,
                clip=QRectF(crop_x, crop_y, crop_w, crop_h),
                resolved_fonts=resolved_fonts,
            )
    finally:
        painter.end()

    result = output_image.convertToFormat(QImage.Format.Format_RGB888)
    bytes_per_line = result.bytesPerLine()
    buffer = np.frombuffer(result.constBits(), dtype=np.uint8, count=out_h * bytes_per_line)
    rgb = buffer.reshape(out_h, bytes_per_line)[:, : out_w * 3].reshape(out_h, out_w, 3)
    return np.ascontiguousarray(rgb.copy())
