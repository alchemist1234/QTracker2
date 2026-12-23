"""Self-painted canvas widget using DisplayList + QPainter backend."""

from __future__ import annotations

import math
import time
from dataclasses import replace
from typing import Literal

import numpy as np
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QResizeEvent,
    QTransform,
    QWheelEvent,
)
from PySide6.QtWidgets import QMenu, QToolButton, QWidget

from qtracker.core.detection.autotune import SampleBox
from qtracker.core.models import ROI
from qtracker.core.render import DisplayList, DrawPoint
from qtracker.render import paint_display_list, resolve_fonts_for_display_list
from qtracker.ui.canvas.geometry import (
    ROI_HANDLES,
    ViewTransform,
    clamp_move_delta,
    hit_test_particles,
    move_roi,
    resize_roi,
    roi_from_drag,
    roi_handle_hit,
    roi_handle_positions,
    select_in_rect,
)
from qtracker.ui.canvas.tools import CanvasTool

_CONTEXT_MENU_GUARD_S = 0.05


def _ndarray_to_qimage(rgb: np.ndarray) -> QImage:
    array = np.ascontiguousarray(rgb)
    if array.ndim == 2:
        h, w = array.shape
        image = QImage(array.data, w, h, w, QImage.Format.Format_Grayscale8)
        return image.convertToFormat(QImage.Format.Format_RGB888).copy()
    h, w = array.shape[:2]
    if array.shape[2] == 4:
        image = QImage(array.data, w, h, 4 * w, QImage.Format.Format_RGBA8888)
        return image.convertToFormat(QImage.Format.Format_RGB888).copy()
    image = QImage(array.data, w, h, 3 * w, QImage.Format.Format_RGB888)
    return image.copy()


_UNSET = object()


class CanvasWidget(QWidget):
    sig_frame_image_clicked_add = Signal(float, float)
    sig_move_requested = Signal(object)
    sig_selection_changed = Signal(object)
    sig_context_action = Signal(str, object)
    sig_roi_changed = Signal(str, object, bool)
    sig_measure_finished = Signal(float, float, float, float)
    sig_cursor_moved = Signal(float, float, bool)
    sig_sample_picked = Signal(object, bool)
    sig_sample_boxes_cleared = Signal()
    sig_sample_pick_cancelled = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setMinimumSize(120, 80)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_context_menu_requested)

        # source image and cached pixmap for current frame
        self._image: QImage | None = None
        self._image_width = 0
        self._image_height = 0
        self._pixmap_cache: tuple[int | None, QPixmap] | None = None
        self._pixmap_image_ref: QImage | None = None

        # view transform
        self._scale = 1.0
        self._offset = QPointF(0.0, 0.0)
        self._fit_mode = True

        # overlays / inputs
        self._display_list: DisplayList | None = None
        self._resolved_fonts = None
        self._tool = CanvasTool.SELECT
        self._space_down = False
        self._next_particle_id: int | None = None
        self._roi_kind: Literal["analysis", "export"] = "export"
        self._rois: dict[str, ROI | None] = {"analysis": None, "export": None}
        self._measure_line: tuple[float, float, float, float] | None = None
        self._selection: frozenset[int] = frozenset()
        self._particle_points: list[tuple[int, float, float]] = []
        self._particle_radius: float = 4.0

        # interaction state
        self._panning = False
        self._pan_origin = QPointF()
        self._pan_offset_start = QPointF()
        self._select_press: dict | None = None
        self._selection_box: tuple[QPointF, QPointF] | None = None
        self._drag_preview_dl: DisplayList | None = None
        self._drag_delta: tuple[float, float] = (0.0, 0.0)
        self._roi_drag: dict | None = None
        self._measure_drag: dict | None = None
        self._sample_boxes: list[SampleBox] = []
        self._sample_drag: dict | None = None
        self._preview_mask: QImage | None = None
        self._preview_mask_roi: ROI | None = None
        self._preview_points: list[tuple[float, float]] = []
        self._context_menu: QMenu | None = None
        self._context_menu_guard_until = 0.0
        self.fit_overlay_button = QToolButton(self)
        self.fit_overlay_button.setObjectName("canvasFitOverlay")
        self.fit_overlay_button.setText(self.tr("适配窗口"))
        self.fit_overlay_button.setToolTip(self.tr("恢复为最合适大小并居中（F）"))
        self.fit_overlay_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.fit_overlay_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.fit_overlay_button.setStyleSheet(
            "QToolButton#canvasFitOverlay {"
            " background-color: rgba(22, 22, 26, 190);"
            " color: #f2f2f5;"
            " border: 1px solid rgba(255, 255, 255, 55);"
            " border-radius: 11px;"
            " padding: 4px 10px;"
            " font-size: 12px;"
            " }"
            "QToolButton#canvasFitOverlay:hover {"
            " background-color: rgba(38, 38, 46, 225);"
            " border-color: #3d8bfd;"
            " }"
            "QToolButton#canvasFitOverlay:pressed {"
            " background-color: rgba(61, 139, 253, 220);"
            " }"
        )
        self.fit_overlay_button.clicked.connect(self.fit_to_window)
        self.fit_overlay_button.hide()
        self._update_cursor()

    # ----- input setters -------------------------------------------------
    def set_image(self, image: QImage | np.ndarray | None, frame_index: int | None = None) -> None:
        if image is None:
            self._image = None
            self._pixmap_cache = None
            self._pixmap_image_ref = None
            self.update()
            self._update_fit_overlay()
            return
        if isinstance(image, np.ndarray):
            image = _ndarray_to_qimage(image)
        if not isinstance(image, QImage):
            raise TypeError("set_image 需要 QImage、numpy 数组或 None")
        self._image = image
        cache_key = frame_index if frame_index is not None else id(image)
        if (
            self._pixmap_cache is not None
            and self._pixmap_image_ref is image
            and self._pixmap_cache[0] == cache_key
        ):
            self.update()
            return
        pixmap = QPixmap.fromImage(image)
        self._pixmap_cache = (cache_key, pixmap)
        self._pixmap_image_ref = image
        if image.width() > 0 and image.height() > 0:
            self._set_frame_size(image.width(), image.height(), refit=self._fit_mode)
        self.update()
        self._update_fit_overlay()

    def image(self) -> QImage | None:
        return self._image

    def set_display_list(self, dl: DisplayList | None) -> None:
        self._display_list = dl
        self._resolved_fonts = None
        self._drag_preview_dl = None
        self._particle_points = []
        if dl is not None:
            radii = []
            for prim in dl.primitives:
                if isinstance(prim, DrawPoint):
                    self._particle_points.append((int(prim.track_id), float(prim.x), float(prim.y)))
                    radii.append(float(prim.radius))
            if radii:
                self._particle_radius = max(radii)
            if self._image_width <= 0 or self._image_height <= 0:
                self._set_frame_size(dl.image_width, dl.image_height, refit=self._fit_mode)
            try:
                self._resolved_fonts = resolve_fonts_for_display_list(dl)
            except Exception:
                self._resolved_fonts = None
        self.update()

    def display_list(self) -> DisplayList | None:
        return self._display_list

    def set_frame_size(self, width: int, height: int) -> None:
        self._set_frame_size(int(width), int(height), refit=self._fit_mode)

    def _set_frame_size(self, width: int, height: int, *, refit: bool) -> None:
        width = max(0, int(width))
        height = max(0, int(height))
        if width == self._image_width and height == self._image_height:
            if refit:
                self.fit_to_window()
            else:
                self._update_fit_overlay()
            return
        self._image_width = width
        self._image_height = height
        self._roi_drag = None
        if refit and width > 0 and height > 0:
            self.fit_to_window()
        else:
            self.update()
            self._update_fit_overlay()

    def set_tool(self, tool: CanvasTool | str) -> None:
        if not isinstance(tool, CanvasTool):
            try:
                tool = CanvasTool(str(tool))
            except ValueError:
                return
        if tool == self._tool:
            self._update_cursor()
            return
        self._cancel_active_interaction()
        self._tool = tool
        self._update_cursor()
        self.update()

    def current_tool(self) -> CanvasTool:
        return self._tool

    def set_tool_options(
        self,
        *,
        next_particle_id: int | None = None,
        roi_kind: Literal["analysis", "export"] = "export",
    ) -> None:
        if next_particle_id is not None:
            self._next_particle_id = int(next_particle_id)
        if roi_kind in ("analysis", "export"):
            if roi_kind != self._roi_kind:
                self._cancel_active_interaction()
            self._roi_kind = roi_kind
        self.update()

    def tool_options(self) -> dict:
        return {"next_particle_id": self._next_particle_id, "roi_kind": self._roi_kind}

    def set_overlay_state(
        self,
        *,
        selection_box: bool = False,
        measure_line: object = _UNSET,
        rois: dict[str, ROI | None] | None = None,
    ) -> None:
        if measure_line is not _UNSET:
            self._measure_line = (
                tuple(float(v) for v in measure_line)  # type: ignore[assignment]
                if measure_line is not None
                else None
            )
        if rois is not None:
            for key in ("analysis", "export"):
                if key in rois:
                    self._rois[key] = rois[key]
        if selection_box is False:
            self._selection_box = None
        self.update()

    def set_rois(self, rois: dict[str, ROI | None]) -> None:
        self.set_overlay_state(rois=rois)

    def rois(self) -> dict[str, ROI | None]:
        return dict(self._rois)

    def measure_line(self) -> tuple[float, float, float, float] | None:
        return self._measure_line

    def clear_measure(self) -> None:
        self._measure_line = None
        self._measure_drag = None
        self.update()

    def set_sample_boxes(self, boxes) -> None:
        cleaned: list[SampleBox] = []
        for box in boxes or ():
            if isinstance(box, SampleBox):
                cleaned.append(box)
            elif isinstance(box, dict):
                cleaned.append(
                    SampleBox(
                        x=int(box.get("x", 0)),
                        y=int(box.get("y", 0)),
                        w=max(1, int(box.get("w", 1))),
                        h=max(1, int(box.get("h", 1))),
                        is_positive=bool(box.get("is_positive", True)),
                    )
                )
        self._sample_boxes = cleaned
        self.update()

    def sample_boxes(self) -> list[SampleBox]:
        return list(self._sample_boxes)

    def clear_sample_boxes(self) -> None:
        self._sample_boxes = []
        self._sample_drag = None
        self.update()

    def set_preview_result(self, mask=None, roi: ROI | None = None, points=None) -> None:
        """Show parameter preview mask and detected points (not part of export)."""
        if mask is None:
            self._preview_mask = None
            self._preview_mask_roi = roi
        else:
            self.set_preview_mask(mask, roi)
        self._preview_points = []
        if points is not None:
            if hasattr(points, "xs") and hasattr(points, "ys"):
                try:
                    points = list(zip(points.xs.tolist(), points.ys.tolist()))
                except Exception:
                    points = []
            elif isinstance(points, np.ndarray):
                points = points.tolist()
            for item in points:
                try:
                    if hasattr(item, "x") and hasattr(item, "y"):
                        self._preview_points.append((float(item.x), float(item.y)))
                    elif isinstance(item, (tuple, list)) and len(item) >= 2:
                        self._preview_points.append((float(item[0]), float(item[1])))
                except Exception:
                    continue
        self.update()

    def clear_preview_result(self) -> None:
        self._preview_mask = None
        self._preview_mask_roi = None
        self._preview_points = []
        self.update()

    def set_preview_mask(self, mask: np.ndarray | None, roi: ROI | None = None) -> None:
        self._preview_mask_roi = roi
        if mask is None:
            self._preview_mask = None
            self._preview_points = []
            self.update()
            return
        array = np.asarray(mask)
        if array.ndim != 2:
            raise ValueError("preview mask 必须是二维数组")
        h, w = array.shape
        rgba = np.zeros((h, w, 4), dtype=np.uint8)
        mask_bool = array > 0
        if mask_bool.any():
            rgba[..., 0] = 0
            rgba[..., 1] = 255
            rgba[..., 2] = 0
            rgba[..., 3] = np.where(mask_bool, 77, 0).astype(np.uint8)
        # ARGB32 expects BGRA byte order on little-endian; use RGBA8888 then convert.
        image = QImage(rgba.data, w, h, 4 * w, QImage.Format.Format_RGBA8888).copy()
        self._preview_mask = image
        self.update()

    def set_selection(self, ids) -> None:
        new_selection = frozenset(int(i) for i in (ids or ()))
        if new_selection != self._selection:
            self._selection = new_selection
            self.update()

    def selection(self) -> frozenset[int]:
        return self._selection

    def selected_ids(self) -> frozenset[int]:
        return self._selection

    # ----- view transform ------------------------------------------------
    def _fit_scale(self) -> float:
        if self._image_width <= 0 or self._image_height <= 0:
            return 1.0
        vw = max(1, self.width())
        vh = max(1, self.height())
        return min(vw / self._image_width, vh / self._image_height) * 0.98

    def fit_to_window(self) -> None:
        if self._image_width <= 0 or self._image_height <= 0:
            self._scale = 1.0
            self._offset = QPointF(0.0, 0.0)
            self._fit_mode = True
            self.update()
            self._update_fit_overlay()
            return
        t = ViewTransform.fit(
            (self._image_width, self._image_height),
            (max(1, self.width()), max(1, self.height())),
            0.98,
        )
        self._scale = t.scale
        self._offset = QPointF(t.ox, t.oy)
        self._fit_mode = True
        self.update()
        self._update_fit_overlay()

    def _update_fit_overlay(self) -> None:
        visible = (
            self._image is not None
            and self._image_width > 0
            and self._image_height > 0
            and not self._fit_mode
        )
        if not visible:
            self.fit_overlay_button.hide()
            return
        self.fit_overlay_button.setText(self.tr("适配窗口"))
        self.fit_overlay_button.setToolTip(
            self.tr("恢复为最合适大小并居中（F） · 当前缩放 {pct:.0f}%").format(
                pct=self._scale * 100.0
            )
        )
        self.fit_overlay_button.adjustSize()
        self.fit_overlay_button.show()
        self._position_fit_overlay()
        self.fit_overlay_button.raise_()

    def _position_fit_overlay(self) -> None:
        if not hasattr(self, "fit_overlay_button"):
            return
        self.fit_overlay_button.adjustSize()
        margin = 12
        x = max(0, self.width() - self.fit_overlay_button.width() - margin)
        y = max(0, self.height() - self.fit_overlay_button.height() - margin)
        self.fit_overlay_button.move(x, y)

    def _zoom_limits(self) -> tuple[float, float]:
        fit = self._fit_scale()
        return (max(fit * 0.25, 0.02), max(64.0, fit * 32.0))

    def current_scale(self) -> float:
        return float(self._scale)

    def view_transform(self) -> ViewTransform:
        return ViewTransform(float(self._scale), float(self._offset.x()), float(self._offset.y()))

    def image_to_view(self, pos: QPointF | tuple[float, float]) -> QPointF:
        x = pos.x() if isinstance(pos, QPointF) else float(pos[0])
        y = pos.y() if isinstance(pos, QPointF) else float(pos[1])
        vx, vy = self.view_transform().to_view(x, y)
        return QPointF(vx, vy)

    def view_to_image(self, pos: QPointF | tuple[float, float]) -> QPointF:
        x = pos.x() if isinstance(pos, QPointF) else float(pos[0])
        y = pos.y() if isinstance(pos, QPointF) else float(pos[1])
        ix, iy = self.view_transform().to_image(x, y)
        return QPointF(ix, iy)

    def set_zoom(self, scale: float, anchor_view_pos: QPointF | None = None) -> None:
        try:
            new_scale = float(scale)
        except (TypeError, ValueError):
            return
        if not math.isfinite(new_scale) or new_scale <= 0:
            return
        min_scale, max_scale = self._zoom_limits()
        new_scale = min(max(new_scale, min_scale), max_scale)
        anchor = anchor_view_pos if anchor_view_pos is not None else QPointF(self.width() / 2.0, self.height() / 2.0)
        if not isinstance(anchor, QPointF):
            anchor = QPointF(anchor)
        old_image_pt = self.view_to_image(anchor)
        self._scale = new_scale
        self._offset = QPointF(
            anchor.x() - old_image_pt.x() * new_scale,
            anchor.y() - old_image_pt.y() * new_scale,
        )
        self._fit_mode = False
        self.update()
        self._update_fit_overlay()

    def zoom_by(self, factor: float, anchor_view_pos: QPointF) -> None:
        try:
            factor = float(factor)
        except (TypeError, ValueError):
            return
        if not math.isfinite(factor) or factor <= 0:
            return
        self.set_zoom(self._scale * factor, anchor_view_pos)

    def _clamp_to_image(self, x: float, y: float) -> tuple[float, float]:
        if self._image_width <= 0 or self._image_height <= 0:
            return float(x), float(y)
        return (
            min(max(0.0, float(x)), float(self._image_width)),
            min(max(0.0, float(y)), float(self._image_height)),
        )

    def _clamp_to_image_pixel(self, x: float, y: float) -> tuple[float, float]:
        if self._image_width <= 0 or self._image_height <= 0:
            return float(x), float(y)
        return (
            min(max(0.0, float(x)), float(max(0, self._image_width - 1))),
            min(max(0.0, float(y)), float(max(0, self._image_height - 1))),
        )

    # ----- painting ------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        try:
            painter.fillRect(self.rect(), QColor(32, 32, 32))
            has_image = self._image is not None and self._pixmap_cache is not None
            dl = self._drag_preview_dl if self._drag_preview_dl is not None else self._display_list
            if has_image:
                image_rect_view = QRectF(
                    self._offset.x(),
                    self._offset.y(),
                    self._image_width * self._scale,
                    self._image_height * self._scale,
                )
                painter.save()
                painter.setRenderHint(
                    QPainter.RenderHint.SmoothPixmapTransform, self._scale < 1.0
                )
                pixmap = self._pixmap_cache[1]
                painter.drawPixmap(
                    image_rect_view,
                    pixmap,
                    QRectF(0.0, 0.0, float(pixmap.width()), float(pixmap.height())),
                )
                painter.restore()
                if self._preview_mask is not None:
                    painter.save()
                    painter.setRenderHint(
                        QPainter.RenderHint.SmoothPixmapTransform, self._scale < 1.0
                    )
                    if self._preview_mask_roi is not None:
                        roi = self._preview_mask_roi
                        target_rect = QRectF(
                            self._offset.x() + roi.x * self._scale,
                            self._offset.y() + roi.y * self._scale,
                            roi.w * self._scale,
                            roi.h * self._scale,
                        )
                        painter.setClipRect(target_rect)
                    else:
                        target_rect = image_rect_view
                    painter.drawImage(
                        target_rect,
                        self._preview_mask,
                        QRectF(
                            0.0,
                            0.0,
                            float(self._preview_mask.width()),
                            float(self._preview_mask.height()),
                        ),
                    )
                    painter.restore()
            elif self._image_width <= 0 or self._image_height <= 0:
                if dl is not None and dl.image_width > 0 and dl.image_height > 0:
                    self._set_frame_size(dl.image_width, dl.image_height, refit=self._fit_mode)
            if self._image_width > 0 and self._image_height > 0 and (dl is not None or has_image):
                if dl is not None:
                    transform = QTransform()
                    transform.translate(self._offset.x(), self._offset.y())
                    transform.scale(self._scale, self._scale)
                    paint_display_list(
                        painter,
                        dl,
                        transform=transform,
                        clip=QRectF(0.0, 0.0, float(self._image_width), float(self._image_height)),
                        resolved_fonts=self._resolved_fonts,
                    )
                if self._preview_points:
                    painter.save()
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                    painter.setClipRect(
                        QRectF(
                            self._offset.x(), self._offset.y(),
                            self._image_width * self._scale, self._image_height * self._scale,
                        )
                    )
                    pen = QPen(QColor("#00E5FF"), 1.5)
                    painter.setPen(pen)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    for px, py in self._preview_points:
                        vx = self._offset.x() + px * self._scale
                        vy = self._offset.y() + py * self._scale
                        painter.drawEllipse(QPointF(vx, vy), 5.0, 5.0)
                        painter.drawLine(QPointF(vx - 7.0, vy), QPointF(vx - 2.0, vy))
                        painter.drawLine(QPointF(vx + 2.0, vy), QPointF(vx + 7.0, vy))
                        painter.drawLine(QPointF(vx, vy - 7.0), QPointF(vx, vy - 2.0))
                        painter.drawLine(QPointF(vx, vy + 2.0), QPointF(vx, vy + 7.0))
                    painter.restore()
                self._paint_overlays(painter)
            else:
                self._paint_empty_hint(painter)
        finally:
            painter.end()

    def _paint_empty_hint(self, painter: QPainter) -> None:
        painter.setPen(QColor(160, 160, 160))
        font = painter.font()
        font.setPointSize(11)
        painter.setFont(font)
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "未打开视频")

    def _paint_overlays(self, painter: QPainter) -> None:
        painter.save()
        painter.setClipRect(self.rect())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # ROI overlays (in screen space so handles stay constant size)
        for kind in ("export", "analysis"):
            roi = self._rois.get(kind)
            if roi is None:
                continue
            tl = self.image_to_view(QPointF(roi.x, roi.y))
            br = self.image_to_view(QPointF(roi.x1, roi.y1))
            rect = QRectF(tl, br).normalized()
            if kind == "export" and not self._roi_drag:
                # darken area outside export ROI
                path = QPainterPath()
                path.setFillRule(Qt.FillRule.OddEvenFill)
                path.addRect(QRectF(self.rect()))
                path.addRect(rect)
                painter.fillPath(path, QColor(0, 0, 0, 80))
            color = QColor("#22CC4A") if kind == "export" else QColor("#00C8FF")
            pen = QPen(color)
            pen.setWidthF(2.0)
            if kind == "analysis":
                pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect)
            if kind == self._roi_kind:
                painter.setPen(QPen(QColor(0, 0, 0), 1.0))
                painter.setBrush(QColor(255, 255, 255))
                for hx, hy in roi_handle_positions(roi).values():
                    vp = self.image_to_view(QPointF(hx, hy))
                    painter.drawRect(QRectF(vp.x() - 4.0, vp.y() - 4.0, 8.0, 8.0))

        # selection rubber band
        if self._selection_box is not None:
            p1, p2 = self._selection_box
            rect = QRectF(p1, p2).normalized()
            pen = QPen(QColor("#4DA3FF"), 1.5)
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(QColor(77, 163, 255, 40))
            painter.drawRect(rect)

        # measure line
        if self._measure_line is not None:
            x1, y1, x2, y2 = self._measure_line
            v1 = self.image_to_view(QPointF(x1, y1))
            v2 = self.image_to_view(QPointF(x2, y2))
            pen = QPen(QColor("#FFD400"), 2.0)
            painter.setPen(pen)
            painter.drawLine(v1, v2)
            painter.setBrush(QColor("#FFD400"))
            painter.drawEllipse(v1, 3.0, 3.0)
            painter.drawEllipse(v2, 3.0, 3.0)
            length = math.hypot(x2 - x1, y2 - y1)
            painter.setPen(QColor("#FFD400"))
            painter.drawText(QPointF((v1.x() + v2.x()) / 2.0 + 6.0, (v1.y() + v2.y()) / 2.0 - 6.0), f"{length:.1f} px")

        # sample-pick boxes (positive = green, negative = red)
        for box in self._sample_boxes:
            tl = self.image_to_view(QPointF(box.x, box.y))
            br = self.image_to_view(QPointF(box.x + box.w, box.y + box.h))
            rect = QRectF(tl, br).normalized()
            color = QColor("#33DD66") if box.is_positive else QColor("#FF4455")
            pen = QPen(color, 2.0)
            pen.setStyle(Qt.PenStyle.DashLine if not box.is_positive else Qt.PenStyle.SolidLine)
            fill = QColor(color)
            fill.setAlpha(45)
            painter.setPen(pen)
            painter.setBrush(fill)
            painter.drawRect(rect)
        if self._sample_drag is not None:
            drag = self._sample_drag
            start_img = drag["start_img"]
            cur_img = drag["current_img"]
            tl = self.image_to_view(start_img)
            br = self.image_to_view(cur_img)
            rect = QRectF(tl, br).normalized()
            if rect.width() < 4.0 and rect.height() < 4.0:
                r = 10.0 * max(self._scale, 1e-6)
                rect = QRectF(tl.x() - r, tl.y() - r, 2 * r, 2 * r)
            color = QColor("#FF6677") if drag.get("alt") else QColor("#66FF99")
            pen = QPen(color, 2.0)
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            fill = QColor(color)
            fill.setAlpha(35)
            painter.setBrush(fill)
            painter.drawRect(rect)

        # drag delta hint
        if self._select_press is not None and self._select_press.get("dragging"):
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(
                QPointF(8.0, 18.0),
                f"Δ ({self._drag_delta[0]:.1f}, {self._drag_delta[1]:.1f}) px",
            )
        painter.restore()

    # ----- cursor / helpers ---------------------------------------------
    def _update_cursor(self) -> None:
        if self._space_down or self._panning:
            self.setCursor(Qt.CursorShape.OpenHandCursor if not self._panning else Qt.CursorShape.ClosedHandCursor)
            return
        if self._tool == CanvasTool.PAN:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            return
        if self._tool == CanvasTool.ADD:
            self.setCursor(Qt.CursorShape.CrossCursor)
        elif self._tool == CanvasTool.ROI:
            self.setCursor(Qt.CursorShape.CrossCursor)
        elif self._tool == CanvasTool.MEASURE:
            self.setCursor(Qt.CursorShape.CrossCursor)
        elif self._tool == CanvasTool.SAMPLE_PICK:
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)

    def _emit_cursor(self, view_pos: QPointF) -> None:
        image_pt = self.view_to_image(view_pos)
        in_image = (
            self._image_width > 0
            and self._image_height > 0
            and 0.0 <= image_pt.x() < self._image_width
            and 0.0 <= image_pt.y() < self._image_height
        )
        self.sig_cursor_moved.emit(float(image_pt.x()), float(image_pt.y()), bool(in_image))

    def _image_size(self) -> tuple[int, int]:
        return (self._image_width, self._image_height)

    def _points_list(self) -> list[tuple[int, float, float]]:
        if self._display_list is None:
            return list(self._particle_points)
        return list(self._particle_points)

    def _cancel_active_interaction(self) -> None:
        self._panning = False
        self._select_press = None
        self._selection_box = None
        self._drag_preview_dl = None
        self._drag_delta = (0.0, 0.0)
        if self._roi_drag is not None:
            kind = self._roi_drag.get("kind")
            old = self._roi_drag.get("old_roi")
            if kind in self._rois:
                self._rois[kind] = old
            self._roi_drag = None
        if self._measure_drag is not None:
            self._measure_line = self._measure_drag.get("old_line")
            self._measure_drag = None
        self._sample_drag = None
        self._update_cursor()

    # ----- mouse events --------------------------------------------------
    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        pos = event.position()
        self._emit_cursor(pos)
        button = event.button()
        modifiers = event.modifiers()

        if button == Qt.MouseButton.MiddleButton or (
            button == Qt.MouseButton.LeftButton
            and (self._space_down or self._tool == CanvasTool.PAN)
        ):
            self._panning = True
            self._pan_origin = QPointF(pos)
            self._pan_offset_start = QPointF(self._offset)
            self._update_cursor()
            event.accept()
            return
        if button == Qt.MouseButton.RightButton:
            self._context_menu_guard_until = time.monotonic() + 0.2
            self.show_context_menu(pos)
            event.accept()
            return
        if button != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        if self._image_width <= 0 or self._image_height <= 0:
            return
        image_pt = self.view_to_image(pos)
        if self._tool == CanvasTool.ADD:
            x, y = self._clamp_to_image_pixel(image_pt.x(), image_pt.y())
            self.sig_frame_image_clicked_add.emit(float(x), float(y))
            event.accept()
            return
        if self._tool == CanvasTool.ROI:
            self._roi_press(pos, image_pt)
            event.accept()
            return
        if self._tool == CanvasTool.MEASURE:
            self._measure_press(pos, image_pt, modifiers)
            event.accept()
            return
        if self._tool == CanvasTool.SAMPLE_PICK:
            self._sample_drag = {
                "start_view": QPointF(pos),
                "start_img": QPointF(image_pt),
                "current_view": QPointF(pos),
                "current_img": QPointF(image_pt),
                "alt": bool(modifiers & Qt.KeyboardModifier.AltModifier),
            }
            self.update()
            event.accept()
            return

        # SELECT tool
        custom_fonts = self._resolved_fonts
        _ = custom_fonts
        additive = bool(
            modifiers & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        )
        points = self._points_list()
        hit = hit_test_particles(
            points, (image_pt.x(), image_pt.y()), self.view_transform(), self._particle_radius, 6.0
        )
        self._selection_box = None
        self._drag_preview_dl = None
        self._drag_delta = (0.0, 0.0)
        if hit is not None:
            selection = self._selection
            pending_single = None
            if additive:
                if hit in selection:
                    new_selection = selection - {hit}
                else:
                    new_selection = selection | {hit}
                self._set_selection_and_emit(new_selection)
            else:
                if hit not in selection:
                    self._set_selection_and_emit(frozenset({hit}))
                elif len(selection) > 1:
                    pending_single = hit
            self._select_press = {
                "start_view": QPointF(pos),
                "start_img": QPointF(image_pt),
                "hit": hit,
                "additive": additive,
                "dragging": False,
                "pending_single": pending_single,
                "selection": self._selection,
                "points": points,
            }
        else:
            if not additive and self._selection:
                self._set_selection_and_emit(frozenset())
            elif not additive:
                self._selection = frozenset()
            self._select_press = {
                "start_view": QPointF(pos),
                "start_img": QPointF(image_pt),
                "hit": None,
                "additive": additive,
                "box_dragging": False,
                "box_current_view": QPointF(pos),
                "selection": self._selection,
                "points": points,
            }
            self._selection_box = None
        event.accept()

    def _set_selection_and_emit(self, new_selection: frozenset[int]) -> None:
        if new_selection != self._selection:
            self._selection = new_selection
            self.update()
            self.sig_selection_changed.emit(self._selection)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position()
        self._emit_cursor(pos)
        if self._panning:
            delta = pos - self._pan_origin
            self._offset = QPointF(self._pan_offset_start.x() + delta.x(), self._pan_offset_start.y() + delta.y())
            was_fit = self._fit_mode
            self._fit_mode = False
            if was_fit:
                self._update_fit_overlay()
            self.update()
            event.accept()
            return
        if self._tool == CanvasTool.ROI and self._roi_drag is not None:
            self._roi_move(pos, self.view_to_image(pos))
            event.accept()
            return
        if self._tool == CanvasTool.MEASURE and self._measure_drag is not None:
            self._measure_move(pos, self.view_to_image(pos), event.modifiers())
            event.accept()
            return
        if self._tool == CanvasTool.SAMPLE_PICK and self._sample_drag is not None:
            current_img = self.view_to_image(pos)
            self._sample_drag["current_view"] = QPointF(pos)
            self._sample_drag["current_img"] = current_img
            self.update()
            event.accept()
            return
        if self._tool == CanvasTool.SELECT and self._select_press is not None:
            press = self._select_press
            if press.get("hit") is None:
                if press.get("box_dragging") or (
                    abs(pos.x() - press["start_view"].x()) >= 3.0
                    or abs(pos.y() - press["start_view"].y()) >= 3.0
                ):
                    press["box_dragging"] = True
                    press["box_current_view"] = QPointF(pos)
                    self._selection_box = (press["start_view"], QPointF(pos))
                    self.update()
                event.accept()
                return
            if not press.get("dragging"):
                if (
                    abs(pos.x() - press["start_view"].x()) >= 3.0
                    or abs(pos.y() - press["start_view"].y()) >= 3.0
                ):
                    press["dragging"] = True
            if press.get("dragging"):
                scale = max(self._scale, 1e-9)
                dx = (pos.x() - press["start_view"].x()) / scale
                dy = (pos.y() - press["start_view"].y()) / scale
                if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                    if abs(dx) >= abs(dy):
                        dy = 0.0
                    else:
                        dx = 0.0
                selected_points = [
                    (x, y) for tid, x, y in press["points"] if tid in self._selection
                ]
                dx, dy = clamp_move_delta(
                    selected_points, dx, dy, self._image_width, self._image_height
                )
                self._drag_delta = (dx, dy)
                self._drag_preview_dl = self._make_drag_preview(press["points"], dx, dy)
                self.update()
                event.accept()
                return
        super().mouseMoveEvent(event)

    def _make_drag_preview(
        self, points: list[tuple[int, float, float]], dx: float, dy: float
    ) -> DisplayList | None:
        if self._display_list is None:
            return None
        if dx == 0.0 and dy == 0.0:
            return self._display_list
        primitives = []
        for prim in self._display_list.primitives:
            if isinstance(prim, DrawPoint) and prim.track_id in self._selection:
                primitives.append(replace(prim, x=prim.x + dx, y=prim.y + dy))
            else:
                primitives.append(prim)
        return replace(self._display_list, primitives=tuple(primitives))

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position()
        button = event.button()
        if self._panning and button == Qt.MouseButton.MiddleButton:
            self._panning = False
            self._update_cursor()
            event.accept()
            return
        if button != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            return
        if self._tool == CanvasTool.ROI and self._roi_drag is not None:
            self._roi_release()
            event.accept()
            return
        if self._tool == CanvasTool.MEASURE and self._measure_drag is not None:
            self._measure_release(event.modifiers())
            event.accept()
            return
        if self._tool == CanvasTool.SAMPLE_PICK and self._sample_drag is not None:
            drag = self._sample_drag
            self._sample_drag = None
            start_img = drag["start_img"]
            end_img = self.view_to_image(pos)
            dx_view = abs(pos.x() - drag["start_view"].x())
            dy_view = abs(pos.y() - drag["start_view"].y())
            is_positive = not bool(drag.get("alt")) and not bool(
                event.modifiers() & Qt.KeyboardModifier.AltModifier
            )
            if dx_view < 4.0 and dy_view < 4.0:
                box = SampleBox.from_point(
                    start_img.x(), start_img.y(), half_size=10, is_positive=is_positive
                )
            else:
                x0 = int(round(min(start_img.x(), end_img.x())))
                y0 = int(round(min(start_img.y(), end_img.y())))
                x1 = int(round(max(start_img.x(), end_img.x())))
                y1 = int(round(max(start_img.y(), end_img.y())))
                x1 = max(x0 + 4, x1)
                y1 = max(y0 + 4, y1)
                box = SampleBox(x=x0, y=y0, w=x1 - x0, h=y1 - y0, is_positive=is_positive)
            self._sample_boxes.append(box)
            self.update()
            self.sig_sample_picked.emit(box, is_positive)
            event.accept()
            return
        if self._tool == CanvasTool.SELECT and self._select_press is not None:
            press = self._select_press
            if press.get("hit") is None:
                if press.get("box_dragging"):
                    start_view = press["start_view"]
                    start_img = press["start_img"]
                    current_img = self.view_to_image(pos)
                    rect_img = (
                        min(start_img.x(), current_img.x()),
                        min(start_img.y(), current_img.y()),
                        max(start_img.x(), current_img.x()),
                        max(start_img.y(), current_img.y()),
                    )
                    selected = select_in_rect(press["points"], rect_img)
                    if press.get("additive"):
                        new_selection = self._selection | selected
                    else:
                        new_selection = selected
                    self._set_selection_and_emit(frozenset(new_selection))
                self._selection_box = None
                self._select_press = None
                self.update()
                event.accept()
                return
            if press.get("dragging"):
                dx, dy = self._drag_delta
                selected_ids = [
                    tid for tid, _x, _y in press["points"] if tid in self._selection
                ]
                if selected_ids:
                    delta_map = {int(tid): (float(dx), float(dy)) for tid in selected_ids}
                    self.sig_move_requested.emit(delta_map)
                self._drag_preview_dl = None
                self._drag_delta = (0.0, 0.0)
            else:
                pending_single = press.get("pending_single")
                if pending_single is not None:
                    self._set_selection_and_emit(frozenset({int(pending_single)}))
            self._select_press = None
            self.update()
            event.accept()
            return
        if self._panning and button == Qt.MouseButton.LeftButton:
            self._panning = False
            self._update_cursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    # ----- ROI interaction ------------------------------------------------
    def _roi_press(self, view_pos: QPointF, image_pt: QPointF) -> None:
        kind = self._roi_kind
        roi = self._rois.get(kind)
        tolerance_img = 6.0 / max(self._scale, 1e-9)
        handle = roi_handle_hit(roi, (image_pt.x(), image_pt.y()), tolerance_img) if roi else None
        self._roi_drag = {
            "kind": kind,
            "old_roi": roi,
            "roi": roi,
            "start_img": QPointF(image_pt),
            "start_view": QPointF(view_pos),
            "mode": "resize" if handle and handle != "move" else (handle or "create"),
            "handle": handle,
        }
        if handle in ("move",) and roi is not None:
            self._roi_drag["mode"] = "move"
        self.update()

    def _roi_move(self, view_pos: QPointF, image_pt: QPointF) -> None:
        drag = self._roi_drag
        if drag is None:
            return
        kind = drag["kind"]
        mode = drag["mode"]
        image_size = self._image_size()
        old_roi: ROI | None = drag["old_roi"]
        if mode == "create":
            new_roi = roi_from_drag(
                (drag["start_img"].x(), drag["start_img"].y()),
                (image_pt.x(), image_pt.y()),
                image_size,
                min_size=4,
            )
        elif mode == "move" and old_roi is not None:
            dx = image_pt.x() - drag["start_img"].x()
            dy = image_pt.y() - drag["start_img"].y()
            new_roi = move_roi(old_roi, dx, dy, image_size)
        elif mode == "resize" and old_roi is not None:
            new_roi = resize_roi(
                old_roi,
                drag["handle"],
                (image_pt.x(), image_pt.y()),
                image_size,
                min_size=4,
            )
        else:
            new_roi = old_roi
        if new_roi is not None:
            drag["roi"] = new_roi
            self._rois[kind] = new_roi
            self.sig_roi_changed.emit(kind, new_roi, False)
        self.update()

    def _roi_release(self) -> None:
        drag = self._roi_drag
        self._roi_drag = None
        if drag is None:
            return
        kind = drag["kind"]
        roi: ROI | None = drag.get("roi")
        if drag["mode"] == "create":
            if roi is None:
                self._rois[kind] = drag["old_roi"]
                self.update()
                return
        if roi is None:
            roi = drag["old_roi"]
        self._rois[kind] = roi
        self.sig_roi_changed.emit(kind, roi, True)
        self.update()

    # ----- measure interaction -------------------------------------------
    def _measure_press(self, view_pos: QPointF, image_pt: QPointF, modifiers) -> None:
        x, y = self._clamp_to_image(image_pt.x(), image_pt.y())
        self._measure_drag = {
            "start": (x, y),
            "current": (x, y),
            "start_view": QPointF(view_pos),
            "old_line": self._measure_line,
            "moved": False,
        }
        self._measure_line = (x, y, x, y)
        self.update()

    def _measure_move(self, view_pos: QPointF, image_pt: QPointF, modifiers) -> None:
        drag = self._measure_drag
        if drag is None:
            return
        x1, y1 = drag["start"]
        x2, y2 = self._clamp_to_image(image_pt.x(), image_pt.y())
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            if abs(x2 - x1) >= abs(y2 - y1):
                y2 = y1
            else:
                x2 = x1
            x2, y2 = self._clamp_to_image(x2, y2)
        if abs(view_pos.x() - drag["start_view"].x()) >= 1.0 or abs(
            view_pos.y() - drag["start_view"].y()
        ) >= 1.0:
            drag["moved"] = True
        drag["current"] = (x2, y2)
        self._measure_line = (x1, y1, x2, y2)
        self.update()

    def _measure_release(self, modifiers) -> None:
        drag = self._measure_drag
        self._measure_drag = None
        if drag is None:
            return
        if not drag.get("moved"):
            self._measure_line = drag.get("old_line")
            self.update()
            return
        x1, y1 = drag["start"]
        x2, y2 = drag.get("current", (x1, y1))
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            if abs(x2 - x1) >= abs(y2 - y1):
                y2 = y1
            else:
                x2 = x1
        self._measure_line = (x1, y1, x2, y2)
        self.sig_measure_finished.emit(float(x1), float(y1), float(x2), float(y2))
        self.update()

    # ----- keyboard ------------------------------------------------------
    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        key = event.key()
        if key == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_down = True
            self._update_cursor()
            event.accept()
            return
        if key == Qt.Key.Key_F:
            self.fit_to_window()
            event.accept()
            return
        if key == Qt.Key.Key_Escape:
            if self._sample_drag is not None:
                self._sample_drag = None
                self.update()
                event.accept()
                return
            if self._roi_drag is not None or self._measure_drag is not None:
                # cancel current drag and restore previous state
                if self._roi_drag is not None:
                    kind = self._roi_drag.get("kind")
                    old = self._roi_drag.get("old_roi")
                    if kind in self._rois:
                        self._rois[kind] = old
                    self._roi_drag = None
                    self.sig_roi_changed.emit(kind, old, True)
                if self._measure_drag is not None:
                    self._measure_line = self._measure_drag.get("old_line")
                    self._measure_drag = None
                self.update()
                event.accept()
                return
            if self._tool == CanvasTool.ROI:
                kind = self._roi_kind
                if self._rois.get(kind) is not None:
                    self._rois[kind] = None
                    self.sig_roi_changed.emit(kind, None, True)
                    self.update()
                event.accept()
                return
            if self._tool == CanvasTool.MEASURE:
                self._measure_line = None
                self.update()
                event.accept()
                return
            if self._tool == CanvasTool.SAMPLE_PICK:
                if self._sample_boxes:
                    self._sample_boxes = []
                    self.update()
                    self.sig_sample_boxes_cleared.emit()
                self.sig_sample_pick_cancelled.emit()
                event.accept()
                return
            if self._select_press is not None:
                self._cancel_active_interaction()
                self.update()
                event.accept()
                return
        if self._tool == CanvasTool.SELECT and key in (
            Qt.Key.Key_Left,
            Qt.Key.Key_Right,
            Qt.Key.Key_Up,
            Qt.Key.Key_Down,
        ):
            if not self._selection:
                return
            step = 10.0 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1.0
            dx = -step if key == Qt.Key.Key_Left else step if key == Qt.Key.Key_Right else 0.0
            dy = -step if key == Qt.Key.Key_Up else step if key == Qt.Key.Key_Down else 0.0
            points = [
                (x, y) for tid, x, y in self._points_list() if tid in self._selection
            ]
            if not points:
                return
            dx, dy = clamp_move_delta(points, dx, dy, self._image_width, self._image_height)
            ids = [tid for tid, _x, _y in self._points_list() if tid in self._selection]
            self.sig_move_requested.emit({int(tid): (float(dx), float(dy)) for tid in ids})
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_down = False
            self._update_cursor()
            event.accept()
            return
        super().keyReleaseEvent(event)

    # ----- wheel / resize / focus ---------------------------------------
    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        delta = event.angleDelta().y()
        if delta == 0:
            delta = event.pixelDelta().y()
        if delta == 0:
            event.ignore()
            return
        factor = 1.25 ** (delta / 120.0)
        self.zoom_by(factor, event.position())
        event.accept()

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._fit_mode:
            self.fit_to_window()
        else:
            self.update()
            self._update_fit_overlay()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self._space_down = False
        self._update_cursor()
        super().focusOutEvent(event)

    # ----- context menu ---------------------------------------------------
    def _on_context_menu_requested(self, pos) -> None:
        if time.monotonic() < self._context_menu_guard_until:
            return
        self.show_context_menu(QPointF(pos))

    def show_context_menu(self, view_pos: QPointF | QPoint | tuple[float, float]) -> None:
        if isinstance(view_pos, QPointF):
            pos = view_pos
        elif isinstance(view_pos, QPoint):
            pos = QPointF(view_pos)
        else:
            pos = QPointF(float(view_pos[0]), float(view_pos[1]))
        image_pt = self.view_to_image(pos)
        in_image = (
            self._image_width > 0
            and self._image_height > 0
            and 0.0 <= image_pt.x() <= self._image_width
            and 0.0 <= image_pt.y() <= self._image_height
        )
        points = self._points_list()
        hit = hit_test_particles(
            points, (image_pt.x(), image_pt.y()), self.view_transform(), self._particle_radius, 6.0
        )
        payload = {
            "view_pos": (float(pos.x()), float(pos.y())),
            "image_pos": (float(image_pt.x()), float(image_pt.y())),
            "in_image": bool(in_image),
            "track_id": hit,
            "selection": frozenset(self._selection),
            "roi_kind": self._roi_kind,
        }
        menu = QMenu(self)
        single_id = hit if hit is not None else (
            next(iter(self._selection)) if len(self._selection) == 1 else None
        )

        def add_action(label: str, name: str, extra: dict | None = None, enabled: bool = True):
            action = menu.addAction(label)
            action.setData(name)
            action.setEnabled(enabled)
            action_payload = dict(payload)
            if extra:
                action_payload.update(extra)
            action.triggered.connect(
                lambda checked=False, n=name, p=action_payload: self._on_context_action(n, p)
            )
            return action

        if self._tool == CanvasTool.SAMPLE_PICK:
            add_action(self.tr("退出拾取调参"), "cancel_sample_pick")
        add_action(
            "删除所选观测",
            "delete_observations",
            enabled=bool(self._selection) or hit is not None,
        )
        add_action(
            "删除所选轨迹",
            "delete_tracks",
            enabled=bool(self._selection) or hit is not None,
        )
        add_action(
            "合并所选粒子",
            "merge_selected",
            enabled=len(self._selection) >= 2,
        )
        if single_id is not None:
            add_action(
                "在所选粒子处拆分轨迹",
                "split_track",
                {"track_id": int(single_id)},
            )
            add_action(
                "补齐缺口",
                "interpolate_gap",
                {"track_id": int(single_id)},
            )
            add_action(
                "重命名/改编号",
                "relabel_track",
                {"track_id": int(single_id)},
            )
            add_action(
                "显示/隐藏该粒子",
                "toggle_track_visibility",
                {"track_id": int(single_id)},
            )
        add_action(
            "缩放到所选",
            "zoom_to_selection",
            enabled=bool(self._selection),
        )
        add_action(
            "指定编号添加…",
            "add_with_id",
            {"image_pos": (float(image_pt.x()), float(image_pt.y()))},
            enabled=in_image and self._image_width > 0 and self._image_height > 0,
        )
        add_action(
            "在光标处添加观测",
            "add_observation_at",
            {"image_pos": (float(image_pt.x()), float(image_pt.y()))},
            enabled=in_image and self._image_width > 0 and self._image_height > 0,
        )
        if self._rois.get(self._roi_kind) is not None:
            add_action(
                "清除 ROI",
                "clear_roi",
                {"roi_kind": self._roi_kind},
            )
        if self._measure_line is not None:
            add_action("清除测距", "clear_measure")
        self._context_menu = menu
        global_pos = self.mapToGlobal(QPoint(int(pos.x()), int(pos.y())))
        menu.popup(global_pos)

    def _on_context_action(self, name: str, payload: dict) -> None:
        if name == "clear_roi":
            kind = payload.get("roi_kind", self._roi_kind)
            if kind in self._rois:
                self._rois[kind] = None
                self._roi_drag = None
                self.sig_roi_changed.emit(kind, None, True)
                self.update()
        elif name == "clear_measure":
            self._measure_line = None
            self._measure_drag = None
            self.update()
        self.sig_context_action.emit(name, payload)

    def context_menu(self) -> QMenu | None:
        return self._context_menu
