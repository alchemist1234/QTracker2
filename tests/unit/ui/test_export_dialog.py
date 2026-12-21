from fractions import Fraction

from PySide6.QtWidgets import QDialog

from qtracker.core.models import FrameRange
from qtracker.core.video.writer import resolve_video_codec
from qtracker.ui.export_dialog import EXPORT_FILTER, ExportVideoDialog


def test_export_dialog_validation_and_values(qapp, tmp_path):
    dialog = ExportVideoDialog(
        total_frames=10,
        default_output_path=str(tmp_path / "out.mp4"),
        crop_available=True,
        source_fps=Fraction(25, 1),
    )
    try:
        assert dialog.overlay_check.isChecked() is True
        assert dialog.crop_check.isEnabled() and dialog.crop_check.isChecked()
        assert dialog.selected_frame_range() == FrameRange(0, 10)
        # invalid path extension rejected inline without accepting
        dialog.output_edit.setText(str(tmp_path / "out.flv"))
        assert dialog.validate() is False
        assert dialog.error_label.text()
        assert dialog.values() is None

        # empty path rejected
        dialog.output_edit.setText("")
        assert dialog.validate() is False

        # valid path and range accepted
        dialog.output_edit.setText(str(tmp_path / "out.avi"))
        dialog.quality_combo.setCurrentIndex(1)  # medium
        dialog.range_radio.setChecked(True)
        dialog.start_spin.setValue(3)
        dialog.end_spin.setValue(7)
        dialog.scale_spin.setValue(0.5)
        dialog._on_accept()
        assert dialog.result() == QDialog.DialogCode.Accepted
        values = dialog.values()
        assert values is not None
        assert values["output_path"].name == "out.avi"
        assert values["quality"] == "medium"
        assert values["render_overlay"] is True
        assert values["use_crop"] is True
        assert values["scale"] == 0.5
        assert values["frame_range"] == FrameRange(2, 7)
    finally:
        dialog.close()


def test_export_dialog_rejects_invalid_range_and_missing_dir(qapp, tmp_path):
    dialog = ExportVideoDialog(total_frames=5, default_output_path=str(tmp_path / "out.webm"))
    try:
        dialog.range_radio.setChecked(True)
        dialog.start_spin.setValue(4)
        dialog.end_spin.setValue(2)
        assert dialog.validate() is False
        assert "帧范围无效" in dialog.error_label.text()
        dialog.start_spin.setValue(1)
        dialog.end_spin.setValue(5)
        assert dialog.validate() is True
        dialog.output_edit.setText(str(tmp_path / "missing_dir" / "out.mp4"))
        assert dialog.validate() is False
        assert "输出目录不存在" in dialog.error_label.text()
    finally:
        dialog.close()


def test_export_dialog_browse_and_defaults(qapp, tmp_path, monkeypatch):
    import qtracker.ui.export_dialog as export_module

    picked = tmp_path / "picked.mov"
    monkeypatch.setattr(
        export_module.QFileDialog,
        "getSaveFileName",
        lambda *a, **k: (str(picked), EXPORT_FILTER),
    )
    dialog = ExportVideoDialog(total_frames=3, source_path=str(tmp_path / "src.avi"))
    try:
        dialog.browse_btn.click()
        assert dialog.output_edit.text() == str(picked)
        # default values dict after accept
        dialog._on_accept()
        values = dialog.values()
        assert values["output_path"] == picked
        assert values["quality"] == "high"
        assert values["frame_range"] == FrameRange(0, 3)
        # dialog without frames rejects
        empty = ExportVideoDialog(total_frames=None, default_output_path=str(tmp_path / "x.mp4"))
        try:
            assert empty.validate() is False
        finally:
            empty.close()
        # all supported extensions are accepted
        for ext in (".mp4", ".mov", ".avi", ".webm"):
            try:
                resolve_video_codec(tmp_path / f"a{ext}")
            except Exception:
                continue
            dialog.output_edit.setText(str(tmp_path / f"a{ext}"))
            assert dialog.validate() is True
    finally:
        dialog.close()
