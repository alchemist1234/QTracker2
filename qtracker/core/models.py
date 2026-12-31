"""Core domain data models: frame ranges, ROIs, metadata, calibration, tracks."""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from enum import IntEnum
from fractions import Fraction

import numpy as np

from qtracker.core.errors import CoreValidationError


def _as_fraction(value, name: str) -> Fraction:
    if isinstance(value, Fraction):
        result = value
    elif isinstance(value, int):
        result = Fraction(value)
    elif isinstance(value, float):
        result = Fraction(str(value)).limit_denominator(1_000_000)
    elif isinstance(value, str):
        try:
            result = Fraction(value)
        except (ValueError, ZeroDivisionError) as exc:
            raise CoreValidationError(f"{name} 不是合法的数值或分数: {value!r}", cause=exc) from exc
    else:
        raise CoreValidationError(f"{name} 必须是数值或分数，实际为 {type(value).__name__}")
    if result <= 0:
        raise CoreValidationError(f"{name} 必须大于 0，实际为 {result}")
    return result


@dataclass(frozen=True)
class FrameRange:
    """Half-open 0-based frame range ``[start, end)``."""

    start: int
    end: int

    def __post_init__(self):
        if not isinstance(self.start, (int, np.integer)) or not isinstance(self.end, (int, np.integer)):
            raise CoreValidationError("FrameRange 的 start/end 必须是整数")
        if self.start < 0:
            raise CoreValidationError(f"FrameRange.start 不能为负: {self.start}")
        if self.end <= self.start:
            raise CoreValidationError(f"FrameRange.end 必须大于 start: [{self.start}, {self.end})")

    @property
    def count(self) -> int:
        return self.end - self.start

    def contains(self, frame: int) -> bool:
        return self.start <= frame < self.end

    def clamp(self, total_frames: int) -> FrameRange:
        if total_frames <= 0:
            raise CoreValidationError("视频帧数无效，无法裁剪帧范围")
        new_start = max(0, min(self.start, total_frames))
        new_end = max(0, min(self.end, total_frames))
        if new_end <= new_start:
            raise CoreValidationError(f"帧范围 [{self.start}, {self.end}) 超出视频总帧数 {total_frames}")
        return FrameRange(new_start, new_end)

    def intersect(self, other: FrameRange) -> FrameRange | None:
        start = max(self.start, other.start)
        end = min(self.end, other.end)
        if end <= start:
            return None
        return FrameRange(start, end)


@dataclass(frozen=True)
class ROI:
    """Integer pixel rectangle ``[x, x+w) x [y, y+h)``."""

    x: int
    y: int
    w: int
    h: int

    def __post_init__(self):
        for name in ("x", "y", "w", "h"):
            if not isinstance(getattr(self, name), (int, np.integer)):
                raise CoreValidationError(f"ROI.{name} 必须是整数")
        if self.x < 0 or self.y < 0:
            raise CoreValidationError(f"ROI 原点不能为负: ({self.x}, {self.y})")
        if self.w <= 0 or self.h <= 0:
            raise CoreValidationError(f"ROI 宽高必须大于 0: ({self.w}, {self.h})")

    @property
    def x1(self) -> int:
        return self.x + self.w

    @property
    def y1(self) -> int:
        return self.y + self.h

    def clamp(self, width: int, height: int) -> ROI | None:
        if width <= 0 or height <= 0:
            return None
        x0 = max(0, min(self.x, width))
        y0 = max(0, min(self.y, height))
        x1 = max(0, min(self.x1, width))
        y1 = max(0, min(self.y1, height))
        if x1 <= x0 or y1 <= y0:
            return None
        return ROI(x0, y0, x1 - x0, y1 - y0)

    @classmethod
    def from_xyxy(cls, x0: int, y0: int, x1: int, y1: int) -> ROI:
        if x1 <= x0 or y1 <= y0:
            raise CoreValidationError(f"无效的 ROI 边界: ({x0}, {y0}, {x1}, {y1})")
        if x0 < 0 or y0 < 0:
            raise CoreValidationError(f"ROI 原点不能为负: ({x0}, {y0})")
        return cls(int(x0), int(y0), int(x1 - x0), int(y1 - y0))

    def to_xyxy(self) -> tuple[int, int, int, int]:
        return self.x, self.y, self.x1, self.y1

    def to_list(self) -> list[int]:
        return [self.x, self.y, self.w, self.h]


@dataclass(frozen=True)
class VideoMeta:
    width: int
    height: int
    fps: Fraction
    frame_count: int | None
    rotation: int = 0
    duration_s: float | None = None
    codec: str | None = None
    pixel_format: str | None = None
    is_vfr: bool = False
    bit_depth: int | None = None

    def __post_init__(self):
        if self.width <= 0 or self.height <= 0:
            raise CoreValidationError(f"视频尺寸无效: {self.width}x{self.height}")
        object.__setattr__(self, "fps", _as_fraction(self.fps, "VideoMeta.fps"))
        if self.frame_count is not None and self.frame_count < 0:
            raise CoreValidationError(f"视频帧数不能为负: {self.frame_count}")
        if self.rotation not in (0, 90, 180, 270):
            raise CoreValidationError(f"旋转角度必须为 0/90/180/270，实际为 {self.rotation}")
        if self.duration_s is not None and self.duration_s < 0:
            raise CoreValidationError(f"视频时长不能为负: {self.duration_s}")


@dataclass(frozen=True)
class Calibration:
    px_per_um: float | None = None
    fps_override: Fraction | None = None
    note: str = ""

    def __post_init__(self):
        if self.px_per_um is not None:
            if (
                not isinstance(self.px_per_um, (int, float))
                or not math.isfinite(float(self.px_per_um))
                or self.px_per_um <= 0
            ):
                raise CoreValidationError(f"比例尺 px_per_um 必须大于 0 且为有限数: {self.px_per_um}")
            object.__setattr__(self, "px_per_um", float(self.px_per_um))
        if self.fps_override is not None:
            object.__setattr__(self, "fps_override", _as_fraction(self.fps_override, "fps_override"))


class ObservationSource(IntEnum):
    AUTO = 0
    MANUAL = 1
    INTERPOLATED = 2


class Track:
    """A single particle trajectory stored as parallel NumPy arrays."""

    __slots__ = ("id", "frames", "xs", "ys", "sources")

    def __init__(self, track_id: int, frames, xs, ys, sources=None):
        if not isinstance(track_id, (int, np.integer)) or int(track_id) < 1:
            raise CoreValidationError(f"粒子 ID 必须为 >=1 的整数，实际为 {track_id!r}")
        self.id = int(track_id)
        frames_arr = np.asarray(frames)
        if frames_arr.size and not np.issubdtype(frames_arr.dtype, np.integer):
            raise CoreValidationError(f"轨迹 {self.id} 的 frames 必须是整数数组，实际为 {frames_arr.dtype}")
        self.frames = np.ascontiguousarray(frames_arr, dtype=np.int32).reshape(-1)
        self.xs = np.ascontiguousarray(xs, dtype=np.float32).reshape(-1)
        self.ys = np.ascontiguousarray(ys, dtype=np.float32).reshape(-1)
        if sources is None:
            self.sources = np.zeros(len(self.frames), dtype=np.uint8)
        else:
            sources_arr = np.asarray(sources)
            if sources_arr.size and not np.issubdtype(sources_arr.dtype, np.integer):
                raise CoreValidationError(f"轨迹 {self.id} 的 sources 必须是整数数组，实际为 {sources_arr.dtype}")
            self.sources = np.ascontiguousarray(sources_arr, dtype=np.uint8).reshape(-1)
        self.validate()
        self.frames.setflags(write=False)
        self.xs.setflags(write=False)
        self.ys.setflags(write=False)
        self.sources.setflags(write=False)

    @classmethod
    def _from_trusted(cls, track_id: int, frames, xs, ys, sources=None) -> Track:
        """Internal constructor for arrays produced by trusted core paths.

        The caller must run ``TrackSet.validate()`` (which calls
        ``Track.validate()``) before exposing the data; this avoids duplicate
        validation while constructing analysis results.
        """
        obj = cls.__new__(cls)
        obj.id = int(track_id)
        obj.frames = np.ascontiguousarray(frames, dtype=np.int32).reshape(-1)
        obj.xs = np.ascontiguousarray(xs, dtype=np.float32).reshape(-1)
        obj.ys = np.ascontiguousarray(ys, dtype=np.float32).reshape(-1)
        if sources is None:
            obj.sources = np.zeros(len(obj.frames), dtype=np.uint8)
        else:
            obj.sources = np.ascontiguousarray(sources, dtype=np.uint8).reshape(-1)
        obj.frames.setflags(write=False)
        obj.xs.setflags(write=False)
        obj.ys.setflags(write=False)
        obj.sources.setflags(write=False)
        return obj

    def __len__(self) -> int:
        return int(len(self.frames))

    def validate(self) -> None:
        n = len(self.frames)
        if len(self.xs) != n or len(self.ys) != n:
            raise CoreValidationError(
                f"轨迹 {self.id} 的 frames/xs/ys 长度不一致: {len(self.frames)}/{len(self.xs)}/{len(self.ys)}"
            )
        if len(self.sources) != n:
            raise CoreValidationError(f"轨迹 {self.id} 的 sources 长度不一致: {len(self.sources)} != {n}")
        if n > 0:
            if np.any(self.frames < 0):
                raise CoreValidationError(f"轨迹 {self.id} 含负帧号")
            if n > 1 and np.any(np.diff(self.frames.astype(np.int64)) <= 0):
                raise CoreValidationError(f"轨迹 {self.id} 的帧号必须严格递增且不重复")
            if not np.all(np.isfinite(self.xs)) or not np.all(np.isfinite(self.ys)):
                raise CoreValidationError(f"轨迹 {self.id} 含 NaN/Inf 坐标")
            if np.any(self.sources > int(ObservationSource.INTERPOLATED)):
                raise CoreValidationError(f"轨迹 {self.id} 含非法观测来源值")

    def copy(self) -> Track:
        # Fast structural copy: arrays are copied and made read-only like a
        # freshly constructed Track, without re-running full validation.
        cloned = Track.__new__(Track)
        cloned.id = self.id
        cloned.frames = np.ascontiguousarray(self.frames.copy(), dtype=np.int32)
        cloned.xs = np.ascontiguousarray(self.xs.copy(), dtype=np.float32)
        cloned.ys = np.ascontiguousarray(self.ys.copy(), dtype=np.float32)
        cloned.sources = np.ascontiguousarray(self.sources.copy(), dtype=np.uint8)
        cloned.frames.setflags(write=False)
        cloned.xs.setflags(write=False)
        cloned.ys.setflags(write=False)
        cloned.sources.setflags(write=False)
        return cloned

    def get(self, frame: int) -> tuple[float, float] | None:
        if len(self.frames) == 0:
            return None
        pos = int(np.searchsorted(self.frames, frame))
        if pos < len(self.frames) and int(self.frames[pos]) == frame:
            return float(self.xs[pos]), float(self.ys[pos])
        return None

    def index_of(self, frame: int) -> int | None:
        if len(self.frames) == 0:
            return None
        pos = int(np.searchsorted(self.frames, frame))
        if pos < len(self.frames) and int(self.frames[pos]) == frame:
            return pos
        return None

    def __repr__(self) -> str:  # pragma: no cover - debug helper
        return f"Track(id={self.id}, observations={len(self)})"


CSR_DTYPES = {
    "offsets": np.int64,
    "track_ids": np.int32,
    "frames": np.int32,
    "xs": np.float32,
    "ys": np.float32,
    "sources": np.uint8,
    "next_id": np.int32,
}


class TrackSet:
    """Mutable collection of tracks with an incrementally maintained frame index."""

    def __init__(self):
        self._tracks: dict[int, Track] = {}
        self._frame_index: dict[int, list[tuple[int, int]]] = {}
        self.next_id: int = 1
        self.revision: int = 0

    # ----- queries -------------------------------------------------------
    def ids(self) -> list[int]:
        return sorted(self._tracks.keys())

    def __len__(self) -> int:
        return len(self._tracks)

    def __iter__(self) -> Iterator[Track]:
        for track_id in self.ids():
            yield self._tracks[track_id]

    def get(self, track_id: int) -> Track | None:
        return self._tracks.get(int(track_id))

    def frame_tracks(self, frame: int) -> dict[int, tuple[float, float]]:
        entries = sorted(self._frame_index.get(int(frame), ()))
        result: dict[int, tuple[float, float]] = {}
        for track_id, obs_index in entries:
            track = self._tracks.get(track_id)
            if track is None or obs_index >= len(track):
                continue
            result[track_id] = (float(track.xs[obs_index]), float(track.ys[obs_index]))
        return result

    def track_position_at(self, track_id: int, frame: int) -> tuple[float, float] | None:
        track = self._tracks.get(int(track_id))
        if track is None:
            return None
        return track.get(int(frame))

    def tracks_in_frame(self, frame: int) -> list[int]:
        return sorted({track_id for track_id, _ in self._frame_index.get(int(frame), ())})

    def all_observation_count(self) -> int:
        return sum(len(track) for track in self._tracks.values())

    def frame_bounds(self, track_id: int) -> tuple[int, int] | None:
        track = self._tracks.get(int(track_id))
        if track is None or len(track) == 0:
            return None
        return int(track.frames[0]), int(track.frames[-1])

    # ----- index helpers -------------------------------------------------
    def _index_add(self, track: Track) -> None:
        tid = track.id
        frame_index = self._frame_index
        for obs_index, frame in enumerate(track.frames.tolist()):
            frame_index.setdefault(frame, []).append((tid, obs_index))

    def _index_remove(self, track: Track) -> None:
        for frame in track.frames.tolist():
            entries = self._frame_index.get(frame)
            if entries is None:
                continue
            remaining = [(tid, idx) for tid, idx in entries if tid != track.id]
            if remaining:
                self._frame_index[frame] = remaining
            else:
                del self._frame_index[frame]

    def _build_index_bulk(self, tracks: list[Track]) -> None:
        self._frame_index.clear()
        nonempty = [track for track in tracks if len(track)]
        if not nonempty:
            return
        frames = np.concatenate([track.frames for track in nonempty]).astype(np.int64, copy=False)
        tids = np.repeat(
            np.asarray([track.id for track in nonempty], dtype=np.int64),
            [len(track) for track in nonempty],
        )
        obs = np.concatenate([np.arange(len(track), dtype=np.int64) for track in nonempty])
        order = np.argsort(frames, kind="stable")
        frames = frames[order]
        tids = tids[order]
        obs = obs[order]
        unique_frames, starts, counts = np.unique(frames, return_index=True, return_counts=True)
        tids_list = tids.tolist()
        obs_list = obs.tolist()
        frame_index = self._frame_index
        for frame, start, count in zip(unique_frames.tolist(), starts.tolist(), counts.tolist(), strict=False):
            end = start + count
            frame_index[int(frame)] = list(zip(tids_list[start:end], obs_list[start:end], strict=False))

    def rebuild_index(self) -> None:
        self._frame_index.clear()
        for track in self._tracks.values():
            self._index_add(track)

    # ----- construction --------------------------------------------------
    @classmethod
    def from_tracks(cls, tracks: Iterable[Track], next_id: int | None = None) -> TrackSet:
        result = cls()
        seen: set[int] = set()
        max_id = 0
        validated: list[Track] = []
        for track in tracks:
            if not isinstance(track, Track):
                raise CoreValidationError("from_tracks 仅接受 Track 对象")
            track.validate()
            if track.id in seen:
                raise CoreValidationError(f"重复的轨迹 ID: {track.id}")
            seen.add(track.id)
            max_id = max(max_id, track.id)
            result._tracks[track.id] = track
            validated.append(track)
        result._build_index_bulk(validated)
        minimum_next = max_id + 1 if max_id > 0 else 1
        if next_id is not None:
            if next_id < minimum_next:
                raise CoreValidationError(f"next_id={next_id} 必须大于最大轨迹 ID {max_id}")
            result.next_id = int(next_id)
        else:
            result.next_id = minimum_next
        return result

    @classmethod
    def _from_trusted_tracks(cls, tracks: list[Track], *, next_id: int) -> TrackSet:
        """Internal fast constructor for tracks already validated by their owner."""
        result = cls()
        for track in tracks:
            result._tracks[track.id] = track
        result._build_index_bulk(tracks)
        result.next_id = int(next_id)
        return result

    def to_csr(self) -> dict[str, np.ndarray]:
        ids = self.ids()
        n_tracks = len(ids)
        offsets = np.zeros(n_tracks + 1, dtype=np.int64)
        frames_parts: list[np.ndarray] = []
        xs_parts: list[np.ndarray] = []
        ys_parts: list[np.ndarray] = []
        sources_parts: list[np.ndarray] = []
        for i, track_id in enumerate(ids):
            track = self._tracks[track_id]
            offsets[i + 1] = offsets[i] + len(track)
            frames_parts.append(track.frames)
            xs_parts.append(track.xs)
            ys_parts.append(track.ys)
            sources_parts.append(track.sources)

        def _cat(parts: list[np.ndarray], dtype) -> np.ndarray:
            if not parts:
                return np.empty(0, dtype=dtype)
            return np.concatenate(parts).astype(dtype, copy=False)

        return {
            "offsets": offsets,
            "track_ids": np.asarray(ids, dtype=np.int32),
            "frames": _cat(frames_parts, CSR_DTYPES["frames"]),
            "xs": _cat(xs_parts, CSR_DTYPES["xs"]),
            "ys": _cat(ys_parts, CSR_DTYPES["ys"]),
            "sources": _cat(sources_parts, CSR_DTYPES["sources"]),
            "next_id": np.asarray(self.next_id, dtype=np.int32),
        }

    @classmethod
    def from_csr(cls, arrays: dict[str, np.ndarray]) -> TrackSet:
        if not isinstance(arrays, dict):
            raise CoreValidationError("CSR 数据必须是数组字典")
        required = ["offsets", "track_ids", "frames", "xs", "ys", "sources"]
        for key in required:
            if key not in arrays:
                raise CoreValidationError(f"CSR 数据缺少数组: {key}")
            if not isinstance(arrays[key], np.ndarray):
                raise CoreValidationError(f"CSR 数组 {key} 必须是 numpy.ndarray")

        offsets = arrays["offsets"]
        track_ids = arrays["track_ids"]
        frames = arrays["frames"]
        xs = arrays["xs"]
        ys = arrays["ys"]
        sources = arrays["sources"]
        next_id_array = arrays.get("next_id")

        if offsets.dtype != np.int64 or offsets.ndim != 1 or len(offsets) < 1:
            raise CoreValidationError("offsets 必须是 int64 一维数组且长度 >= 1")
        if offsets[0] != 0:
            raise CoreValidationError("offsets[0] 必须为 0")
        if np.any(np.diff(offsets) < 0):
            raise CoreValidationError("offsets 必须单调不减")
        n_tracks = len(offsets) - 1
        if track_ids.dtype != np.int32 or track_ids.shape != (n_tracks,):
            raise CoreValidationError(f"track_ids 必须是长度为 {n_tracks} 的 int32 一维数组")
        if n_tracks > 0:
            if np.any(track_ids < 1):
                raise CoreValidationError("track_ids 必须 >= 1")
            if n_tracks > 1 and np.any(np.diff(track_ids.astype(np.int64)) <= 0):
                raise CoreValidationError("track_ids 必须唯一且严格递增")
        obs_count = int(offsets[-1])
        for key, expected_dtype in (
            ("frames", np.int32),
            ("xs", np.float32),
            ("ys", np.float32),
            ("sources", np.uint8),
        ):
            arr = arrays[key]
            if arr.dtype != expected_dtype or arr.ndim != 1 or len(arr) != obs_count:
                raise CoreValidationError(f"{key} 必须是长度为 {obs_count} 的 {expected_dtype.__name__} 一维数组")

        tracks: list[Track] = []
        for i in range(n_tracks):
            start, end = int(offsets[i]), int(offsets[i + 1])
            tracks.append(
                Track(
                    int(track_ids[i]),
                    frames[start:end],
                    xs[start:end],
                    ys[start:end],
                    sources[start:end],
                )
            )

        if next_id_array is not None:
            if not isinstance(next_id_array, np.ndarray):
                raise CoreValidationError("next_id 必须是 int32 标量数组")
            if next_id_array.dtype != np.int32 or np.ndim(next_id_array) != 0:
                raise CoreValidationError("next_id 必须是 int32 标量")
            next_id_value = int(next_id_array)
        else:
            next_id_value = None
        return cls.from_tracks(tracks, next_id=next_id_value)

    # ----- mutation primitives ------------------------------------------
    def add_track(self, frames, xs, ys, sources=None) -> Track:
        track_id = self.next_id
        track = Track(track_id, frames, xs, ys, sources)
        self.next_id = max(self.next_id + 1, track_id + 1)
        self._tracks[track_id] = track
        self._index_add(track)
        self.revision += 1
        return track

    def add_track_with_id(self, track: Track) -> None:
        """Insert a track with an explicit, unused ID (e.g. legacy manual add)."""
        if not isinstance(track, Track):
            raise CoreValidationError("add_track_with_id 需要 Track 对象")
        track.validate()
        if track.id in self._tracks:
            raise CoreValidationError(f"轨迹 ID 已存在: {track.id}")
        self._tracks[track.id] = track
        self._index_add(track)
        self.next_id = max(self.next_id, track.id + 1)
        self.revision += 1

    def replace_track(self, track: Track) -> None:
        if not isinstance(track, Track):
            raise CoreValidationError("replace_track 需要 Track 对象")
        track.validate()
        old = self._tracks.get(track.id)
        if old is None:
            raise CoreValidationError(f"要替换的轨迹不存在: {track.id}")
        self._index_remove(old)
        self._tracks[track.id] = track
        self._index_add(track)
        self.next_id = max(self.next_id, track.id + 1)
        self.revision += 1

    def remove_track(self, track_id: int) -> None:
        track_id = int(track_id)
        track = self._tracks.get(track_id)
        if track is None:
            raise CoreValidationError(f"要删除的轨迹不存在: {track_id}")
        self._index_remove(track)
        del self._tracks[track_id]
        self.revision += 1

    def clear(self) -> None:
        self._tracks.clear()
        self._frame_index.clear()
        self.revision += 1

    # ----- copy / subset -------------------------------------------------
    def copy(self) -> TrackSet:
        """Return an independent deep copy preserving IDs, next_id and revision."""
        cloned = TrackSet()
        cloned._tracks = {tid: track.copy() for tid, track in self._tracks.items()}
        cloned._frame_index = {frame: list(entries) for frame, entries in self._frame_index.items()}
        cloned.next_id = self.next_id
        cloned.revision = self.revision
        return cloned

    def subset(self, ids: Iterable[int]) -> TrackSet:
        """Return a new TrackSet containing only the requested existing IDs."""
        requested: list[int] = []
        seen: set[int] = set()
        for raw in ids:
            try:
                tid = int(raw)
            except (TypeError, ValueError):
                continue
            if tid in seen:
                continue
            seen.add(tid)
            if tid in self._tracks:
                requested.append(tid)
        requested.sort()
        tracks = [self._tracks[tid].copy() for tid in requested]
        result = TrackSet.from_tracks(tracks, next_id=max(self.next_id, (max(requested) + 1) if requested else 1))
        result.revision = self.revision
        return result

    def clip_frame_range(self, frame_range: FrameRange | None) -> TrackSet:
        """Return a copy containing only observations inside frame_range (IDs preserved)."""
        if frame_range is None:
            return self.copy()
        if not isinstance(frame_range, FrameRange):
            raise CoreValidationError("clip_frame_range 需要 FrameRange 或 None")
        tracks: list[Track] = []
        for track in self:
            mask = (track.frames >= frame_range.start) & (track.frames < frame_range.end)
            if not bool(np.any(mask)):
                continue
            tracks.append(
                Track(
                    track.id,
                    track.frames[mask],
                    track.xs[mask],
                    track.ys[mask],
                    track.sources[mask],
                )
            )
        result = TrackSet.from_tracks(tracks, next_id=self.next_id)
        result.revision = self.revision
        return result

    def validate(self) -> None:
        total = 0
        tracks = self._tracks
        for track_id, track in tracks.items():
            if track_id != track.id:
                raise CoreValidationError(f"轨迹键 {track_id} 与轨迹 ID {track.id} 不一致")
            track.validate()
            total += len(track)
        index_entries = 0
        if self._frame_index:
            frames_lists: dict[int, list[int]] = {tid: track.frames.tolist() for tid, track in tracks.items()}
            lengths: dict[int, int] = {tid: len(values) for tid, values in frames_lists.items()}
            for frame, entries in self._frame_index.items():
                if not entries:
                    continue
                for track_id, obs_index in entries:
                    track_frames = frames_lists.get(track_id)
                    if track_frames is None or not (0 <= obs_index < lengths[track_id]):
                        raise CoreValidationError(f"帧索引包含无效条目: frame={frame}, track={track_id}")
                    if track_frames[obs_index] != frame:
                        raise CoreValidationError(
                            f"帧索引与轨迹数据不一致: frame={frame}, track={track_id}, obs={obs_index}"
                        )
                    index_entries += 1
        if index_entries != total:
            raise CoreValidationError("帧索引条目数与观测总数不一致")
        if self.next_id < 1:
            raise CoreValidationError("TrackSet.next_id 必须 >= 1")
        if self._tracks and self.next_id <= max(self._tracks):
            raise CoreValidationError("TrackSet.next_id 必须大于所有轨迹 ID")
