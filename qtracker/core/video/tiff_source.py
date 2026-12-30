"""TIFF / single-channel OME-TIFF image stack video source."""

from __future__ import annotations

import logging
import threading
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

import numpy as np
import tifffile

from qtracker.core.errors import (
    DecodeError,
    FrameOutOfRangeError,
    OperationCancelled,
    QTrackerError,
    UnsupportedVideoError,
    VideoOpenError,
)
from qtracker.core.image_utils import normalize_to_uint8
from qtracker.core.models import VideoMeta
from qtracker.core.video.source import (
    Frame,
    ProgressCallback,
    VideoIndex,
    VideoSource,
)

logger = logging.getLogger(__name__)


def _bit_depth(dtype: np.dtype) -> int:
    dtype = np.dtype(dtype)
    if dtype == np.uint8:
        return 8
    if dtype == np.uint16:
        return 16
    if dtype == np.float32:
        return 32
    if dtype == np.float64:
        return 64
    return max(1, int(dtype.itemsize) * 8)


def _fps_from_metadata(tif: tifffile.TiffFile) -> Fraction:
    try:
        ome = tif.ome_metadata
        if ome:
            root = ET.fromstring(ome)
            for elem in root.iter():
                tag = elem.tag.split("}")[-1]
                if tag == "Pixels":
                    increment = elem.attrib.get("TimeIncrement") or elem.attrib.get("timeIncrement")
                    unit = (
                        elem.attrib.get("TimeIncrementUnit")
                        or elem.attrib.get("timeIncrementUnit")
                        or "s"
                    ).strip()
                    unit_scale = {
                        "s": 1.0,
                        "ms": 1e-3,
                        "us": 1e-6,
                        "µs": 1e-6,
                        "ns": 1e-9,
                    }.get(unit)
                    if increment and unit_scale is not None:
                        value = float(increment) * unit_scale
                        if value > 0:
                            return Fraction(1.0 / value).limit_denominator(1_000_000)
                    if increment and unit_scale is None:
                        logger.warning("未知 OME timeIncrementUnit %r，回退默认帧率", unit)
    except Exception as exc:
        logger.debug("无法解析 OME timeIncrement: %s", exc)
    try:
        metadata = tif.imagej_metadata or {}
        fps = metadata.get("fps")
        if fps is not None and float(fps) > 0:
            return Fraction(float(fps)).limit_denominator(1_000_000)
    except Exception as exc:
        logger.debug("无法解析 ImageJ fps: %s", exc)
    return Fraction(1, 1)


class TiffStackSource(VideoSource):
    """Read a TIFF / multipage TIFF / mono OME-TIFF stack as a video source."""

    def __init__(self, path: str | Path):
        super().__init__(path)
        if not self.path.exists() or not self.path.is_file():
            raise VideoOpenError(f"视频文件不存在: {self.path}")
        self._tif: tifffile.TiffFile | None = None
        self._page_count = 0
        self._single_page_stack: np.ndarray | None = None
        self._current_index = -1
        self._current_frame: Frame | None = None
        try:
            tif = tifffile.TiffFile(str(self.path))
            self._tif = tif
            if not tif.pages:
                raise UnsupportedVideoError(f"TIFF 文件不包含图像页: {self.path}")
            series = tif.series[0] if tif.series else None
            axes = str(getattr(series, "axes", "") or "")
            if series is not None:
                shape = tuple(int(v) for v in series.shape)
                if len(shape) < 2:
                    raise UnsupportedVideoError(f"不支持的 TIFF 维度: {self.path} {shape}")
                if axes and len(axes) == len(shape):
                    kept = [
                        (a, v)
                        for a, v in zip(axes, shape)
                        if not (a in "TCZIQ" and v == 1)
                    ]
                    if kept:
                        axes = "".join(a for a, _ in kept)
                        shape = tuple(v for _, v in kept)
                if axes and len(axes) == len(shape):
                    if "C" in axes and shape[axes.index("C")] > 1:
                        raise UnsupportedVideoError(
                            f"暂不支持多通道 TIFF（axes={axes!r}）: {self.path}"
                        )
                    if (
                        "S" in axes
                        and axes.index("S") != len(shape) - 1
                        and shape[axes.index("S")] > 1
                    ):
                        raise UnsupportedVideoError(
                            f"暂不支持 planar 多通道 TIFF（axes={axes!r}）: {self.path}"
                        )
                if len(shape) > 3:
                    raise UnsupportedVideoError(
                        f"仅支持单通道二维/时间序列 TIFF，当前 axes={axes!r} shape={shape}: {self.path}"
                    )
                if len(shape) == 3:
                    last_is_channel = (
                        (axes.endswith("S") and shape[-1] in (1, 3, 4))
                        or (not axes and str(series.dtype) == "uint8" and shape[-1] in (3, 4))
                    )
                    if last_is_channel:
                        if shape[-1] != 1 and str(series.dtype) != "uint8":
                            raise UnsupportedVideoError(
                                f"暂不支持多通道高位深 TIFF（dtype={series.dtype}）: {self.path}"
                            )
                        frame_count = 1
                    else:
                        frame_count = shape[0]
                else:
                    frame_count = 1
            else:
                frame_count = len(tif.pages)
            self._page_count = int(frame_count)
            if self._page_count <= 0:
                raise UnsupportedVideoError(f"TIFF 栈为空: {self.path}")
            first = self._read_array(0)
            if first.dtype not in (np.uint8, np.uint16, np.float32, np.float64):
                raise UnsupportedVideoError(
                    f"不支持的 TIFF 像素类型: {first.dtype}: {self.path}"
                )
            if first.ndim == 2:
                bit_depth = _bit_depth(first.dtype)
                pixel_format = str(first.dtype)
            elif first.ndim == 3 and first.shape[2] in (1, 3, 4):
                if first.shape[2] != 1 and first.dtype != np.uint8:
                    raise UnsupportedVideoError(
                        f"暂不支持多通道高位深 TIFF（dtype={first.dtype}）: {self.path}"
                    )
                bit_depth = _bit_depth(first.dtype)
                pixel_format = str(first.dtype)
            else:
                raise UnsupportedVideoError(f"不支持的 TIFF 帧形状: {first.shape}")
            height, width = first.shape[:2]
            fps = _fps_from_metadata(tif)
            duration = (self._page_count - 1) / float(fps) if self._page_count > 1 else 0.0
            self.meta = VideoMeta(
                width=width,
                height=height,
                fps=fps,
                frame_count=self._page_count,
                rotation=0,
                duration_s=duration,
                codec="tiff",
                pixel_format=pixel_format,
                is_vfr=False,
                bit_depth=bit_depth,
            )
        except QTrackerError:
            self.close()
            raise
        except Exception as exc:
            self.close()
            raise VideoOpenError(f"无法打开 TIFF 文件: {self.path} ({exc})", cause=exc) from exc

    def _read_array(self, index: int) -> np.ndarray:
        if self._tif is None:
            raise DecodeError("TIFF 源已关闭")
        try:
            pages = self._tif.pages
            if len(pages) == 1 and self._page_count > 1:
                if self._single_page_stack is None:
                    stack = np.asarray(pages[0].asarray())
                    if stack.ndim < 3 or stack.shape[0] != self._page_count:
                        raise DecodeError(
                            f"单页 TIFF 栈形状与帧数不匹配: shape={stack.shape}, frames={self._page_count}"
                        )
                    self._single_page_stack = stack
                arr = self._single_page_stack[int(index)]
            else:
                arr = np.asarray(pages[int(index)].asarray())
        except DecodeError:
            raise
        except Exception as exc:
            raise DecodeError(f"解码 TIFF 帧 {index} 失败: {self.path} ({exc})", cause=exc) from exc
        if arr.ndim > 3:
            arr = np.squeeze(arr)
        elif arr.ndim == 3 and arr.shape[2] == 1:
            arr = arr[:, :, 0]
        return arr

    def _make_frame(self, index: int) -> Frame:
        arr = self._read_array(index)
        if arr.ndim == 2:
            gray, raw = normalize_to_uint8(arr)
            rgb = np.repeat(gray[:, :, None], 3, axis=2)
            raw_out = raw if raw.dtype != np.uint8 else None
        elif arr.ndim == 3 and arr.shape[2] == 3:
            rgb = np.array(arr, dtype=np.uint8, copy=True, order="C")
            raw_out = None
        elif arr.ndim == 3 and arr.shape[2] == 4:
            rgb = np.array(arr[:, :, :3], dtype=np.uint8, copy=True, order="C")
            raw_out = None
        else:
            raise DecodeError(f"不支持的 TIFF 帧形状: {arr.shape}")
        if rgb.dtype != np.uint8 or not rgb.flags.c_contiguous:
            rgb = np.array(rgb, dtype=np.uint8, copy=True, order="C")
        rgb.setflags(write=False)
        if raw_out is not None:
            raw_out = np.array(raw_out, copy=True, order="C")
            raw_out.setflags(write=False)
        time_s = float(index) / float(self.meta.fps) if self.meta.fps > 0 else None
        return Frame(
            index=int(index),
            rgb=rgb,
            time_s=time_s,
            raw_gray=raw_out,
            bit_depth=self.meta.bit_depth,
        )

    def ensure_index(
        self,
        *,
        cancel: threading.Event | None = None,
        progress: ProgressCallback | None = None,
    ) -> VideoIndex:
        if cancel is not None and cancel.is_set():
            raise OperationCancelled("构建 TIFF 索引已取消")
        frame_count = int(self.meta.frame_count or self._page_count)
        index = VideoIndex(
            frame_count=frame_count,
            keyframes=np.arange(frame_count, dtype=np.int32),
            frame_times_s=None,
            time_base=None,
            is_vfr=False,
        )
        self._index = index
        if progress is not None:
            progress(frame_count, frame_count)
        return index

    def frames(
        self,
        start: int = 0,
        end: int | None = None,
        step: int = 1,
        *,
        cancel: threading.Event | None = None,
    ):
        start = int(start)
        if start < 0:
            raise ValueError(f"start 不能为负: {start}")
        if step < 1:
            raise ValueError(f"step 必须 >= 1: {step}")
        if end is not None:
            end = int(end)
            if end < 0:
                raise ValueError(f"end 不能为负: {end}")
        total = int(self.meta.frame_count or self._page_count)
        stop = total if end is None else min(end, total)

        def generator():
            for index in range(start, stop, step):
                if cancel is not None and cancel.is_set():
                    raise OperationCancelled("视频读取已取消")
                yield self._make_frame(index)

        return generator()

    def read_frame(self, index: int) -> Frame:
        if isinstance(index, bool) or not isinstance(index, (int, np.integer)):
            raise FrameOutOfRangeError(f"帧号必须为整数: {index!r}")
        index = int(index)
        if index < 0:
            raise FrameOutOfRangeError(f"帧号不能为负: {index}")
        total = int(self.meta.frame_count or self._page_count)
        if index >= total:
            raise FrameOutOfRangeError(f"帧号超出视频范围: {index} >= {total}")
        if self._current_frame is not None and self._current_index == index:
            return self._current_frame
        frame = self._make_frame(index)
        self._current_index = index
        self._current_frame = frame
        return frame

    def close(self) -> None:
        tif = self._tif
        self._tif = None
        self._single_page_stack = None
        self._current_frame = None
        self._current_index = -1
        if tif is not None:
            try:
                tif.close()
            except Exception:
                pass
