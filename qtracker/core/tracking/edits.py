"""Pure editing primitives operating on a TrackSet."""

from __future__ import annotations

from typing import Iterable

import numpy as np

from qtracker.core.errors import CoreValidationError
from qtracker.core.models import ObservationSource, Track, TrackSet


def _check_finite(x: float, y: float) -> None:
    if not (np.isfinite(x) and np.isfinite(y)):
        raise CoreValidationError(f"坐标必须为有限数值: ({x}, {y})")


def _finish(ts: TrackSet, previous_revision: int, changed: bool) -> None:
    if changed:
        ts.revision = previous_revision + 1


def set_observation(
    ts: TrackSet,
    track_id: int | None,
    frame: int,
    x: float,
    y: float,
    *,
    source: ObservationSource = ObservationSource.MANUAL,
) -> int:
    if isinstance(frame, bool) or not isinstance(frame, (int, np.integer)) or frame < 0:
        raise CoreValidationError(f"帧号必须为 >=0 的整数: {frame!r}")
    frame = int(frame)
    x = float(x)
    y = float(y)
    _check_finite(x, y)
    source_value = int(source)
    before = ts.revision

    if track_id is None:
        track = ts.add_track([frame], [x], [y], [source_value])
        _finish(ts, before, True)
        return track.id

    if isinstance(track_id, bool) or not isinstance(track_id, (int, np.integer)) or track_id < 1:
        raise CoreValidationError(f"粒子 ID 必须为 >=1 的整数: {track_id!r}")
    track_id = int(track_id)
    track = ts.get(track_id)
    if track is None:
        ts.add_track_with_id(Track(track_id, [frame], [x], [y], [source_value]))
        _finish(ts, before, True)
        return track_id

    frames = track.frames.copy()
    xs = track.xs.copy()
    ys = track.ys.copy()
    sources = track.sources.copy()
    pos = int(np.searchsorted(frames, frame))
    if pos < len(frames) and int(frames[pos]) == frame:
        xs[pos] = x
        ys[pos] = y
        sources[pos] = source_value
    else:
        frames = np.insert(frames, pos, frame).astype(np.int32)
        xs = np.insert(xs, pos, x).astype(np.float32)
        ys = np.insert(ys, pos, y).astype(np.float32)
        sources = np.insert(sources, pos, source_value).astype(np.uint8)
    ts.replace_track(Track(track_id, frames, xs, ys, sources))
    _finish(ts, before, True)
    return track_id


def move_observation(
    ts: TrackSet, track_id: int, frame: int, dx: float, dy: float
) -> tuple[float, float]:
    before = ts.revision
    track = ts.get(int(track_id))
    if track is None:
        raise CoreValidationError(f"轨迹不存在: {track_id}")
    index = track.index_of(int(frame))
    if index is None:
        raise CoreValidationError(f"轨迹 {track_id} 在帧 {frame} 没有观测")
    x = float(track.xs[index]) + float(dx)
    y = float(track.ys[index]) + float(dy)
    _check_finite(x, y)
    xs = track.xs.copy()
    ys = track.ys.copy()
    sources = track.sources.copy()
    xs[index] = x
    ys[index] = y
    sources[index] = int(ObservationSource.MANUAL)
    ts.replace_track(Track(track.id, track.frames, xs, ys, sources))
    _finish(ts, before, True)
    return x, y


def delete_observations(ts: TrackSet, frame: int, track_ids: Iterable[int]) -> None:
    if isinstance(frame, bool) or not isinstance(frame, (int, np.integer)) or frame < 0:
        raise CoreValidationError(f"帧号必须为 >=0 的整数: {frame!r}")
    frame = int(frame)
    ids = [int(tid) for tid in track_ids]
    for tid in ids:
        if ts.get(tid) is None:
            raise CoreValidationError(f"轨迹不存在: {tid}")
    before = ts.revision
    changed = False
    for tid in ids:
        track = ts.get(tid)
        if track is None:
            continue
        index = track.index_of(frame)
        if index is None:
            continue
        changed = True
        if len(track) == 1:
            ts.remove_track(tid)
            continue
        keep = np.ones(len(track), dtype=bool)
        keep[index] = False
        ts.replace_track(
            Track(
                tid,
                track.frames[keep],
                track.xs[keep],
                track.ys[keep],
                track.sources[keep],
            )
        )
    _finish(ts, before, changed)


def delete_tracks(ts: TrackSet, track_ids: Iterable[int]) -> None:
    ids = [int(tid) for tid in track_ids]
    for tid in ids:
        if ts.get(tid) is None:
            raise CoreValidationError(f"轨迹不存在: {tid}")
    before = ts.revision
    for tid in set(ids):
        ts.remove_track(tid)
    _finish(ts, before, bool(ids))


def merge_tracks(ts: TrackSet, track_ids: Iterable[int]) -> int:
    ids = sorted({int(tid) for tid in track_ids})
    if len(ids) < 2:
        raise CoreValidationError("合并至少需要 2 条不同轨迹")
    tracks = []
    for tid in ids:
        track = ts.get(tid)
        if track is None:
            raise CoreValidationError(f"轨迹不存在: {tid}")
        tracks.append(track)
    before = ts.revision
    merged: dict[int, tuple[float, float, int]] = {}
    # ids sorted ascending; overlap keeps the smaller original track ID
    for track in tracks:
        for frame, x, y, source in zip(track.frames, track.xs, track.ys, track.sources):
            key = int(frame)
            if key not in merged:
                merged[key] = (float(x), float(y), int(source))
    frames = sorted(merged.keys())
    xs = np.asarray([merged[f][0] for f in frames], dtype=np.float32)
    ys = np.asarray([merged[f][1] for f in frames], dtype=np.float32)
    sources = np.asarray([merged[f][2] for f in frames], dtype=np.uint8)
    keep_id = ids[0]
    new_track = Track(keep_id, frames, xs, ys, sources)
    for tid in ids[1:]:
        ts.remove_track(tid)
    ts.replace_track(new_track)
    _finish(ts, before, True)
    return keep_id


def split_track(ts: TrackSet, track_id: int, split_frame: int) -> int:
    if isinstance(split_frame, bool) or not isinstance(split_frame, (int, np.integer)) or split_frame < 0:
        raise CoreValidationError(f"拆分帧号必须为 >=0 的整数: {split_frame!r}")
    split_frame = int(split_frame)
    track = ts.get(int(track_id))
    if track is None:
        raise CoreValidationError(f"轨迹不存在: {track_id}")
    left = track.frames < split_frame
    right = ~left
    if not np.any(left) or not np.any(right):
        raise CoreValidationError("拆分帧两侧都必须存在观测")
    before = ts.revision
    new_id = ts.next_id
    ts.replace_track(
        Track(
            track.id,
            track.frames[left],
            track.xs[left],
            track.ys[left],
            track.sources[left],
        )
    )
    new_track = Track(
        new_id,
        track.frames[right],
        track.xs[right],
        track.ys[right],
        track.sources[right],
    )
    ts.add_track_with_id(new_track)
    _finish(ts, before, True)
    return new_id


def relabel_track(ts: TrackSet, old_id: int, new_id: int) -> None:
    if isinstance(new_id, bool) or not isinstance(new_id, (int, np.integer)) or new_id < 1:
        raise CoreValidationError(f"新粒子 ID 必须为 >=1 的整数: {new_id!r}")
    new_id = int(new_id)
    old_id = int(old_id)
    track = ts.get(old_id)
    if track is None:
        raise CoreValidationError(f"轨迹不存在: {old_id}")
    if new_id == old_id:
        return
    if ts.get(new_id) is not None:
        raise CoreValidationError(f"目标粒子 ID 已存在: {new_id}")
    before = ts.revision
    ts.remove_track(old_id)
    new_track = Track(new_id, track.frames, track.xs, track.ys, track.sources)
    ts.add_track_with_id(new_track)
    _finish(ts, before, True)


def interpolate_gap(ts: TrackSet, track_id: int, frame_from: int, frame_to: int) -> int:
    for name, value in (("frame_from", frame_from), ("frame_to", frame_to)):
        if isinstance(value, bool) or not isinstance(value, (int, np.integer)) or value < 0:
            raise CoreValidationError(f"{name} 必须为 >=0 的整数: {value!r}")
    frame_from = int(frame_from)
    frame_to = int(frame_to)
    if frame_from >= frame_to:
        raise CoreValidationError("插值要求 frame_from < frame_to")
    track = ts.get(int(track_id))
    if track is None:
        raise CoreValidationError(f"轨迹不存在: {track_id}")
    idx_from = track.index_of(frame_from)
    idx_to = track.index_of(frame_to)
    if idx_from is None or idx_to is None:
        raise CoreValidationError("插值区间两端必须都有观测")
    before = ts.revision
    x0, y0 = float(track.xs[idx_from]), float(track.ys[idx_from])
    x1, y1 = float(track.xs[idx_to]), float(track.ys[idx_to])
    existing = set(int(f) for f in track.frames)
    new_entries: list[tuple[int, float, float, int]] = []
    for frame in range(int(frame_from) + 1, int(frame_to)):
        if frame in existing:
            continue
        t = (frame - frame_from) / (frame_to - frame_from)
        new_entries.append(
            (frame, x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, int(ObservationSource.INTERPOLATED))
        )
    if not new_entries:
        return 0
    frames = np.concatenate(
        [track.frames, np.asarray([entry[0] for entry in new_entries], dtype=np.int32)]
    )
    xs = np.concatenate(
        [track.xs, np.asarray([entry[1] for entry in new_entries], dtype=np.float32)]
    )
    ys = np.concatenate(
        [track.ys, np.asarray([entry[2] for entry in new_entries], dtype=np.float32)]
    )
    sources = np.concatenate(
        [track.sources, np.asarray([entry[3] for entry in new_entries], dtype=np.uint8)]
    )
    order = np.argsort(frames, kind="stable")
    ts.replace_track(Track(track.id, frames[order], xs[order], ys[order], sources[order]))
    _finish(ts, before, True)
    return len(new_entries)
