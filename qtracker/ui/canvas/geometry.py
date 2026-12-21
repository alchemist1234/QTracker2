"""Pure geometry helpers for the canvas (no Qt widgets, easy to unit test)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

from qtracker.core.models import ROI


@dataclass(frozen=True)
class ViewTransform:
    scale: float
    ox: float
    oy: float

    def to_view(self, x: float, y: float) -> tuple[float, float]:
        return (x * self.scale + self.ox, y * self.scale + self.oy)

    def to_image(self, x: float, y: float) -> tuple[float, float]:
        if self.scale == 0:
            return (0.0, 0.0)
        return ((x - self.ox) / self.scale, (y - self.oy) / self.scale)

    @classmethod
    def fit(
        cls,
        image_size: tuple[float, float] | Sequence[float],
        view_size: tuple[float, float] | Sequence[float],
        margin: float = 0.98,
    ) -> "ViewTransform":
        iw, ih = float(image_size[0]), float(image_size[1])
        vw, vh = float(view_size[0]), float(view_size[1])
        if iw <= 0 or ih <= 0 or vw <= 0 or vh <= 0:
            return cls(1.0, 0.0, 0.0)
        scale = min(vw / iw, vh / ih) * float(margin)
        if scale <= 0:
            scale = 1e-6
        ox = (vw - iw * scale) / 2.0
        oy = (vh - ih * scale) / 2.0
        return cls(scale, ox, oy)


def hit_test_particles(
    points: Sequence[tuple[int, float, float]],
    image_xy: tuple[float, float] | Sequence[float],
    transform: ViewTransform,
    radius_px: float,
    tolerance_screen: float = 6.0,
) -> int | None:
    """Return the closest particle whose screen distance is within threshold.

    Points are ``(track_id, x, y)`` in image coordinates. Ties resolve to the
    smaller track id for deterministic behaviour.
    """
    if not points:
        return None
    px, py = transform.to_view(float(image_xy[0]), float(image_xy[1]))
    threshold = max(float(radius_px) * transform.scale + 3.0, float(tolerance_screen))
    threshold_sq = threshold * threshold
    best_id: int | None = None
    best_dist_sq = math.inf
    for track_id, x, y in points:
        vx, vy = transform.to_view(float(x), float(y))
        d2 = (vx - px) ** 2 + (vy - py) ** 2
        if d2 <= threshold_sq:
            if (
                d2 < best_dist_sq - 1e-12
                or (abs(d2 - best_dist_sq) <= 1e-12 and (best_id is None or track_id < best_id))
            ):
                best_dist_sq = d2
                best_id = int(track_id)
    return best_id


def select_in_rect(
    points: Sequence[tuple[int, float, float]],
    rect_image: tuple[float, float, float, float] | Sequence[float] | ROI,
) -> frozenset[int]:
    """Select particles inside an image-space rectangle ``(x0, y0, x1, y1)`` or ROI."""
    if isinstance(rect_image, ROI):
        x0, y0, x1, y1 = (
            float(rect_image.x),
            float(rect_image.y),
            float(rect_image.x1),
            float(rect_image.y1),
        )
    else:
        x0, y0, x1, y1 = (
            float(rect_image[0]),
            float(rect_image[1]),
            float(rect_image[2]),
            float(rect_image[3]),
        )
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    selected: set[int] = set()
    for track_id, x, y in points:
        if x0 <= float(x) <= x1 and y0 <= float(y) <= y1:
            selected.add(int(track_id))
    return frozenset(selected)


def clamp_move_delta(
    points: Sequence[tuple[float, float]],
    dx: float,
    dy: float,
    width: int,
    height: int,
) -> tuple[float, float]:
    """Clamp a translation so all points stay within ``[0, width-1] x [0, height-1]``."""
    dx = float(dx)
    dy = float(dy)
    if not points or width <= 0 or height <= 0:
        return dx, dy
    xs = [float(p[0]) for p in points]
    ys = [float(p[1]) for p in points]
    max_x = float(width - 1)
    max_y = float(height - 1)
    min_x_val, max_x_val = min(xs), max(xs)
    min_y_val, max_y_val = min(ys), max(ys)

    lo_x, hi_x = -min_x_val, max_x - max_x_val
    lo_y, hi_y = -min_y_val, max_y - max_y_val
    if lo_x <= hi_x:
        dx = min(max(dx, lo_x), hi_x)
    else:
        # Points already span wider than the image; keep relative motion at 0
        # as close to valid as possible.
        dx = 0.0
    if lo_y <= hi_y:
        dy = min(max(dy, lo_y), hi_y)
    else:
        dy = 0.0
    return dx, dy


ROI_HANDLES = ("nw", "n", "ne", "e", "se", "s", "sw", "w")


def roi_handle_positions(roi: ROI) -> dict[str, tuple[float, float]]:
    x0, y0, x1, y1 = float(roi.x), float(roi.y), float(roi.x1), float(roi.y1)
    mx, my = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    return {
        "nw": (x0, y0),
        "n": (mx, y0),
        "ne": (x1, y0),
        "e": (x1, my),
        "se": (x1, y1),
        "s": (mx, y1),
        "sw": (x0, y1),
        "w": (x0, my),
    }


def roi_handle_hit(
    roi: ROI,
    image_xy: tuple[float, float] | Sequence[float],
    tolerance_px: float,
) -> str | None:
    if roi is None:
        return None
    px, py = float(image_xy[0]), float(image_xy[1])
    tol = float(tolerance_px)
    best_handle: str | None = None
    best_dist = math.inf
    # Check handles starting with corners (natural priority), nearest wins with
    # deterministic order on ties.
    for handle, (hx, hy) in roi_handle_positions(roi).items():
        d = math.hypot(px - hx, py - hy)
        if d <= tol and (d < best_dist - 1e-12 or (abs(d - best_dist) <= 1e-12 and best_handle is None)):
            best_dist = d
            best_handle = handle
    if best_handle is not None:
        return best_handle
    if float(roi.x) <= px <= float(roi.x1) and float(roi.y) <= py <= float(roi.y1):
        return "move"
    return None


def move_roi(
    roi: ROI,
    dx: float,
    dy: float,
    image_size: tuple[int, int] | Sequence[int],
) -> ROI:
    width, height = int(image_size[0]), int(image_size[1])
    x = float(roi.x) + float(dx)
    y = float(roi.y) + float(dy)
    x = min(max(0.0, x), max(0.0, float(width - roi.w)))
    y = min(max(0.0, y), max(0.0, float(height - roi.h)))
    return ROI(int(round(x)), int(round(y)), int(roi.w), int(roi.h))


def roi_from_drag(
    start_xy: tuple[float, float] | Sequence[float],
    current_xy: tuple[float, float] | Sequence[float],
    image_size: tuple[int, int] | Sequence[int],
    min_size: int = 4,
) -> ROI | None:
    width, height = int(image_size[0]), int(image_size[1])
    if width <= 0 or height <= 0:
        return None
    sx = min(max(0.0, float(start_xy[0])), float(width))
    sy = min(max(0.0, float(start_xy[1])), float(height))
    cx = min(max(0.0, float(current_xy[0])), float(width))
    cy = min(max(0.0, float(current_xy[1])), float(height))
    x0, x1 = sorted((sx, cx))
    y0, y1 = sorted((sy, cy))
    min_w = min(float(min_size), float(width))
    min_h = min(float(min_size), float(height))
    if x1 - x0 < min_w:
        if cx < sx:
            x0 = max(0.0, x1 - min_w)
            x1 = x0 + min_w
        else:
            x1 = min(float(width), x0 + min_w)
            x0 = max(0.0, x1 - min_w)
    if y1 - y0 < min_h:
        if cy < sy:
            y0 = max(0.0, y1 - min_h)
            y1 = y0 + min_h
        else:
            y1 = min(float(height), y0 + min_h)
            y0 = max(0.0, y1 - min_h)
    xi = max(0, min(width - 1, int(round(x0))))
    yi = max(0, min(height - 1, int(round(y0))))
    w = max(1, int(round(x1)) - xi)
    h = max(1, int(round(y1)) - yi)
    w = min(w, width - xi)
    h = min(h, height - yi)
    if w <= 0 or h <= 0:
        return None
    return ROI(xi, yi, w, h)


def resize_roi(
    roi: ROI,
    handle: str,
    image_xy: tuple[float, float] | Sequence[float],
    image_size: tuple[int, int] | Sequence[int],
    min_size: int = 4,
    *,
    origin: tuple[float, float] | Sequence[float] | None = None,
) -> ROI:
    """Resize/move a ROI using a handle.

    For resize handles ``image_xy`` is the pointer position in image space.
    For ``"move"``, if ``origin`` is given ``image_xy`` is the pointer position
    and the translation is measured from ``origin``; without ``origin`` the
    supplied ``image_xy`` is treated as the translation delta.
    """
    width, height = int(image_size[0]), int(image_size[1])
    if width <= 0 or height <= 0:
        return roi
    if handle == "move":
        if origin is None:
            dx, dy = float(image_xy[0]), float(image_xy[1])
        else:
            dx = float(image_xy[0]) - float(origin[0])
            dy = float(image_xy[1]) - float(origin[1])
        return move_roi(roi, dx, dy, (width, height))
    if handle not in ROI_HANDLES:
        return roi

    px = min(max(0.0, float(image_xy[0])), float(width))
    py = min(max(0.0, float(image_xy[1])), float(height))
    x0 = float(roi.x)
    y0 = float(roi.y)
    x1 = float(roi.x1)
    y1 = float(roi.y1)

    min_w = min(float(min_size), float(width))
    min_h = min(float(min_size), float(height))
    if "w" in handle:
        x0 = max(0.0, min(px, x1 - min_w))
        if x0 == 0.0 and x1 < min_w:
            x1 = min(float(width), min_w)
    if "e" in handle:
        x1 = min(float(width), max(px, x0 + min_w))
        if x1 == float(width) and x1 - x0 < min_w:
            x0 = max(0.0, x1 - min_w)
    if "n" in handle:
        y0 = max(0.0, min(py, y1 - min_h))
        if y0 == 0.0 and y1 < min_h:
            y1 = min(float(height), min_h)
    if "s" in handle:
        y1 = min(float(height), max(py, y0 + min_h))
        if y1 == float(height) and y1 - y0 < min_h:
            y0 = max(0.0, y1 - min_h)
    x0 = min(max(0.0, x0), float(width))
    x1 = min(max(0.0, x1), float(width))
    y0 = min(max(0.0, y0), float(height))
    y1 = min(max(0.0, y1), float(height))

    xi = int(round(x0))
    yi = int(round(y0))
    xj = int(round(x1))
    yj = int(round(y1))
    xi = max(0, min(width - 1, xi))
    yi = max(0, min(height - 1, yi))
    w = max(1, xj - xi)
    h = max(1, yj - yi)
    w = min(w, width - xi)
    h = min(h, height - yi)
    return ROI(xi, yi, w, h)
