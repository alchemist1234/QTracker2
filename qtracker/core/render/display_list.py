"""Platform-independent display list model and builder."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal, Sequence

import numpy as np

from qtracker.core.models import Calibration, TrackSet, VideoMeta
from qtracker.core.params import DisplaySettings, GradientStop
from qtracker.core.render.layout import estimate_text_size, nice_scale_bar_length
from qtracker.core.timebase import TimeBase
from qtracker.core.util import hex_to_rgb, hex_to_rgba, rgb_to_hex, rgba_to_hex


@dataclass(frozen=True)
class DrawPoint:
    x: float
    y: float
    radius: float
    fill: str
    outline: str | None
    outline_width: float
    track_id: int
    selected: bool = False


@dataclass(frozen=True)
class DrawPolyline:
    points: tuple[tuple[float, float], ...]
    colors: tuple[str, ...] | None
    color: str | None
    width: float
    track_id: int


@dataclass(frozen=True)
class DrawLabel:
    x: float
    y: float
    text: str
    font_family: str
    font_size_pt: float
    color: str
    anchor: Literal["left_top", "left_bottom", "right_top", "right_bottom"] = "left_top"


@dataclass(frozen=True)
class DrawRect:
    x: float
    y: float
    w: float
    h: float
    stroke: str | None
    fill: str | None
    stroke_width: float
    dashed: bool = False


@dataclass(frozen=True)
class DrawLine:
    x1: float
    y1: float
    x2: float
    y2: float
    color: str
    width: float


@dataclass(frozen=True)
class DrawScaleBar:
    x: float
    y: float
    length_px: float
    thickness: float
    color: str
    label: str
    font_family: str
    font_size_pt: float


Primitive = DrawPoint | DrawPolyline | DrawLabel | DrawRect | DrawLine | DrawScaleBar


@dataclass(frozen=True)
class DisplayList:
    frame_index: int
    image_width: int
    image_height: int
    primitives: tuple[Primitive, ...]
    build_revision: int


@dataclass(frozen=True)
class ViewState:
    selected_ids: frozenset[int] = frozenset()
    filter_ids: frozenset[int] | None = None  # None = all; empty = no particles
    hover_id: int | None = None


def interpolate_gradient(stops: Sequence[GradientStop], t: float) -> str:
    """Interpolate a list of gradient stops at position t (clamped to [0,1])."""
    return sample_gradient(prepare_gradient(stops), t)


def prepare_gradient(stops: Sequence[GradientStop]) -> tuple[tuple[float, int, int, int, int], ...]:
    """Pre-sort and pre-parse gradient stops for fast per-segment sampling."""
    if not stops:
        raise ValueError("speed_gradient 不能为空")
    ordered = sorted(stops, key=lambda stop: stop.pos)
    prepared = []
    for stop in ordered:
        r, g, b, a = hex_to_rgba(stop.color)
        prepared.append((float(stop.pos), r, g, b, a))
    return tuple(prepared)


def sample_gradient(prepared: Sequence[tuple[float, int, int, int, int]], t: float) -> str:
    t = float(t)
    if t <= prepared[0][0]:
        p0 = prepared[0]
        return rgba_to_hex(p0[1], p0[2], p0[3], p0[4])
    if t >= prepared[-1][0]:
        pn = prepared[-1]
        return rgba_to_hex(pn[1], pn[2], pn[3], pn[4])
    for left, right in zip(prepared, prepared[1:]):
        if left[0] <= t <= right[0]:
            span = right[0] - left[0]
            if span <= 0:
                return rgba_to_hex(right[1], right[2], right[3], right[4])
            ratio = (t - left[0]) / span
            return rgba_to_hex(
                round(left[1] + (right[1] - left[1]) * ratio),
                round(left[2] + (right[2] - left[2]) * ratio),
                round(left[3] + (right[3] - left[3]) * ratio),
                round(left[4] + (right[4] - left[4]) * ratio),
            )
    pn = prepared[-1]
    return rgba_to_hex(pn[1], pn[2], pn[3], pn[4])


def _pick_color(colors: Sequence[str], track_id: int) -> str:
    return colors[(track_id - 1) % len(colors)]


def build_display_list(
    track_set: TrackSet,
    frame_index: int,
    display: DisplaySettings,
    calibration: Calibration,
    timebase: TimeBase,
    view: ViewState | None = None,
) -> DisplayList:
    view = view or ViewState()
    meta: VideoMeta = timebase.meta
    width = int(meta.width)
    height = int(meta.height)
    primitives: list[Primitive] = []
    frame_index = int(frame_index)

    filter_ids = view.filter_ids
    show_particles = bool(display.show_particles)
    show_marks = bool(display.show_marks)
    show_trajectories = bool(display.show_trajectories)
    particle_size = float(display.particle_size_px)
    particle_colors = tuple(display.particle_colors)
    mark_colors = tuple(display.mark_colors)
    mark_size = float(display.mark_size_pt)
    mark_font = display.mark_font
    same_mark_color = bool(display.same_mark_color_with_particle)
    trajectory_colors = tuple(display.trajectory_colors)
    trajectory_width = float(display.trajectory_width_px)
    same_trajectory_color = bool(display.same_trajectory_color_with_particle)
    trajectory_with_speed = bool(display.trajectory_color_with_speed)
    trail_mode = display.trail_mode
    trail_n_frames = int(display.trail_n_frames)
    speed_units_um = display.speed_units == "um"
    min_color_speed = float(display.min_color_speed)
    max_color_speed = float(display.max_color_speed)
    frame_tracks = track_set.frame_tracks(frame_index)
    selected_ids = view.selected_ids

    def visible(track_id: int) -> bool:
        return filter_ids is None or track_id in filter_ids

    # Frame label (1-based original frame number)
    if display.show_frame_label and display.frame_label_colors:
        color = display.frame_label_colors[frame_index % len(display.frame_label_colors)]
        pos = display.frame_label_pos
        if pos == "left_top":
            fx, fy, anchor = 0.0, 0.0, "left_top"
        elif pos == "left_bottom":
            fx, fy, anchor = 0.0, float(height), "left_bottom"
        elif pos == "right_top":
            fx, fy, anchor = float(width), 0.0, "right_top"
        else:
            fx, fy, anchor = float(width), float(height), "right_bottom"
        primitives.append(
            DrawLabel(
                x=fx,
                y=fy,
                text=str(frame_index + 1),
                font_family=display.frame_label_font,
                font_size_pt=float(display.frame_label_size_pt),
                color=color,
                anchor=anchor,
            )
        )

    visible_particles = {
        tid: pos for tid, pos in frame_tracks.items() if visible(tid)
    }

    # Points and marks
    for tid in sorted(visible_particles):
        x, y = visible_particles[tid]
        if show_particles:
            color = particle_colors[(tid - 1) % len(particle_colors)]
            primitives.append(
                DrawPoint(
                    x=float(x),
                    y=float(y),
                    radius=particle_size,
                    fill=color,
                    outline=color,
                    outline_width=1.0,
                    track_id=tid,
                    selected=tid in selected_ids,
                )
            )
        if show_marks:
            if same_mark_color:
                mark_color = particle_colors[(tid - 1) % len(particle_colors)]
            else:
                mark_color = mark_colors[(tid - 1) % len(mark_colors)]
            text = str(tid)
            est_w, est_h = estimate_text_size(text, mark_size)
            lx = float(x) - particle_size - est_w
            ly = float(y) - particle_size - est_h
            if lx < 0:
                lx = float(x) + particle_size
            if ly < 0:
                ly = float(y) + particle_size
            primitives.append(
                DrawLabel(
                    x=lx,
                    y=ly,
                    text=text,
                    font_family=mark_font,
                    font_size_pt=mark_size,
                    color=mark_color,
                    anchor="left_top",
                )
            )

    # Trajectories (only tracks present in current frame, matching legacy behavior)
    prepared_gradient = None
    if show_trajectories:
        for track in track_set:
            tid = track.id
            if filter_ids is not None and tid not in filter_ids:
                continue
            frames_arr = track.frames
            n_points = len(frames_arr)
            if n_points == 0:
                continue
            if int(frames_arr[-1]) == frame_index:
                pos = n_points - 1
            else:
                pos = int(np.searchsorted(frames_arr, frame_index))
                if pos >= n_points or int(frames_arr[pos]) != frame_index:
                    continue
            if trail_mode == "all":
                start_idx = 0
            else:
                threshold = frame_index - trail_n_frames + 1
                if int(frames_arr[0]) >= threshold:
                    start_idx = 0
                else:
                    start_idx = int(np.searchsorted(frames_arr, threshold, side="left"))
            end_idx = pos + 1
            if end_idx - start_idx < 2:
                continue
            xs_list = track.xs[start_idx:end_idx].tolist()
            ys_list = track.ys[start_idx:end_idx].tolist()
            points = tuple(zip(xs_list, ys_list))
            if not trajectory_with_speed:
                if same_trajectory_color:
                    color = particle_colors[(tid - 1) % len(particle_colors)]
                else:
                    color = trajectory_colors[(tid - 1) % len(trajectory_colors)]
                primitives.append(
                    DrawPolyline(
                        points=points,
                        colors=None,
                        color=color,
                        width=trajectory_width,
                        track_id=tid,
                    )
                )
            else:
                scale = (
                    1.0 / calibration.px_per_um
                    if speed_units_um and calibration.px_per_um
                    else 1.0
                )
                frames_list = track.frames[start_idx:end_idx].tolist()
                segment_colors: list[str] = []
                speed_span = max_color_speed - min_color_speed
                if prepared_gradient is None:
                    prepared_gradient = prepare_gradient(display.speed_gradient)
                min_speed = min_color_speed
                is_vfr = timebase.is_vfr
                fps_value = float(timebase.fps) if not is_vfr and timebase.fps > 0 else 0.0
                cache_speed_colors: dict[float, str] = {}
                for i in range(len(points) - 1):
                    distance = math.hypot(
                        xs_list[i + 1] - xs_list[i], ys_list[i + 1] - ys_list[i]
                    ) * scale
                    if is_vfr or fps_value <= 0:
                        try:
                            dt = timebase.frame_interval(int(frames_list[i]), int(frames_list[i + 1]))
                        except ValueError:
                            dt = 0.0
                    else:
                        dt = (int(frames_list[i + 1]) - int(frames_list[i])) / fps_value
                    speed = distance / dt if dt > 0 else 0.0
                    t = (speed - min_speed) / speed_span if speed_span > 0 else 0.0
                    t = max(0.0, min(1.0, t))
                    key_t = round(t, 5)
                    cached_color = cache_speed_colors.get(key_t)
                    if cached_color is None:
                        cached_color = sample_gradient(prepared_gradient, t)
                        cache_speed_colors[key_t] = cached_color
                    segment_colors.append(cached_color)
                primitives.append(
                    DrawPolyline(
                        points=points,
                        colors=tuple(segment_colors),
                        color=None,
                        width=trajectory_width,
                        track_id=tid,
                    )
                )

    # Scale bar
    if display.show_scale_bar:
        target_px = max(1.0, 0.15 * width)
        length_px, label = nice_scale_bar_length(target_px, calibration.px_per_um)
        thickness = 4.0
        margin = 12.0
        primitives.append(
            DrawScaleBar(
                x=margin,
                y=float(height) - margin - thickness,
                length_px=float(length_px),
                thickness=thickness,
                color=display.scale_bar_color,
                label=label,
                font_family="",
                font_size_pt=float(display.scale_bar_font_size_pt),
            )
        )

    return DisplayList(
        frame_index=frame_index,
        image_width=width,
        image_height=height,
        primitives=tuple(primitives),
        build_revision=track_set.revision,
    )
