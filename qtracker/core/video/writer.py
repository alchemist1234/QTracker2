"""PyAV video writer and export option helpers (Qt-free)."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Literal

import av
import numpy as np

from qtracker.core.errors import ExportError
from qtracker.core.models import Calibration, FrameRange, ROI, TrackSet
from qtracker.core.params import DisplaySettings
from qtracker.core.timebase import TimeBase

logger = logging.getLogger(__name__)

Quality = Literal["high", "medium", "low"] | int

CONTAINER_CONFIG = {
    ".mp4": {
        "format": "mp4",
        "fallbacks": ["libx264", "h264"],
        "pix_fmt": "yuv420p",
    },
    ".mov": {
        "format": "mov",
        "fallbacks": ["libx264", "h264", "prores_ks"],
        "pix_fmt": "yuv420p",
    },
    ".avi": {
        "format": "avi",
        "fallbacks": ["mpeg4", "mjpeg"],
        "pix_fmt": "yuv420p",
    },
    ".webm": {
        "format": "webm",
        "fallbacks": ["libvpx-vp9", "libvpx"],
        "pix_fmt": "yuv420p",
    },
}


def pixel_format_for_codec(codec: str, default: str = "yuv420p") -> str:
    if codec == "prores_ks":
        return "yuv422p10le"
    if codec == "mjpeg":
        return "yuvj420p"
    return default


def encoder_available(codec: str) -> bool:
    try:
        av.codec.Codec(codec, "w")
        return True
    except Exception:
        return False


def resolve_video_codec(
    output_path: str | Path, requested_codec: str = "auto"
) -> tuple[str, str, str, str]:
    """Return ``(extension, codec_name, container_format, pix_fmt)``."""
    output_path = Path(output_path)
    ext = output_path.suffix.lower()
    config = CONTAINER_CONFIG.get(ext)
    if config is None:
        supported = "、".join(sorted(CONTAINER_CONFIG))
        raise ExportError(f"不支持的导出格式：{ext or '(无扩展名)'}，支持 {supported}")
    container_format = config["format"]
    if requested_codec and requested_codec != "auto":
        if not encoder_available(requested_codec):
            raise ExportError(
                f"缺少可用编码器: {requested_codec}",
                code="export_encoder_missing",
                context={"codec": requested_codec},
            )
        return ext, requested_codec, container_format, pixel_format_for_codec(requested_codec, config["pix_fmt"])
    for candidate in config["fallbacks"]:
        if encoder_available(candidate):
            return ext, candidate, container_format, pixel_format_for_codec(candidate, config["pix_fmt"])
    raise ExportError(
        f"缺少可用编码器（{ext}），已尝试: {', '.join(config['fallbacks'])}",
        code="export_encoder_missing",
        context={"extension": ext, "candidates": list(config["fallbacks"])},
    )


def quality_options(codec: str, quality: Quality) -> dict[str, str]:
    """Map quality presets to FFmpeg/PyAV encoder options."""
    if isinstance(quality, int) and not isinstance(quality, bool):
        if quality < 0 or quality > 63:
            raise ExportError(f"无效的质量数值: {quality}")
        if codec in ("libx264", "h264"):
            return {"preset": "medium", "crf": str(quality)}
        if codec in ("libvpx-vp9", "libvpx"):
            return {"crf": str(quality), "cpu-used": "2"}
        return {}
    if quality not in ("high", "medium", "low"):
        raise ExportError(f"无效的质量档位: {quality!r}")
    if codec in ("libx264", "h264"):
        crf = {"high": "18", "medium": "23", "low": "28"}[quality]
        return {"preset": "medium", "crf": crf}
    if codec in ("libvpx-vp9", "libvpx"):
        crf = {"high": "22", "medium": "28", "low": "34"}[quality]
        return {"crf": crf, "cpu-used": "2"}
    if codec == "prores_ks":
        qscale = {"high": "2", "medium": "4", "low": "6"}[quality]
        return {"profile": "3", "vendor": "apl0", "qscale": qscale}
    if codec == "mjpeg":
        qscale = {"high": "2", "medium": "4", "low": "6"}[quality]
        return {"qscale": qscale}
    if codec == "mpeg4":
        bitrate = {"high": "8000k", "medium": "4000k", "low": "2000k"}[quality]
        return {"b": bitrate}
    return {}


def compute_output_size(
    frame_width: int,
    frame_height: int,
    crop: ROI | None,
    scale: float,
    pix_fmt: str = "yuv420p",
) -> tuple[int, int]:
    if frame_width <= 0 or frame_height <= 0:
        raise ExportError(f"无效的源尺寸: {frame_width}x{frame_height}")
    if not (0.05 <= float(scale) <= 4.0):
        raise ExportError(f"导出缩放系数超出范围 0.05..4.0: {scale}")
    if crop is not None:
        if not isinstance(crop, ROI):
            raise ExportError("crop 必须是 ROI 实例")
        if crop.x < 0 or crop.y < 0 or crop.x1 > frame_width or crop.y1 > frame_height:
            raise ExportError(f"裁切区域 {crop.to_list()} 超出视频画面 {frame_width}x{frame_height}")
        crop_w, crop_h = crop.w, crop.h
    else:
        crop_w, crop_h = frame_width, frame_height
    out_w = max(1, int(math.floor(crop_w * float(scale))))
    out_h = max(1, int(math.floor(crop_h * float(scale))))
    if pix_fmt in ("yuv420p", "yuvj420p"):
        out_w = max(2, out_w - (out_w % 2))
        out_h = max(2, out_h - (out_h % 2))
    elif pix_fmt.startswith("yuv422"):
        out_w = max(2, out_w - (out_w % 2))
    return out_w, out_h


@dataclass(frozen=True)
class VideoExportOptions:
    source_path: Path
    output_path: Path
    frame_range: FrameRange
    fps: Fraction
    crop: ROI | None = None
    scale: float = 1.0
    render_overlay: bool = True
    display: DisplaySettings | None = None
    tracks: TrackSet | None = None
    calibration: Calibration | None = None
    timebase: TimeBase | None = None
    video_codec: str = "auto"
    quality: Quality = "high"
    resolved_fonts: object | None = None
    filter_ids: frozenset[int] | None = None


@dataclass(frozen=True)
class ExportResult:
    output_path: Path
    frames_written: int
    elapsed_s: float
    file_size_bytes: int


class PyAVVideoWriter:
    """Small synchronous PyAV encoder wrapper writing frames sequentially."""

    def __init__(
        self,
        path: str | Path,
        *,
        width: int,
        height: int,
        fps: Fraction,
        codec: str,
        container_format: str,
        pix_fmt: str,
        quality: Quality = "high",
    ):
        if width < 2 or height < 2:
            raise ExportError(f"输出尺寸过小: {width}x{height}")
        if fps is None or fps <= 0:
            raise ExportError(f"输出帧率必须大于 0: {fps}")
        self.path = Path(path)
        self.width = int(width)
        self.height = int(height)
        self.codec = codec
        self.pix_fmt = pix_fmt
        self.frames_written = 0
        self.closed = False
        try:
            self._container = av.open(str(self.path), "w", format=container_format)
        except Exception as exc:
            raise ExportError(f"无法创建输出视频文件: {self.path} ({exc})", cause=exc) from exc
        try:
            self._stream = self._container.add_stream(codec, rate=fps)
            self._stream.width = self.width
            self._stream.height = self.height
            self._stream.pix_fmt = pix_fmt
            options = quality_options(codec, quality)
            if options:
                try:
                    self._stream.options.update({str(k): str(v) for k, v in options.items()})
                except Exception:
                    logger.debug("部分编码选项无法设置: %s", options)
        except Exception as exc:
            try:
                self._container.close()
            finally:
                self._container = None
            raise ExportError(f"无法初始化视频编码器 {codec}: {exc}", cause=exc) from exc

    def write(self, rgb: np.ndarray) -> None:
        if self.closed:
            raise ExportError("视频写入器已关闭")
        if not isinstance(rgb, np.ndarray):
            raise ExportError("待编码帧必须是 numpy 数组")
        if rgb.dtype != np.uint8 or rgb.ndim != 3 or rgb.shape[2] != 3:
            raise ExportError("待编码帧必须为 H×W×3 uint8 RGB")
        if rgb.shape[0] != self.height or rgb.shape[1] != self.width:
            raise ExportError(
                f"帧尺寸不匹配: 需要 {self.width}x{self.height}，实际 {rgb.shape[1]}x{rgb.shape[0]}"
            )
        try:
            frame = av.VideoFrame.from_ndarray(np.ascontiguousarray(rgb), format="rgb24")
            if self.pix_fmt != "rgb24":
                frame = frame.reformat(format=self.pix_fmt)
            for packet in self._stream.encode(frame):
                self._container.mux(packet)
            self.frames_written += 1
        except ExportError:
            raise
        except Exception as exc:
            raise ExportError(f"视频编码失败: {exc}", cause=exc) from exc

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            if self._container is not None:
                try:
                    for packet in self._stream.encode():
                        self._container.mux(packet)
                finally:
                    self._container.close()
        except Exception as exc:
            raise ExportError(f"结束视频编码失败: {exc}", cause=exc) from exc
        finally:
            self._container = None

    def abort(self) -> None:
        """Close without flushing (file will be deleted by caller)."""
        if self.closed:
            return
        self.closed = True
        if self._container is not None:
            try:
                self._container.close()
            except Exception:
                pass
            self._container = None


VideoWriter = PyAVVideoWriter
ExportOptions = VideoExportOptions
