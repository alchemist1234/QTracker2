from fractions import Fraction

import pytest

from qtracker.compat.legacy_runtime import build_analysis_params
from qtracker.core.errors import CoreValidationError
from qtracker.core.models import FrameRange, VideoMeta
from qtracker.core.params import DetectionMode
from src.settings.default_settings import SettingKey
from tests.fixtures.common import DefaultSettings


def _meta(frame_count=100):
    return VideoMeta(width=640, height=480, fps=Fraction(10, 1), frame_count=frame_count)


def test_build_params_from_legacy_settings():
    settings = DefaultSettings(
        overrides={
            SettingKey.median_blur: 5,
            SettingKey.gaussian_blur: 5,
            SettingKey.opening_size: 2,
            SettingKey.closing_size: 3,
            SettingKey.apply_hist_eq: True,
            SettingKey.adaptive_hist_limit: 2,
            SettingKey.bilateral_size: 6,
            SettingKey.bilateral_color: 76,
            SettingKey.bilateral_space: 75,
            SettingKey.search_radius: 35,
            SettingKey.minimum_area_for_detection: 25,
            SettingKey.maximum_area_for_detection: 2500,
            SettingKey.memory_frames: 30,
            SettingKey.threshold: 180,
            SettingKey.derivative_order: 2,
            SettingKey.kernel_size: 7,
            SettingKey.split_circular_particles: True,
            SettingKey.split_radius: 12,
            SettingKey.start_frame: 5,
            SettingKey.stop_frame: 20,
        }
    )
    params = build_analysis_params(settings, _meta(100))
    detection = params.detection
    assert detection.mode == DetectionMode.GRADIENT
    assert detection.threshold == 180
    assert detection.median_blur == 5
    assert detection.gaussian_blur == 5
    assert detection.opening_size == 3
    assert detection.closing_size == 3
    assert detection.apply_hist_eq is True
    assert detection.clahe_clip == 2.0
    assert detection.bilateral is not None and detection.bilateral.enabled
    assert detection.bilateral.diameter == 5
    assert detection.bilateral.sigma_color == 76
    assert detection.bilateral.sigma_space == 75
    assert detection.min_area == 25
    assert detection.max_area == 2500
    assert detection.derivative_order == 2
    assert detection.sobel_kernel_size == 7
    assert detection.sobel_threshold == 7.0
    assert detection.split_enabled is True
    assert detection.split_radius == 12
    assert detection.subpixel is True
    tracking = params.tracking
    assert tracking.search_radius_px == 35
    assert tracking.max_missing_frames == 30
    assert tracking.min_confirm_frames == 1
    assert tracking.prediction == "constant_velocity"
    # Legacy 1-based inclusive [5, 20] -> core 0-based [4, 20)
    assert params.frame_range == FrameRange(4, 20)
    assert params.roi is None


def test_build_params_defaults_and_invalid_range(caplog):
    settings = DefaultSettings(
        overrides={
            SettingKey.start_frame: 50,
            SettingKey.stop_frame: 10,
            SettingKey.bilateral_size: 0,
            SettingKey.minimum_area_for_detection: 100,
            SettingKey.maximum_area_for_detection: 10,
            SettingKey.kernel_size: 2,
        }
    )
    with caplog.at_level("WARNING"):
        params = build_analysis_params(settings, _meta(20))
    # start 50 exceeds video length 20 -> reset to frame 1; stop=10 -> core [0,10)
    assert params.frame_range == FrameRange(0, 10)
    assert "帧范围调整" in caplog.text
    assert params.detection.bilateral is None
    assert params.detection.min_area == 30 and params.detection.max_area == 3000
    assert params.detection.sobel_kernel_size == 3
    assert params.tracking.search_radius_px > 0


def test_build_params_requires_known_frame_count():
    settings = DefaultSettings()
    with pytest.raises(CoreValidationError):
        build_analysis_params(settings, _meta(None))
