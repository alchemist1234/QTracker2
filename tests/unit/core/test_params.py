from fractions import Fraction

import pytest
from pydantic import ValidationError

from qtracker.core.errors import CoreValidationError
from qtracker.core.models import ROI, FrameRange, VideoMeta
from qtracker.core.params import (
    AnalysisParams,
    BilateralParams,
    DetectionMode,
    DetectionParams,
    DisplaySettings,
    GradientStop,
    TrackingParams,
)


def test_default_params_and_json_roundtrip():
    params = AnalysisParams()
    assert params.schema_version == 1
    assert params.detection.mode == DetectionMode.THRESHOLD
    assert params.detection.subpixel is True
    assert params.tracking.prediction == "constant_velocity"
    assert params.roi is None and params.frame_range is None

    params = AnalysisParams(
        detection=DetectionParams(
            mode=DetectionMode.OTSU, gaussian_blur=3, bilateral=BilateralParams(diameter=5, enabled=True)
        ),
        tracking=TrackingParams(search_radius_px=25.5, max_missing_frames=10),
        roi=ROI(1, 2, 10, 20),
        frame_range=FrameRange(3, 30),
    )
    text = params.model_dump_json()
    assert "PySide" not in text
    restored = AnalysisParams.model_validate_json(text)
    assert restored == params

    display = DisplaySettings()
    text = display.model_dump_json()
    assert "PySide" not in text
    restored_display = DisplaySettings.model_validate_json(text)
    assert restored_display == display
    assert restored_display.trail_mode == "last_n_frames"
    assert restored_display.trail_n_frames == 30
    assert len(restored_display.speed_gradient) == 3


@pytest.mark.parametrize(
    "kwargs",
    [
        {"gaussian_blur": 2},
        {"median_blur": 2},
        {"opening_size": 2},
        {"closing_size": 4},
        {"background_kernel": 50},
        {"adaptive_block_size": 30},
        {"sobel_kernel_size": 4},
        {"sobel_kernel_size": 1},
    ],
)
def test_detection_rejects_even_or_too_small_kernels(kwargs):
    with pytest.raises(ValidationError):
        DetectionParams(**kwargs)


def test_detection_valid_kernels_and_range_rules():
    params = DetectionParams(
        gaussian_blur=3,
        median_blur=1,
        opening_size=1,
        closing_size=5,
        background_kernel=51,
        adaptive_block_size=31,
        sobel_kernel_size=5,
        bilateral=BilateralParams(diameter=5, enabled=True),
    )
    assert params.gaussian_blur == 3
    with pytest.raises(ValidationError):
        DetectionParams(min_area=100, max_area=100)
    with pytest.raises(ValidationError):
        DetectionParams(threshold=256)
    with pytest.raises(ValidationError):
        DetectionParams(adaptive_block_size=4)
    with pytest.raises(ValidationError):
        BilateralParams(diameter=6)
    with pytest.raises(ValidationError):
        TrackingParams(search_radius_px=0)
    with pytest.raises(ValidationError):
        TrackingParams(max_missing_frames=-1)
    with pytest.raises(ValidationError):
        TrackingParams(min_confirm_frames=0)
    with pytest.raises(ValidationError):
        TrackingParams(prediction="kalman")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        TrackingParams(appearance_weight=-1)


def test_extra_fields_forbidden():
    with pytest.raises(ValidationError):
        DetectionParams(unknown_field=1)
    with pytest.raises(ValidationError):
        TrackingParams(unknown_field=1)
    with pytest.raises(ValidationError):
        DisplaySettings(unknown_field=1)


def test_display_validation():
    with pytest.raises(ValidationError):
        DisplaySettings(particle_colors=[])
    with pytest.raises(ValidationError):
        DisplaySettings(particle_colors=["red"])
    with pytest.raises(ValidationError):
        DisplaySettings(mark_colors=["#12345"])
    assert DisplaySettings(particle_colors=["#AABBCC", "#aabbccdd"]).particle_colors == ["#AABBCC", "#aabbccdd"]
    with pytest.raises(ValidationError):
        DisplaySettings(speed_gradient=[])
    with pytest.raises(ValidationError):
        DisplaySettings(speed_gradient=[GradientStop(pos=0.5, color="bad")])
    with pytest.raises(ValidationError):
        DisplaySettings(min_color_speed=10, max_color_speed=10)
    with pytest.raises(ValidationError):
        DisplaySettings(trail_n_frames=0)
    with pytest.raises(ValidationError):
        DisplaySettings(frame_label_pos="middle")


def test_validate_for_meta():
    meta = VideoMeta(width=100, height=80, fps=Fraction(10, 1), frame_count=50)
    AnalysisParams(roi=ROI(10, 10, 80, 60), frame_range=FrameRange(0, 50)).validate_for_meta(meta)
    with pytest.raises(CoreValidationError):
        AnalysisParams(roi=ROI(50, 10, 60, 20)).validate_for_meta(meta)
    with pytest.raises(CoreValidationError):
        AnalysisParams(frame_range=FrameRange(0, 51)).validate_for_meta(meta)
    # Unknown frame count skips frame-count bound check
    meta_unknown = VideoMeta(width=100, height=80, fps=Fraction(10, 1), frame_count=None)
    AnalysisParams(frame_range=FrameRange(0, 5000)).validate_for_meta(meta_unknown)
