from pathlib import Path

from src.model.qt_models import DataHelper
from src.settings.settings import Settings
from src.view.main import MainWindow
from src.view.setting import SettingDialog
from src.view.video_scene import VideoScene
from tests.fixtures.common import DefaultSettings


def test_action_enable_state_on_main_window(qapp, tmp_path):
    settings = Settings(str(tmp_path / "config.ini"))
    window = MainWindow(settings)
    try:
        # Initially no video: actions disabled
        assert window.ui.t_act_analyze.isEnabled() is False
        assert window.ui.m_act_analyze.isEnabled() is False
        assert window.ui.t_act_compute.isEnabled() is False
        assert window.ui.t_act_export.isEnabled() is False
        assert window.ui.gv_video.btn_group.ui.btn_show_result.isEnabled() is False

        # Video metadata/frames present, no particles yet
        window.file_path = str(tmp_path / "video.avi")
        window.scene.frames_base64 = {1: b""}
        window._update_actions_enabled()
        assert window.ui.t_act_analyze.isEnabled() is True
        assert window.ui.t_act_export.isEnabled() is True
        assert window.ui.t_act_compute.isEnabled() is False
        assert window.ui.gv_video.btn_group.ui.btn_show_result.isEnabled() is False

        # Particle exists -> compute enabled
        window.scene.data_helper.particle_positions.add_particle(1, 1, (2, 3))
        window._update_actions_enabled()
        assert window.ui.t_act_compute.isEnabled() is True
        assert window.ui.gv_video.btn_group.ui.btn_show_result.isEnabled() is False

        # Result calculated -> show result enabled
        window.scene.data_helper.analyze_result = {1: []}
        window._update_actions_enabled()
        assert window.ui.gv_video.btn_group.ui.btn_show_result.isEnabled() is True
    finally:
        window.close()


def test_data_helper_helpers_and_dead_controls_disabled(qapp, tmp_path):
    helper = DataHelper(DefaultSettings())
    assert helper.has_particles() is False
    assert helper.max_particle_id() == 0
    helper.particle_positions.add_particle(1, 3, (1, 1))
    helper.particle_positions.add_particle(2, 5, (2, 2))
    assert helper.has_particles() is True
    assert helper.max_particle_id() == 5

    # Scene helper for export availability
    scene = VideoScene()
    assert scene.has_frames() is False

    settings = Settings(str(tmp_path / "config.ini"))
    dialog = SettingDialog(settings)
    try:
        assert dialog.ui.spb_threshold.isEnabled() is False
        assert dialog.ui.chb_split_particles.isEnabled() is False
        assert dialog.ui.spb_particle_radius_for_split.isEnabled() is False
        assert "未生效" in dialog.ui.spb_threshold.toolTip()
    finally:
        dialog.close()
