from fractions import Fraction

from PySide6.QtGui import QColor, QFont

from qtracker.compat.display_bridge import display_settings_from_legacy
from qtracker.core.models import Calibration, VideoMeta
from qtracker.core.timebase import TimeBase
from src.model.models import GradientColor
from src.settings.default_settings import SettingKey
from tests.fixtures.common import DefaultSettings


def test_display_bridge_from_defaults():
    settings = DefaultSettings()
    meta = VideoMeta(width=100, height=80, fps=Fraction(25, 1), frame_count=10)
    display = display_settings_from_legacy(settings, meta=meta)
    assert display.show_particles is True
    assert display.show_marks is True
    assert display.show_trajectories is True
    assert display.show_frame_label is True
    assert display.show_scale_bar is False
    assert display.particle_colors == ["#00FF00"]
    assert display.mark_colors == ["#FF0000"]
    assert display.trajectory_colors == ["#0000FF"]
    assert display.particle_size_px == 4
    assert display.mark_size_pt == 4
    assert display.trajectory_width_px == 2
    assert display.mark_font == "SimHei"
    assert display.frame_label_font == "SimHei"
    assert display.frame_label_pos == "left_top"
    assert display.trail_mode == "all"
    assert display.speed_units == "px"
    # legacy thresholds 0..100 px/frame -> x25 px/s
    assert display.min_color_speed == 0
    assert display.max_color_speed == 2500
    assert [s.color for s in display.speed_gradient] == ["#0000FF", "#00FF00", "#FF0000"]


def test_display_bridge_custom_legacy_values_and_fps_override():
    settings = DefaultSettings(
        {
            SettingKey.particle_color: [QColor(255, 0, 0), QColor(0, 0, 255)],
            SettingKey.mark_color: QColor(10, 20, 30),
            SettingKey.show_particle: False,
            SettingKey.show_mark: False,
            SettingKey.show_trajectory: False,
            SettingKey.show_frame_label: False,
            SettingKey.particle_size: 6,
            SettingKey.mark_size: 12,
            SettingKey.mark_font: QFont("Arial"),
            SettingKey.frame_label_font: QFont("Times New Roman"),
            SettingKey.frame_label_size: 20,
            SettingKey.frame_label_pos: 3,
            SettingKey.frame_label_color: [QColor(0, 255, 255)],
            SettingKey.min_color_speed: 2.0,
            SettingKey.max_color_speed: 10.0,
            SettingKey.trajectory_color_with_speed: True,
            SettingKey.trajectory_speed_color: [
                GradientColor(0.0, QColor(0, 0, 0)),
                GradientColor(1.0, QColor(255, 255, 255)),
            ],
            SettingKey.trajectory_width: 5,
            SettingKey.same_mark_color_with_particle: True,
            SettingKey.same_trajectory_color_with_particle: True,
        }
    )
    meta = VideoMeta(width=100, height=80, fps=Fraction(50, 1), frame_count=10)
    display = display_settings_from_legacy(settings, meta=meta)
    assert display.show_particles is False and display.show_marks is False
    assert display.show_trajectories is False and display.show_frame_label is False
    assert display.particle_colors == ["#FF0000", "#0000FF"]
    assert display.mark_colors == ["#0A141E"]
    assert display.particle_size_px == 6 and display.mark_size_pt == 12
    assert display.trajectory_width_px == 5
    assert display.mark_font == "Arial" and display.frame_label_font == "Times New Roman"
    assert display.frame_label_size_pt == 20 and display.frame_label_pos == "right_bottom"
    assert display.frame_label_colors == ["#00FFFF"]
    assert display.same_mark_color_with_particle is True
    assert display.same_trajectory_color_with_particle is True
    assert display.trajectory_color_with_speed is True
    assert display.min_color_speed == 100 and display.max_color_speed == 500
    assert [(s.pos, s.color) for s in display.speed_gradient] == [(0.0, "#000000"), (1.0, "#FFFFFF")]

    # timebase fallback when meta absent
    tb = TimeBase(VideoMeta(width=10, height=10, fps=Fraction(10, 1), frame_count=5))
    display2 = display_settings_from_legacy(settings, timebase=tb)
    assert display2.min_color_speed == 20 and display2.max_color_speed == 100
    # calibration fps override fallback
    display3 = display_settings_from_legacy(
        DefaultSettings({SettingKey.max_color_speed: 4}),
        calibration=Calibration(fps_override=Fraction(20, 1)),
    )
    assert display3.max_color_speed == 80
    # invalid/empty gradient falls back to default
    bad_settings = DefaultSettings({SettingKey.trajectory_speed_color: []})
    display4 = display_settings_from_legacy(bad_settings)
    assert len(display4.speed_gradient) == 3
    # non-positive min/max range repaired to stay valid
    invalid_range = DefaultSettings(
        {SettingKey.min_color_speed: 5, SettingKey.max_color_speed: 5}
    )
    display5 = display_settings_from_legacy(invalid_range, meta=meta)
    assert display5.max_color_speed > display5.min_color_speed
