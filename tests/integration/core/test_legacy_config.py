from fractions import Fraction
from pathlib import Path

import pytest

from qtracker.compat.legacy_config import import_legacy_config

FIXTURE_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "data"


def test_import_legacy_config_maps_values():
    result = import_legacy_config(FIXTURE_DIR / "legacy_config.ini")
    analysis = result.analysis
    detection = analysis.detection

    assert detection.mode.value == "gradient"
    assert detection.threshold == 180
    assert detection.median_blur == 5
    assert detection.gaussian_blur == 5
    # opening_size=2 (invalid even kernel) normalized to next valid odd kernel 3
    assert detection.opening_size == 3
    assert detection.closing_size == 3
    assert detection.apply_hist_eq is True
    assert detection.clahe_clip == 2.0
    assert detection.bilateral is not None
    assert detection.bilateral.enabled is True
    assert detection.bilateral.diameter == 5  # 6 -> 5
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

    tracking = analysis.tracking
    assert tracking.search_radius_px == 35
    assert tracking.max_missing_frames == 30
    assert tracking.min_confirm_frames == 1
    assert tracking.prediction == "constant_velocity"

    display = result.display
    assert display.particle_colors == ["#FF0000", "#00FF00"]
    assert display.particle_size_px == 6
    assert display.mark_colors == ["#0000FF"]
    assert display.mark_size_pt == 12
    assert display.mark_font == "SimHei"
    assert display.same_mark_color_with_particle is False
    assert display.trajectory_colors == ["#FF8000"]
    assert display.trajectory_width_px == 3
    assert display.same_trajectory_color_with_particle is True
    assert display.trajectory_color_with_speed is True
    assert [stop.pos for stop in display.speed_gradient] == [0.0, 1.0]
    assert [stop.color for stop in display.speed_gradient] == ["#0000FF", "#FF0000"]
    assert display.min_color_speed == 1.5
    assert display.max_color_speed == 12.5
    assert display.speed_units == "px"
    assert display.frame_label_colors == ["#00FFFF"]
    assert display.frame_label_size_pt == 22
    assert display.frame_label_font == "Arial"
    assert display.frame_label_pos == "right_top"
    assert display.show_particles is True
    assert display.show_marks is False
    assert display.show_trajectories is True
    assert display.show_frame_label is True
    assert display.trail_mode == "all"

    assert result.calibration.px_per_um == 2.5
    assert result.calibration.fps_override is None
    assert result.source_keys
    warnings = "\n".join(result.warnings)
    assert "show_binary_image" in warnings
    assert "threshold" in warnings
    assert "帧范围" in warnings
    assert "px/帧" in warnings
    assert "opening_size" in warnings
    assert "bilateral_size" in warnings
    assert "粒子分裂" in warnings


def test_import_legacy_bad_values_fall_back_without_raising():
    result = import_legacy_config(FIXTURE_DIR / "legacy_config_bad.ini")
    detection = result.analysis.detection
    assert detection.mode.value == "gradient"
    assert detection.threshold == 255  # clamped from 9999
    assert detection.bilateral is not None and detection.bilateral.diameter == 1
    assert detection.bilateral.sigma_color == 1
    assert detection.sobel_kernel_size == 3
    assert detection.min_area == 30 and detection.max_area == 3000
    assert detection.split_radius == 10
    assert detection.derivative_order == 1
    assert result.analysis.tracking.search_radius_px == 40
    assert result.analysis.tracking.max_missing_frames == 40

    display = result.display
    assert display.particle_colors == ["#00FF00"]
    assert display.particle_size_px == 4
    assert display.min_color_speed == 0.0 and display.max_color_speed == 100.0
    assert [stop.color for stop in display.speed_gradient] == ["#0000FF", "#00FF00", "#FF0000"]
    assert display.frame_label_pos == "left_top"
    assert display.show_particles is True
    assert display.trail_mode == "all"
    assert result.calibration.px_per_um is None
    assert result.warnings


def test_import_legacy_missing_file_returns_defaults(tmp_path):
    result = import_legacy_config(tmp_path / "missing.ini")
    assert result.analysis.detection.mode.value == "gradient"
    assert result.display.trail_mode == "all"
    assert result.warnings and "不存在" in result.warnings[0]
    assert result.calibration.px_per_um is None


def test_import_legacy_corrupt_file_does_not_raise(tmp_path):
    path = tmp_path / "corrupt.ini"
    path.write_bytes(b"\x00\x01\x02 not an ini \xff")
    result = import_legacy_config(path)
    assert result.analysis is not None
    assert result.display is not None
    # Must be valid models regardless of input
    result.analysis.model_dump_json()
    result.display.model_dump_json()
