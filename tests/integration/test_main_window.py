from fractions import Fraction

from PySide6.QtWidgets import QDialog

from qtracker.core.models import FrameRange, VideoMeta
from src.settings.settings import Settings
from src.view.setting import SettingDialog
from src.view.main import MainWindow


def test_action_enable_state_on_main_window(qapp, tmp_path):
    settings = Settings(str(tmp_path / "config.ini"))
    window = MainWindow(settings)
    try:
        assert window.ui.t_act_analyze.isEnabled() is False
        assert window.ui.m_act_analyze.isEnabled() is False
        assert window.ui.t_act_compute.isEnabled() is False
        assert window.ui.t_act_export.isEnabled() is False
        assert window.ui.btn_show_result.isEnabled() is False
        assert window.ui.btn_move is window.btn_move
        assert window.stop_analyze_action.isEnabled() is False
        assert window.cancel_export_action.isEnabled() is False

        # Video metadata ready, no particles yet
        window.file_path = str(tmp_path / "video.avi")
        meta = VideoMeta(width=64, height=48, fps=Fraction(10, 1), frame_count=5)
        window.meta = meta
        window.video_meta.frame_count = 5
        window.track_controller.set_meta(meta)
        window._update_actions_enabled()
        assert window.ui.t_act_analyze.isEnabled() is True
        assert window.ui.t_act_export.isEnabled() is True
        assert window.ui.t_act_compute.isEnabled() is False
        assert window.ui.btn_show_result.isEnabled() is False

        # Particle exists -> compute enabled
        window.track_controller.add_observation_at(0, 2.0, 3.0)
        window._update_actions_enabled()
        assert window.ui.t_act_compute.isEnabled() is True
        assert window.ui.btn_show_result.isEnabled() is False

        # Result calculated -> show result enabled
        window._result_ready = True
        window._update_actions_enabled()
        assert window.ui.btn_show_result.isEnabled() is True
    finally:
        window.close()


def test_legacy_controls_and_setting_dialog(qapp, tmp_path):
    settings = Settings(str(tmp_path / "config.ini"))
    window = MainWindow(settings)
    try:
        assert window.canvas is not None
        assert window.track_controller is window.controller
        assert window.playback is window.playback_controller
        assert window.result_dialog is not None

        dialog = SettingDialog(settings)
        try:
            assert dialog.ui.spb_threshold.isEnabled() is False
            assert "阈值模式" in dialog.ui.spb_threshold.toolTip()
            assert dialog.ui.chb_split_particles.isEnabled() is True
            assert dialog.ui.spb_particle_radius_for_split.isEnabled() is True
            assert "分裂" in dialog.ui.chb_split_particles.toolTip()
        finally:
            dialog.close()
    finally:
        window.close()
