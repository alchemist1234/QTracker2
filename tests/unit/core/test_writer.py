from fractions import Fraction
from pathlib import Path

import pytest

from qtracker.core.errors import ExportError
from qtracker.core.models import ROI
from qtracker.core.video.writer import (
    compute_output_size,
    encoder_available,
    quality_options,
    resolve_video_codec,
)


def test_resolve_video_codec_and_extensions(tmp_path):
    for ext in (".mp4", ".mov", ".avi", ".webm"):
        lower = resolve_video_codec(tmp_path / f"out{ext}")
        upper = resolve_video_codec(tmp_path / f"out{ext.upper()}")
        assert lower == upper
        p_ext, codec, container, pix_fmt = lower
        assert p_ext == ext
        assert container in ("mp4", "mov", "avi", "webm")
        assert encoder_available(codec)
        assert pix_fmt
    with pytest.raises(ExportError):
        resolve_video_codec(tmp_path / "out.flv")
    with pytest.raises(ExportError):
        resolve_video_codec(tmp_path / "out")
    with pytest.raises(ExportError):
        resolve_video_codec(tmp_path / "out.mp4", "definitely_missing_codec")
    # Explicit available codec override
    ext, codec, container, pix_fmt = resolve_video_codec(tmp_path / "out.mp4", "libx264")
    assert codec == "libx264" and pix_fmt == "yuv420p"
    if encoder_available("prores_ks"):
        assert resolve_video_codec(tmp_path / "out.mov", "prores_ks")[3] == "yuv422p10le"


def test_quality_options():
    assert quality_options("libx264", "high") == {"preset": "medium", "crf": "18"}
    assert quality_options("libx264", "medium")["crf"] == "23"
    assert quality_options("libx264", "low")["crf"] == "28"
    assert quality_options("libx264", 20)["crf"] == "20"
    assert quality_options("libvpx-vp9", "high")["crf"] == "22"
    assert quality_options("libvpx-vp9", "low")["crf"] == "34"
    assert quality_options("prores_ks", "high")["qscale"] == "2"
    assert quality_options("mjpeg", "medium")["qscale"] == "4"
    assert quality_options("mpeg4", "medium")["b"] == "4000k"
    assert quality_options("unknown_codec", "high") == {}
    with pytest.raises(ExportError):
        quality_options("libx264", "ultra")
    with pytest.raises(ExportError):
        quality_options("libx264", 99)


def test_compute_output_size_crop_scale_even_dimensions():
    assert compute_output_size(100, 80, None, 1.0) == (100, 80)
    assert compute_output_size(101, 81, None, 1.0) == (100, 80)  # yuv420p even rounding
    assert compute_output_size(100, 80, ROI(10, 5, 40, 30), 0.5) == (20, 14)
    assert compute_output_size(100, 80, ROI(10, 5, 41, 31), 1.0) == (40, 30)
    assert compute_output_size(101, 81, None, 1.0, "rgb24") == (101, 81)
    assert compute_output_size(2, 2, None, 0.05) == (2, 2)  # minimum 2 for even pixel formats
    with pytest.raises(ExportError):
        compute_output_size(100, 80, ROI(90, 70, 20, 20), 1.0)
    with pytest.raises(ExportError):
        compute_output_size(100, 80, None, 0.0)
    with pytest.raises(ExportError):
        compute_output_size(100, 80, None, 5.0)
    with pytest.raises(ExportError):
        compute_output_size(0, 80, None, 1.0)
