"""Video access abstractions."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from threading import Event

import numpy as np

from qtracker.core.errors import UnsupportedVideoError
from qtracker.core.models import VideoMeta


@dataclass(frozen=True)
class Frame:
    """Decoded frame in display orientation (RGB uint8, read-only convention)."""

    index: int
    rgb: np.ndarray
    time_s: float | None = None
    raw_gray: np.ndarray | None = None
    bit_depth: int | None = None
    normalized_gray: np.ndarray | None = None

    def analysis_image(self) -> np.ndarray:
        """Return the image used for detection/autotune (raw grayscale when present)."""
        return self.raw_gray if self.raw_gray is not None else self.rgb


@dataclass(frozen=True)
class VideoIndex:
    """Frame index built by demuxing packet timestamps."""

    frame_count: int
    keyframes: np.ndarray  # int32[k] sorted frame indices
    frame_times_s: np.ndarray | None  # float64[n] for VFR, else None
    time_base: Fraction | None
    is_vfr: bool


ProgressCallback = Callable[[int, int], None]


class VideoSource(ABC):
    """Abstract video source; one instance per consumer thread."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.meta: VideoMeta
        self._index: VideoIndex | None = None

    @property
    def index(self) -> VideoIndex | None:
        return self._index

    @abstractmethod
    def ensure_index(
        self,
        *,
        cancel: Event | None = None,
        progress: ProgressCallback | None = None,
    ) -> VideoIndex:
        raise NotImplementedError

    @abstractmethod
    def frames(
        self,
        start: int = 0,
        end: int | None = None,
        step: int = 1,
        *,
        cancel: Event | None = None,
    ) -> Iterator[Frame]:
        raise NotImplementedError

    @abstractmethod
    def read_frame(self, index: int) -> Frame:
        raise NotImplementedError

    @abstractmethod
    def close(self) -> None:
        raise NotImplementedError

    def __enter__(self) -> VideoSource:
        return self

    def __exit__(self, exc_type, exc_value, exc_tb) -> None:
        self.close()


def create_source(path: str | Path, *, backend: str = "auto") -> VideoSource:
    """Create a VideoSource with auto dispatch for PyAV video and TIFF stacks."""
    suffix = Path(path).suffix.lower()
    if backend == "auto":
        backend = "tiff" if suffix in (".tif", ".tiff") else "pyav"
    if backend == "tiff":
        from qtracker.core.video.tiff_source import TiffStackSource

        return TiffStackSource(path)
    if backend == "pyav":
        from qtracker.core.video.pyav_source import PyAVSource

        return PyAVSource(path)
    if backend == "opencv":
        raise UnsupportedVideoError("OpenCV 视频源后端尚未实现（计划在 v3.2 视需要补充）")
    raise UnsupportedVideoError(f"不支持的视频源后端: {backend}")
