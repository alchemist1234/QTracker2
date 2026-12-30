"""Pydantic models for analysis parameters and display settings."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from qtracker.core.errors import CoreValidationError
from qtracker.core.models import ROI, FrameRange, VideoMeta
from qtracker.core.util import is_valid_hex_color


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _validate_color(value: str, field_name: str = "color") -> str:
    if not is_valid_hex_color(value):
        raise ValueError(f"{field_name} 必须是 #RRGGBB 或 #AARRGGBB，实际为 {value!r}")
    return value


def _validate_color_list(values: list[str], field_name: str) -> list[str]:
    if not values:
        raise ValueError(f"{field_name} 至少需要一个颜色")
    for item in values:
        _validate_color(item, field_name)
    return values


def _is_off_or_odd(value: int, *, allow_one_off: bool = False) -> bool:
    if value == 0:
        return True
    if allow_one_off and value == 1:
        return True
    return value >= 1 and value % 2 == 1


class DetectionMode(StrEnum):
    THRESHOLD = "threshold"
    OTSU = "otsu"
    ADAPTIVE = "adaptive"
    GRADIENT = "gradient"


class BilateralParams(_Model):
    diameter: int = Field(default=5, ge=0)
    sigma_color: int = Field(default=75, ge=1)
    sigma_space: int = Field(default=75, ge=1)
    enabled: bool = False

    @field_validator("diameter")
    @classmethod
    def _diameter_odd(cls, value: int) -> int:
        if value != 0 and value % 2 != 1:
            raise ValueError("bilateral.diameter 必须为奇数或 0")
        return value


class DetectionParams(_Model):
    mode: DetectionMode = DetectionMode.THRESHOLD
    threshold: int = Field(default=128, ge=0, le=255)
    invert: bool = False
    apply_hist_eq: bool = False
    clahe_clip: float | None = Field(default=None, ge=0)
    gaussian_blur: int = Field(default=0, ge=0)
    median_blur: int = Field(default=0, ge=0)
    bilateral: BilateralParams | None = None
    background_correction: bool = False
    background_kernel: int = Field(default=51, ge=3)
    opening_size: int = Field(default=0, ge=0)
    closing_size: int = Field(default=0, ge=0)
    min_area: float = Field(default=30, ge=0)
    max_area: float = Field(default=3000, gt=0)
    split_enabled: bool = False
    split_radius: float = Field(default=10, gt=0)
    subpixel: bool = True
    adaptive_block_size: int = Field(default=31, ge=3)
    adaptive_c: float = 2.0
    sobel_kernel_size: int = Field(default=5, ge=3)
    sobel_threshold: float = Field(default=5, ge=0)
    derivative_order: int = Field(default=1, ge=1, le=2)

    @field_validator("gaussian_blur")
    @classmethod
    def _gaussian_odd(cls, value: int) -> int:
        if not _is_off_or_odd(value):
            raise ValueError("gaussian_blur 必须为 0 或奇数")
        return value

    @field_validator("median_blur")
    @classmethod
    def _median_odd(cls, value: int) -> int:
        if not _is_off_or_odd(value, allow_one_off=True):
            raise ValueError("median_blur 必须为 0/1 或奇数")
        return value

    @field_validator("opening_size", "closing_size")
    @classmethod
    def _morph_odd(cls, value: int) -> int:
        if not _is_off_or_odd(value, allow_one_off=True):
            raise ValueError("形态学核大小必须为 0/1 或奇数")
        return value

    @field_validator("background_kernel", "adaptive_block_size", "sobel_kernel_size")
    @classmethod
    def _required_odd(cls, value: int) -> int:
        if value < 3 or value % 2 != 1:
            raise ValueError("该核大小必须为 >=3 的奇数")
        return value

    @model_validator(mode="after")
    def _check_ranges(self):
        if self.min_area >= self.max_area:
            raise ValueError("min_area 必须小于 max_area")
        return self


class TrackingParams(_Model):
    search_radius_px: float = Field(default=40, gt=0)
    max_missing_frames: int = Field(default=40, ge=0)
    min_confirm_frames: int = Field(default=1, ge=1)
    prediction: Literal["none", "constant_velocity"] = "constant_velocity"
    process_noise: float = Field(default=1.0, ge=0)
    measurement_noise: float = Field(default=1.0, gt=0)
    adaptive_gate: bool = False
    appearance_weight: float = Field(default=0.0, ge=0)
    stitch_tracklets: bool = False
    stitch_max_gap_frames: int = Field(default=100, ge=1)

    @model_validator(mode="after")
    def _check_tracking_combinations(self):
        if self.adaptive_gate and self.prediction != "constant_velocity":
            raise ValueError("adaptive_gate 需要 prediction='constant_velocity'")
        return self


class AnalysisParams(_Model):
    schema_version: int = Field(default=1, ge=1)
    detection: DetectionParams = Field(default_factory=DetectionParams)
    tracking: TrackingParams = Field(default_factory=TrackingParams)
    roi: ROI | None = None
    frame_range: FrameRange | None = None

    def validate_for_meta(self, meta: VideoMeta) -> None:
        if self.roi is not None and (self.roi.x1 > meta.width or self.roi.y1 > meta.height):
            raise CoreValidationError(f"分析 ROI {self.roi.to_list()} 超出视频画面 {meta.width}x{meta.height}")
        if self.frame_range is not None and meta.frame_count is not None and self.frame_range.end > meta.frame_count:
            raise CoreValidationError(
                f"帧范围 [{self.frame_range.start}, {self.frame_range.end}) 超出视频总帧数 {meta.frame_count}"
            )


class GradientStop(_Model):
    pos: float = Field(ge=0, le=1)
    color: str

    @field_validator("color")
    @classmethod
    def _check_color(cls, value: str) -> str:
        return _validate_color(value)


def default_speed_gradient() -> list[GradientStop]:
    return [
        GradientStop(pos=0.0, color="#0000FF"),
        GradientStop(pos=0.5, color="#00FF00"),
        GradientStop(pos=1.0, color="#FF0000"),
    ]


class DisplaySettings(_Model):
    schema_version: int = Field(default=1, ge=1)
    show_particles: bool = True
    show_marks: bool = True
    show_trajectories: bool = True
    show_frame_label: bool = True
    show_scale_bar: bool = False
    particle_colors: list[str] = Field(default_factory=lambda: ["#00FF00"])
    particle_size_px: float = Field(default=4, gt=0)
    mark_colors: list[str] = Field(default_factory=lambda: ["#FF0000"])
    mark_size_pt: float = Field(default=10, gt=0)
    mark_font: str = ""
    same_mark_color_with_particle: bool = False
    trajectory_colors: list[str] = Field(default_factory=lambda: ["#0000FF"])
    trajectory_width_px: float = Field(default=2, gt=0)
    same_trajectory_color_with_particle: bool = True
    trajectory_color_with_speed: bool = False
    speed_gradient: list[GradientStop] = Field(default_factory=default_speed_gradient)
    min_color_speed: float = 0.0
    max_color_speed: float = 100.0
    speed_units: Literal["um", "px"] = "px"
    frame_label_colors: list[str] = Field(default_factory=lambda: ["#0000FF"])
    frame_label_size_pt: float = Field(default=18, gt=0)
    frame_label_font: str = ""
    frame_label_pos: Literal["left_top", "left_bottom", "right_top", "right_bottom"] = "left_top"
    scale_bar_color: str = "#FFFFFF"
    scale_bar_font_size_pt: float = Field(default=10, gt=0)
    trail_mode: Literal["last_n_frames", "all"] = "last_n_frames"
    trail_n_frames: int = Field(default=30, ge=1)

    @field_validator("particle_colors", "mark_colors", "trajectory_colors", "frame_label_colors")
    @classmethod
    def _check_color_lists(cls, values: list[str], info) -> list[str]:
        return _validate_color_list(values, info.field_name)

    @field_validator("scale_bar_color")
    @classmethod
    def _check_scale_bar_color(cls, value: str) -> str:
        return _validate_color(value, "scale_bar_color")

    @field_validator("speed_gradient")
    @classmethod
    def _check_gradient(cls, values: list[GradientStop]) -> list[GradientStop]:
        if not values:
            raise ValueError("speed_gradient 至少需要一个颜色停靠点")
        return values

    @model_validator(mode="after")
    def _check_speed_range(self):
        if self.min_color_speed >= self.max_color_speed:
            raise ValueError("min_color_speed 必须小于 max_color_speed")
        return self
