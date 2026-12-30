"""PyAV-backed video source with metadata, indexing, seeking and rotation."""

from __future__ import annotations

import logging
import math
import re
import threading
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from typing import Any, Iterator

import av
import numpy as np

from qtracker.core.errors import (
    DecodeError,
    FrameOutOfRangeError,
    OperationCancelled,
    QTrackerError,
    UnsupportedVideoError,
    VideoOpenError,
)
from qtracker.core.models import VideoMeta
from qtracker.core.video.source import (
    Frame,
    ProgressCallback,
    VideoIndex,
    VideoSource,
)

logger = logging.getLogger(__name__)


def normalize_rotation(value: Any) -> int:
    """Normalize a rotation value to one of 0/90/180/270 degrees."""
    if value is None:
        return 0
    if isinstance(value, bytes):
        try:
            value = value.decode("ascii", errors="ignore")
        except Exception:
            return 0
    try:
        degrees = float(value)
    except (TypeError, ValueError):
        return 0
    if not math.isfinite(degrees):
        return 0
    degrees = degrees % 360.0
    # Nearest multiple of 90 (handles -90 -> 270, 360 -> 0, etc.)
    snapped = int(round(degrees / 90.0) * 90) % 360
    return snapped


def _rotation_from_value(value: Any) -> int | None:
    if value is None:
        return None
    if hasattr(value, "rotation"):
        rotation = getattr(value, "rotation")
        if rotation is not None:
            return normalize_rotation(rotation)
    if isinstance(value, dict):
        for key in ("rotation", "angle", "value"):
            if key in value:
                return normalize_rotation(value[key])
        return None
    if isinstance(value, (int, float, str, bytes)):
        if isinstance(value, bytes):
            try:
                value = value.decode("ascii", errors="ignore")
            except Exception:
                return None
        try:
            float(value)
            return normalize_rotation(value)
        except (TypeError, ValueError):
            return None
    return None


def detect_rotation(metadata: Any = None, side_data: Any = None) -> int:
    """Best-effort rotation extraction from stream metadata / side data."""
    if metadata is not None:
        try:
            for key in ("rotate", "rotation"):
                if key in metadata:
                    rotation = _rotation_from_value(metadata[key])
                    if rotation is not None:
                        return rotation
            for key, value in metadata.items():
                if str(key).lower() in ("rotate", "rotation"):
                    rotation = _rotation_from_value(value)
                    if rotation is not None:
                        return rotation
        except Exception:
            pass
    if side_data is not None:
        try:
            items = side_data.items() if hasattr(side_data, "items") else []
            for key, value in items:
                key_text = str(key).lower()
                if "displaymatrix" in key_text or "rotation" in key_text:
                    rotation = _rotation_from_value(value)
                    if rotation is not None:
                        return rotation
        except Exception:
            pass
    return 0


def apply_rotation(rgb: np.ndarray, rotation: int) -> np.ndarray:
    """Rotate an RGB frame clockwise according to display rotation metadata."""
    rotation = rotation % 360
    if rotation == 0:
        return np.ascontiguousarray(rgb)
    if rotation == 90:
        result = np.rot90(rgb, k=-1)  # clockwise
    elif rotation == 180:
        result = np.rot90(rgb, k=2)
    elif rotation == 270:
        result = np.rot90(rgb, k=1)  # counter-clockwise 90
    else:
        result = rgb
    return np.ascontiguousarray(result)


def _bit_depth_from_pix_fmt(pix_fmt: str | None) -> int | None:
    if not pix_fmt:
        return None
    text = str(pix_fmt).lower()
    match = re.search(r"(?:p|gray)0?(9|10|12|14|16)(?:le|be)?$", text)
    if match:
        return int(match.group(1))
    if re.search(r"(?:rgb|bgr|gbr|rgba|bgra|argb|abgr)(?:48|64)(?:le|be)?$", text):
        return 16
    return 8


class PyAVSource(VideoSource):
    """Video source implemented with PyAV/FFmpeg."""

    def __init__(self, path: str | Path):
        super().__init__(path)
        if not self.path.exists() or not self.path.is_file():
            raise VideoOpenError(f"视频文件不存在: {self.path}")
        self._container = None
        self._stream = None
        self._decode_iter = None
        self._decoder_index = 0
        self._current_index = -1
        self._current_frame: Frame | None = None
        self._frame_pts: np.ndarray | None = None
        self._pts_to_index: dict[int, int] | None = None
        self._index = None

        try:
            container = av.open(str(self.path))
        except Exception as exc:
            raise VideoOpenError(f"无法打开视频文件: {self.path} ({exc})", cause=exc) from exc

        try:
            streams = list(container.streams.video)
            if not streams:
                raise UnsupportedVideoError(f"文件不包含视频流: {self.path}")
            stream = streams[0]
            self.meta = self._build_meta(container, stream)
            self._container = container
            self._stream = stream
        except Exception as exc:
            container.close()
            if isinstance(exc, QTrackerError):
                raise
            raise DecodeError(f"无法读取视频信息: {self.path} ({exc})", cause=exc) from exc

        if self.meta.bit_depth is not None and self.meta.bit_depth > 8:
            logger.warning(
                "视频像素格式 %s 位深为 %s，解码输出将转换为 8-bit RGB",
                self.meta.pixel_format,
                self.meta.bit_depth,
            )

    # ----- metadata ------------------------------------------------------
    def _build_meta(self, container, stream) -> VideoMeta:
        codec_context = stream.codec_context
        raw_width = int(stream.width or codec_context.width or 0)
        raw_height = int(stream.height or codec_context.height or 0)
        if raw_width <= 0 or raw_height <= 0:
            raise UnsupportedVideoError(f"无法读取视频尺寸: {self.path}")

        rotation = detect_rotation(
            getattr(stream, "metadata", None), getattr(stream, "side_data", None)
        )
        if rotation in (90, 270):
            width, height = raw_height, raw_width
        else:
            width, height = raw_width, raw_height

        try:
            stream_frames = int(stream.frames)
        except Exception:
            stream_frames = 0
        frame_count = stream_frames if stream_frames > 0 else None

        duration_s = self._get_duration(container, stream)

        rate = stream.average_rate or stream.guessed_rate or stream.base_rate
        fps: Fraction
        if rate is not None and float(rate) > 0:
            fps = Fraction(rate)
        elif frame_count and duration_s and duration_s > 0:
            fps = Fraction(frame_count, 1) / Fraction(str(duration_s)).limit_denominator(1_000_000)
        else:
            raise UnsupportedVideoError(f"无法确定视频帧率: {self.path}")

        pixel_format = codec_context.pix_fmt
        if pixel_format is not None:
            pixel_format = str(pixel_format)
        codec_name = codec_context.name or None
        bit_depth = _bit_depth_from_pix_fmt(pixel_format)

        return VideoMeta(
            width=width,
            height=height,
            fps=fps,
            frame_count=frame_count,
            rotation=rotation,
            duration_s=duration_s,
            codec=str(codec_name) if codec_name is not None else None,
            pixel_format=pixel_format,
            is_vfr=False,
            bit_depth=bit_depth,
        )

    @staticmethod
    def _get_duration(container, stream) -> float | None:
        try:
            if stream.duration is not None and stream.time_base is not None:
                return float(stream.duration * stream.time_base)
        except Exception:
            pass
        try:
            if container.duration is not None:
                return float(container.duration) / 1_000_000.0
        except Exception:
            pass
        return None

    @property
    def frame_pts(self) -> np.ndarray | None:
        return self._frame_pts

    def set_precomputed_index(
        self, index: VideoIndex, frame_pts: np.ndarray | None = None
    ) -> None:
        """Install an already-built index (and optional packet PTS map).

        Lets workers seek into their chunk without re-demuxing the whole file.
        ``frame_pts`` must be the sorted per-frame PTS array matching
        ``index.frame_count``; when omitted, seeking stays conservative and
        decodes from the start while still sharing frame metadata.
        """
        if not isinstance(index, VideoIndex):
            raise ValueError("set_precomputed_index 需要 VideoIndex")
        pts_arr = None
        if frame_pts is not None:
            candidate = np.asarray(frame_pts, dtype=np.int64)
            if candidate.ndim == 1 and candidate.size == int(index.frame_count):
                pts_arr = candidate
        self._close_decoder()
        self._index = index
        self._frame_pts = pts_arr
        self._pts_to_index = None
        self.meta = replace(
            self.meta,
            frame_count=index.frame_count,
            is_vfr=index.is_vfr,
        )
        self._current_frame = None
        self._current_index = -1

    def _frame_index_from_pts(self, pts: int | None) -> int | None:
        if pts is None:
            return None
        value = int(pts)
        if self._pts_to_index is not None:
            return self._pts_to_index.get(value)
        if self._frame_pts is not None and self._frame_pts.size:
            pos = int(np.searchsorted(self._frame_pts, value))
            if pos < self._frame_pts.size and int(self._frame_pts[pos]) == value:
                return pos
        return None

    # ----- indexing ------------------------------------------------------
    def ensure_index(
        self,
        *,
        cancel: threading.Event | None = None,
        progress: ProgressCallback | None = None,
    ) -> VideoIndex:
        if self._index is not None:
            return self._index
        if cancel is not None and cancel.is_set():
            raise OperationCancelled("视频索引已取消")
        index, frame_pts, pts_to_index = self._build_index(cancel, progress)
        self._index = index
        self._frame_pts = frame_pts
        self._pts_to_index = pts_to_index
        self.meta = replace(
            self.meta,
            frame_count=index.frame_count,
            is_vfr=index.is_vfr,
        )
        return index

    def _build_index(
        self,
        cancel: threading.Event | None,
        progress: ProgressCallback | None,
    ) -> tuple[VideoIndex, np.ndarray | None, dict[int, int] | None]:
        container = None
        try:
            container = av.open(str(self.path))
            streams = list(container.streams.video)
            if not streams:
                raise UnsupportedVideoError(f"文件不包含视频流: {self.path}")
            stream = streams[0]
            try:
                time_base = Fraction(stream.time_base) if stream.time_base else None
            except Exception:
                time_base = None
            try:
                expected_total = int(stream.frames or 0)
            except Exception:
                expected_total = 0

            packets: list[tuple[int, bool]] = []
            for packet in container.demux(stream):
                if cancel is not None and cancel.is_set():
                    raise OperationCancelled("视频索引已取消")
                if getattr(packet, "size", 0) == 0 and packet.pts is None and packet.dts is None:
                    continue
                pts = packet.pts if packet.pts is not None else packet.dts
                if pts is None:
                    continue
                packets.append((int(pts), bool(packet.is_keyframe)))
                if progress is not None and (len(packets) == 1 or len(packets) % 64 == 0):
                    progress(len(packets), max(expected_total, len(packets)))

            if cancel is not None and cancel.is_set():
                raise OperationCancelled("视频索引已取消")

            if not packets:
                # Fallback: containers without packet timestamps; decode to count frames.
                container.close()
                container = av.open(str(self.path))
                streams = list(container.streams.video)
                if not streams:
                    raise UnsupportedVideoError(f"文件不包含视频流: {self.path}")
                stream = streams[0]
                count = 0
                for _ in container.decode(stream):
                    if cancel is not None and cancel.is_set():
                        raise OperationCancelled("视频索引已取消")
                    count += 1
                if progress is not None:
                    progress(count, count)
                keyframes = np.asarray([0], dtype=np.int32) if count > 0 else np.empty(0, dtype=np.int32)
                return VideoIndex(count, keyframes, None, time_base, False), None, None

            merged: dict[int, bool] = {}
            for pts, is_key in packets:
                merged[pts] = merged.get(pts, False) or is_key
            packets = sorted(merged.items(), key=lambda item: item[0])
            pts_array = np.asarray([pts for pts, _ in packets], dtype=np.int64)
            keyframes = [
                index
                for index, (_, is_key) in enumerate(packets)
                if is_key
            ]
            keyframes = sorted(set(keyframes) | {0}) if len(pts_array) > 0 else []
            keyframes_array = np.asarray(keyframes, dtype=np.int32)

            frame_times_s = None
            is_vfr = False
            if time_base is not None and len(pts_array) > 0:
                times = (pts_array - pts_array[0]).astype(np.float64) * float(time_base)
                if len(times) > 1:
                    diffs = np.diff(times)
                    median = float(np.median(diffs))
                    if median > 0:
                        tolerance = max(1e-3, abs(median) * 0.01)
                        is_vfr = bool(np.any(np.abs(diffs - median) > tolerance))
                if is_vfr:
                    frame_times_s = times

            frame_count = int(len(pts_array))
            if progress is not None:
                progress(frame_count, max(expected_total, frame_count))
            pts_to_index = {int(pts): index for index, pts in enumerate(pts_array)}
            index = VideoIndex(
                frame_count=frame_count,
                keyframes=keyframes_array,
                frame_times_s=frame_times_s,
                time_base=time_base,
                is_vfr=is_vfr,
            )
            return index, pts_array, pts_to_index
        except OperationCancelled:
            raise
        except (UnsupportedVideoError, DecodeError):
            raise
        except Exception as exc:
            raise DecodeError(f"构建视频索引失败: {self.path} ({exc})", cause=exc) from exc
        finally:
            if container is not None:
                try:
                    container.close()
                except Exception:
                    pass

    # ----- frame decoding ------------------------------------------------
    def _convert_frame(self, raw_frame, frame_index: int) -> Frame:
        time_s = None
        if (
            self._index is not None
            and self._index.frame_times_s is not None
            and 0 <= frame_index < len(self._index.frame_times_s)
        ):
            time_s = float(self._index.frame_times_s[frame_index])
        bit_depth = self.meta.bit_depth
        pixel_format = (self.meta.pixel_format or "").lower()
        if bit_depth is not None and bit_depth > 8 and pixel_format.startswith("gray"):
            raw = raw_frame.to_ndarray(format="gray16le")
            raw = apply_rotation(raw, self.meta.rotation)
            raw = np.ascontiguousarray(raw, dtype=np.uint16)
            raw.setflags(write=False)
            from qtracker.core.image_utils import normalize_to_uint8

            gray, _ = normalize_to_uint8(raw)
            rgb = np.repeat(gray[:, :, None], 3, axis=2)
            rgb = np.ascontiguousarray(rgb, dtype=np.uint8)
            rgb.setflags(write=False)
            return Frame(
                index=frame_index,
                rgb=rgb,
                time_s=time_s,
                raw_gray=raw,
                bit_depth=bit_depth,
            )
        array = raw_frame.to_ndarray(format="rgb24")
        array = apply_rotation(array, self.meta.rotation)
        array = np.ascontiguousarray(array, dtype=np.uint8)
        array.setflags(write=False)
        return Frame(index=frame_index, rgb=array, time_s=time_s, bit_depth=bit_depth)

    def frames(
        self,
        start: int = 0,
        end: int | None = None,
        step: int = 1,
        *,
        cancel: threading.Event | None = None,
    ) -> Iterator[Frame]:
        start = int(start)
        if start < 0:
            raise ValueError(f"start 不能为负: {start}")
        if step < 1:
            raise ValueError(f"step 必须 >= 1: {step}")
        if end is not None:
            end = int(end)
            if end < 0:
                raise ValueError(f"end 不能为负: {end}")

        def generator() -> Iterator[Frame]:
            if cancel is not None and cancel.is_set():
                raise OperationCancelled("视频读取已取消")
            if end is not None and end <= start:
                return
            local_container = None
            try:
                if start > 0 and self._index is None:
                    self.ensure_index(cancel=cancel)
                try:
                    local_container = av.open(str(self.path))
                    streams = list(local_container.streams.video)
                    if not streams:
                        raise UnsupportedVideoError(f"文件不包含视频流: {self.path}")
                    stream = streams[0]
                    local_index = 0
                    if start > 0 and self._index is not None and self._frame_pts is not None and self._index.time_base is not None:
                        keyframes = self._index.keyframes
                        position = int(np.searchsorted(keyframes, start, side="right")) - 1
                        position = max(0, position)
                        kf_frame = int(keyframes[position])
                        target_pts = int(self._frame_pts[kf_frame])
                        local_container.seek(target_pts, stream=stream, backward=True)
                        local_index = kf_frame
                except (OperationCancelled, QTrackerError):
                    raise
                except Exception as exc:
                    raise DecodeError(f"无法打开或定位视频: {self.path} ({exc})", cause=exc) from exc
                use_pts_map = self._pts_to_index is not None or self._frame_pts is not None

                try:
                    for raw_frame in local_container.decode(stream):
                        if cancel is not None and cancel.is_set():
                            raise OperationCancelled("视频读取已取消")
                        frame_index = None
                        if use_pts_map and raw_frame.pts is not None:
                            frame_index = self._frame_index_from_pts(int(raw_frame.pts))
                        if frame_index is None:
                            frame_index = local_index
                        local_index = frame_index + 1
                        if frame_index < start:
                            continue
                        if end is not None and frame_index >= end:
                            break
                        if (frame_index - start) % step != 0:
                            continue
                        if cancel is not None and cancel.is_set():
                            raise OperationCancelled("视频读取已取消")
                        yield self._convert_frame(raw_frame, frame_index)
                except (OperationCancelled, QTrackerError):
                    raise
                except Exception as exc:
                    raise DecodeError(
                        f"解码视频帧失败: {self.path} ({exc})", cause=exc
                    ) from exc
            finally:
                if local_container is not None:
                    try:
                        local_container.close()
                    except Exception:
                        pass

        return generator()

    def _close_decoder(self) -> None:
        if self._decode_iter is not None:
            close = getattr(self._decode_iter, "close", None)
            if close is not None:
                try:
                    close()
                except Exception:
                    pass
            self._decode_iter = None
        if self._container is not None:
            try:
                self._container.close()
            except Exception:
                pass
        self._container = None
        self._stream = None

    def _restart(self, index: int) -> None:
        self._close_decoder()
        container = None
        try:
            container = av.open(str(self.path))
            streams = list(container.streams.video)
            if not streams:
                raise UnsupportedVideoError(f"文件不包含视频流: {self.path}")
            stream = streams[0]
            start_index = 0
            if (
                index > 0
                and self._index is not None
                and self._frame_pts is not None
                and self._index.time_base is not None
            ):
                keyframes = self._index.keyframes
                position = int(np.searchsorted(keyframes, index, side="right")) - 1
                position = max(0, position)
                kf_frame = int(keyframes[position])
                target_pts = int(self._frame_pts[kf_frame])
                container.seek(target_pts, stream=stream, backward=True)
                start_index = kf_frame
            self._container = container
            self._stream = stream
            self._decode_iter = container.decode(stream)
            self._decoder_index = start_index
        except Exception as exc:
            if container is not None:
                try:
                    container.close()
                except Exception:
                    pass
            self._container = None
            self._stream = None
            if isinstance(exc, QTrackerError):
                raise
            raise DecodeError(f"定位视频帧失败: {self.path} ({exc})", cause=exc) from exc

    def _advance_to(self, index: int) -> Frame:
        while True:
            try:
                raw_frame = next(self._decode_iter)
            except StopIteration as exc:
                self._current_frame = None
                self._current_index = -1
                raise FrameOutOfRangeError(f"帧号超出视频范围: {index}") from exc
            except Exception as exc:
                self._current_frame = None
                self._current_index = -1
                raise DecodeError(
                    f"解码视频帧 {index} 失败: {self.path} ({exc})", cause=exc
                ) from exc
            frame_index = None
            if (self._pts_to_index is not None or self._frame_pts is not None) and raw_frame.pts is not None:
                frame_index = self._frame_index_from_pts(int(raw_frame.pts))
            if frame_index is None:
                frame_index = self._decoder_index
            self._decoder_index = frame_index + 1
            if frame_index < index:
                continue
            if frame_index > index:
                raise DecodeError(f"定位帧 {index} 失败（解码得到帧 {frame_index}）")
            frame = self._convert_frame(raw_frame, frame_index)
            self._current_index = frame_index
            self._current_frame = frame
            return frame

    def read_frame(self, index: int) -> Frame:
        if isinstance(index, bool) or not isinstance(index, (int, np.integer)):
            raise FrameOutOfRangeError(f"帧号必须为整数: {index!r}")
        index = int(index)
        if index < 0:
            raise FrameOutOfRangeError(f"帧号不能为负: {index}")
        if self._current_frame is not None and self._current_index == index:
            return self._current_frame

        if self._index is None and (index > 0 or self.meta.frame_count is None):
            self.ensure_index()
        if self.meta.frame_count is not None and index >= self.meta.frame_count:
            raise FrameOutOfRangeError(
                f"帧号超出视频范围: {index} >= {self.meta.frame_count}"
            )

        if (
            self._current_frame is not None
            and self._decode_iter is not None
            and 0 < index - self._current_index <= 32
        ):
            return self._advance_to(index)

        self._restart(index)
        return self._advance_to(index)

    def close(self) -> None:
        self._close_decoder()
        self._current_frame = None
        self._current_index = -1

    def __del__(self):  # pragma: no cover - best effort cleanup
        try:
            self.close()
        except Exception:
            pass
