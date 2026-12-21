import threading
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from qtracker.core.errors import (
    DecodeError,
    FrameOutOfRangeError,
    OperationCancelled,
    UnsupportedVideoError,
    VideoOpenError,
)
from qtracker.core.video import (
    PyAVSource,
    apply_rotation,
    create_source,
    detect_rotation,
    normalize_rotation,
)
from qtracker.core.video import pyav_source as pyav_source_module
from tests.fixtures.video_factory import make_av_video, make_video


def _expected_intensity(frame_index: int) -> int:
    return min(255, 20 + (frame_index + 1) * 20)


def _assert_texture_matches(frame, frame_index: int, tolerance: int = 4):
    value = int(frame.rgb[0, 0, 0])
    assert abs(value - _expected_intensity(frame_index)) <= tolerance, (
        f"frame {frame_index}: got {value}, expected ~{_expected_intensity(frame_index)}"
    )
    assert frame.rgb.shape[2] == 3


def test_metadata_sequential_decoding_and_subranges(tmp_path):
    path = make_av_video(
        tmp_path / "sample.mp4", width=64, height=48, frames=8, fps=Fraction(10, 1), gop_size=4
    )
    with create_source(path) as source:
        meta = source.meta
        assert (meta.width, meta.height) == (64, 48)
        assert meta.fps == Fraction(10, 1)
        assert meta.frame_count == 8
        assert meta.rotation == 0
        assert meta.codec
        assert meta.bit_depth == 8
        assert meta.duration_s == pytest.approx(0.8, abs=0.15)

        frames = list(source.frames())
        assert [f.index for f in frames] == list(range(8))
        for frame in frames:
            assert frame.rgb.shape == (48, 64, 3)
            assert frame.rgb.dtype == np.uint8
            assert frame.rgb.flags.c_contiguous
            assert not frame.rgb.flags.writeable
            assert frame.time_s is None  # CFR: computed by TimeBase
            _assert_texture_matches(frame, frame.index)
        values = [int(f.rgb[0, 0, 0]) for f in frames]
        assert values == sorted(values)

        subset = list(source.frames(start=3, end=8, step=2))
        assert [f.index for f in subset] == [3, 5, 7]
        for frame in subset:
            _assert_texture_matches(frame, frame.index)

        # start>3 exercises keyframe seeking (gop_size=4)
        tail = list(source.frames(start=5, end=8))
        assert [f.index for f in tail] == [5, 6, 7]
        for frame in tail:
            _assert_texture_matches(frame, frame.index)

        assert list(source.frames(start=5, end=5)) == []
        with pytest.raises(ValueError):
            source.frames(start=-1)
        with pytest.raises(ValueError):
            source.frames(step=0)
        with pytest.raises(ValueError):
            source.frames(start=0, end=-1)


def test_index_and_random_access_read_frame(tmp_path):
    path = make_av_video(tmp_path / "sample.mp4", width=64, height=48, frames=8, gop_size=4)
    source = create_source(path)
    try:
        index = source.ensure_index()
        assert index.frame_count == 8
        assert index.is_vfr is False
        assert index.frame_times_s is None
        assert index.time_base is not None
        assert index.keyframes.dtype == np.int32
        assert list(index.keyframes) == sorted(set(index.keyframes.tolist()))
        assert index.keyframes[0] == 0
        assert len(index.keyframes) >= 2
        assert source.ensure_index() is index
        assert source.index is index
        assert source.meta.frame_count == 8

        for frame_index in [5, 2, 0, 7, 6, 1]:
            frame = source.read_frame(frame_index)
            assert frame.index == frame_index
            _assert_texture_matches(frame, frame_index)

        cached = source.read_frame(2)
        assert source.read_frame(2) is cached

        with pytest.raises(FrameOutOfRangeError):
            source.read_frame(8)
        with pytest.raises(FrameOutOfRangeError):
            source.read_frame(-1)
        with pytest.raises(FrameOutOfRangeError):
            source.read_frame(1.5)  # type: ignore[arg-type]
    finally:
        source.close()
        source.close()  # idempotent


def test_index_frames_cancellation(tmp_path):
    path = make_av_video(tmp_path / "sample.mp4", width=64, height=48, frames=8, gop_size=4)
    with create_source(path) as source:
        event = threading.Event()
        event.set()
        with pytest.raises(OperationCancelled):
            source.ensure_index(cancel=event)
        with pytest.raises(OperationCancelled):
            list(source.frames(cancel=event))

        # Cancel from the progress callback during index building
        event2 = threading.Event()
        calls = []

        def progress(done, total):
            calls.append((done, total))
            event2.set()

        with pytest.raises(OperationCancelled):
            source.ensure_index(cancel=event2, progress=progress)
        assert calls, "progress callback should be invoked at least once"

        # Cancel mid-iteration of frames()
        event3 = threading.Event()
        generator = source.frames(cancel=event3)
        first = next(generator)
        assert first.index == 0
        event3.set()
        with pytest.raises(OperationCancelled):
            next(generator)
        generator.close()


def test_vfr_index_and_timebase_times(tmp_path):
    path = make_av_video(
        tmp_path / "vfr.mkv",
        width=64,
        height=48,
        frames=8,
        pattern="index",
        vfr=True,
        gop_size=4,
    )
    durations = [0.05, 0.1, 0.05, 0.2, 0.1, 0.05, 0.15, 0.1]
    expected_times = np.concatenate([[0.0], np.cumsum(durations[:-1])])
    with create_source(path) as source:
        assert source.meta.frame_count is None
        index = source.ensure_index()
        assert index.frame_count == 8
        assert index.is_vfr is True
        assert index.frame_times_s is not None
        assert np.allclose(index.frame_times_s, expected_times, atol=1e-6)
        assert source.meta.frame_count == 8
        assert source.meta.is_vfr is True

        frames = list(source.frames())
        assert len(frames) == 8
        for frame in frames:
            assert frame.time_s == pytest.approx(expected_times[frame.index], abs=1e-6)
            _assert_texture_matches(frame, frame.index)

        frame4 = source.read_frame(4)
        assert frame4.index == 4
        assert frame4.time_s == pytest.approx(expected_times[4], abs=1e-6)

        subset = list(source.frames(start=3))
        assert [f.index for f in subset] == [3, 4, 5, 6, 7]
        assert subset[0].time_s == pytest.approx(expected_times[3], abs=1e-6)


def test_rotation_helpers_and_rotated_decoding(monkeypatch, tmp_path):
    assert detect_rotation({"rotate": "90"}) == 90
    assert detect_rotation({"rotate": -90}) == 270
    assert detect_rotation({"rotate": 360}) == 0
    assert detect_rotation({"rotation": 180}) == 180
    assert detect_rotation(None) == 0
    assert detect_rotation({"rotate": "invalid"}) == 0

    class SideData:
        rotation = 270

    assert detect_rotation(None, {"displaymatrix": SideData()}) == 270
    assert detect_rotation(None, {"DISPLAYMATRIX": {"rotation": 90}}) == 90
    assert normalize_rotation("bad") == 0

    arr = np.arange(2 * 3 * 3, dtype=np.uint8).reshape(2, 3, 3)
    r90 = apply_rotation(arr, 90)
    assert r90.shape == (3, 2, 3)
    assert np.array_equal(r90, np.ascontiguousarray(np.rot90(arr, k=-1)))
    assert np.array_equal(apply_rotation(arr, 180), np.ascontiguousarray(np.rot90(arr, k=2)))
    assert np.array_equal(apply_rotation(arr, 270), np.ascontiguousarray(np.rot90(arr, k=1)))
    assert np.array_equal(apply_rotation(arr, 0), arr)
    assert apply_rotation(arr, 0).flags.c_contiguous

    path = make_av_video(
        tmp_path / "rot.mp4", width=64, height=48, frames=4, pattern="corners", gop_size=2
    )
    monkeypatch.setattr(pyav_source_module, "detect_rotation", lambda *a, **k: 90)
    with create_source(path) as source:
        assert source.meta.rotation == 90
        assert (source.meta.width, source.meta.height) == (48, 64)
        frame = source.read_frame(0)
        assert frame.rgb.shape == (64, 48, 3)
        for f in source.frames(0, 2):
            assert f.rgb.shape == (64, 48, 3)


def test_open_errors_and_truncated_video(tmp_path):
    with pytest.raises(VideoOpenError):
        create_source(tmp_path / "missing.mp4")
    garbage = tmp_path / "garbage.mp4"
    garbage.write_text("this is not a video", encoding="utf-8")
    with pytest.raises(DecodeError):
        create_source(garbage)
    with pytest.raises(UnsupportedVideoError):
        create_source(garbage, backend="opencv")
    with pytest.raises(UnsupportedVideoError):
        create_source(garbage, backend="unknown")

    valid = make_av_video(tmp_path / "valid.mp4", width=64, height=48, frames=8, gop_size=4)
    raw = valid.read_bytes()
    truncated = tmp_path / "truncated.mp4"
    truncated.write_bytes(raw[: len(raw) // 2])
    try:
        with create_source(truncated) as source:
            frames = list(source.frames())
            assert len(frames) < 8
    except DecodeError:
        pass  # raising DecodeError for corrupt input is also acceptable


def test_opencv_generated_video_smoke(tmp_path):
    path = make_video(tmp_path / "legacy.avi", width=64, height=48, frame_count=5, fps=10)
    with create_source(path) as source:
        assert source.meta.width == 64 and source.meta.height == 48
        assert source.meta.frame_count == 5
        frames = list(source.frames())
        assert [f.index for f in frames] == [0, 1, 2, 3, 4]
        assert frames[0].rgb.shape == (48, 64, 3)


def test_grayscale_video_smoke(tmp_path):
    import av

    try:
        av.codec.Codec("ffv1", "w")
    except Exception:
        pytest.skip("ffv1 encoder not available")
    path = tmp_path / "gray.mkv"
    output = av.open(str(path), "w")
    try:
        stream = output.add_stream("ffv1", rate=Fraction(5, 1))
        stream.width = 32
        stream.height = 24
        stream.pix_fmt = "gray"
        try:
            stream.codec_context.gop_size = 2
        except Exception:
            pass
        for index in range(4):
            image = np.full((24, 32), 40 + index * 30, dtype=np.uint8)
            frame = av.VideoFrame.from_ndarray(image, format="gray")
            for packet in stream.encode(frame):
                output.mux(packet)
        for packet in stream.encode():
            output.mux(packet)
    finally:
        output.close()

    with create_source(path) as source:
        assert source.meta.pixel_format == "gray"
        frames = list(source.frames())
        assert len(frames) == 4
        for index, frame in enumerate(frames):
            assert frame.rgb.shape == (24, 32, 3)
            value = int(frame.rgb[0, 0, 0])
            assert abs(value - (40 + index * 30)) <= 2
            assert int(frame.rgb[0, 0, 1]) == value
            assert int(frame.rgb[0, 0, 2]) == value
