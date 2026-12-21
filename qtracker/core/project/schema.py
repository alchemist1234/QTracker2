"""Pydantic manifest schema for .qtrk project files (schema version 1)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from qtracker.core.models import Calibration, VideoMeta
from qtracker.core.params import AnalysisParams, DisplaySettings

CURRENT_PROJECT_SCHEMA_VERSION = 1
CURRENT_TRACKS_ENCODING = "csr-v1"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VideoMetaSchema(_Strict):
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    fps_num: int = Field(gt=0)
    fps_den: int = Field(gt=0)
    frame_count: int | None = Field(default=None, ge=0)
    rotation: int = 0
    duration_s: float | None = Field(default=None, ge=0)
    codec: str | None = None
    pixel_format: str | None = None
    is_vfr: bool = False
    bit_depth: int | None = Field(default=None, ge=1)

    @field_validator("rotation")
    @classmethod
    def _check_rotation(cls, value: int) -> int:
        if value not in (0, 90, 180, 270):
            raise ValueError("rotation 必须为 0/90/180/270")
        return value

    @classmethod
    def from_meta(cls, meta: VideoMeta) -> "VideoMetaSchema":
        return cls(
            width=meta.width,
            height=meta.height,
            fps_num=meta.fps.numerator,
            fps_den=meta.fps.denominator,
            frame_count=meta.frame_count,
            rotation=meta.rotation,
            duration_s=meta.duration_s,
            codec=meta.codec,
            pixel_format=meta.pixel_format,
            is_vfr=meta.is_vfr,
            bit_depth=meta.bit_depth,
        )

    def to_meta(self) -> VideoMeta:
        from fractions import Fraction

        return VideoMeta(
            width=self.width,
            height=self.height,
            fps=Fraction(self.fps_num, self.fps_den),
            frame_count=self.frame_count,
            rotation=self.rotation,
            duration_s=self.duration_s,
            codec=self.codec,
            pixel_format=self.pixel_format,
            is_vfr=self.is_vfr,
            bit_depth=self.bit_depth,
        )


class SourceSchema(_Strict):
    filename: str = ""
    relative_path: str | None = None
    absolute_path: str | None = None
    size_bytes: int = Field(default=0, ge=0)
    fingerprint: str
    meta: VideoMetaSchema
    frame_count_exact: bool = True
    frame_times_s: list[float] | None = None

    @field_validator("fingerprint")
    @classmethod
    def _check_fingerprint(cls, value: str) -> str:
        import re

        if not re.match(r"^sha256:[0-9a-f]{64}$", value):
            raise ValueError("fingerprint 必须为 sha256:<64位十六进制>")
        return value


class TracksManifest(_Strict):
    track_count: int = Field(default=0, ge=0)
    observation_count: int = Field(default=0, ge=0)
    next_id: int = Field(default=1, ge=1)
    arrays: list[str] = Field(
        default_factory=lambda: [
            "offsets",
            "track_ids",
            "frames",
            "xs",
            "ys",
            "sources",
            "next_id",
        ]
    )
    encoding: Literal["csr-v1"] = CURRENT_TRACKS_ENCODING


class ProjectManifest(_Strict):
    schema_version: int = Field(default=CURRENT_PROJECT_SCHEMA_VERSION, ge=1)
    app_version: str
    created_at: str
    updated_at: str
    source: SourceSchema
    frame_range: tuple[int, int] | None = None
    analysis_roi: tuple[int, int, int, int] | None = None
    export_roi: tuple[int, int, int, int] | None = None
    analysis: AnalysisParams
    calibration: Calibration
    display: DisplaySettings
    tracks: TracksManifest
    ui: Any | None = None

    @field_validator("frame_range")
    @classmethod
    def _check_frame_range(cls, value):
        if value is None:
            return value
        if len(value) != 2:
            raise ValueError("frame_range 必须为 [start, end]")
        start, end = value
        if start < 0 or end <= start:
            raise ValueError("frame_range 必须满足 0 <= start < end")
        return (int(start), int(end))

    @field_validator("analysis_roi", "export_roi")
    @classmethod
    def _check_roi_tuple(cls, value):
        if value is None:
            return value
        if len(value) != 4:
            raise ValueError("ROI 必须为 [x, y, w, h]")
        x, y, w, h = value
        if x < 0 or y < 0 or w <= 0 or h <= 0:
            raise ValueError("ROI 必须满足 x,y>=0 且 w,h>0")
        return (int(x), int(y), int(w), int(h))

    @model_validator(mode="after")
    def _check_extra_semantics(self):
        if self.calibration is not None:
            # Re-validate calibration dataclass fields by reconstructing if needed in store.
            pass
        return self
