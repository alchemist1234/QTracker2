"""Integration tests for TIFF / OME-TIFF stacks and 16-bit detection path."""

from __future__ import annotations

import numpy as np
import pytest
import tifffile

from qtracker.core.detection import DetectionPipeline
from qtracker.core.errors import FrameOutOfRangeError, OperationCancelled, UnsupportedVideoError
from qtracker.core.params import DetectionParams
from qtracker.core.video import TiffStackSource, create_source


def _stack(tmp_path, dtype=np.uint16, count=4, shape=(40, 50), value=100, name="stack.tif"):
    arr = np.full((count, *shape), value, dtype=dtype)
    for i in range(count):
        arr[i, 10 + i, 15] = value + 1000 if dtype != np.uint8 else 255
    path = tmp_path / name
    tifffile.imwrite(path, arr, photometric="minisblack")
    return path, arr


def test_tiff_stack_metadata_read_seek_and_frames(tmp_path):
    path, arr = _stack(tmp_path)
    source = create_source(path)
    assert isinstance(source, TiffStackSource)
    try:
        meta = source.meta
        assert (meta.width, meta.height, meta.frame_count) == (50, 40, 4)
        assert meta.bit_depth == 16
        assert meta.pixel_format == "uint16"
        assert meta.codec == "tiff"
        assert meta.fps == 1
        index = source.ensure_index()
        assert index.frame_count == 4
        frame = source.read_frame(0)
        assert frame.rgb.shape == (40, 50, 3)
        assert frame.rgb.dtype == np.uint8
        assert frame.raw_gray is not None and frame.raw_gray.dtype == np.uint16
        assert not frame.raw_gray.flags.writeable
        assert int(frame.raw_gray[10, 15]) == int(arr[0, 10, 15])
        last = source.read_frame(3)
        assert int(last.raw_gray[13, 15]) == int(arr[3, 13, 15])
        frames = list(source.frames(1, 4, 2))
        assert [f.index for f in frames] == [1, 3]
        assert list(source.frames(3, 3)) == []
        with pytest.raises(FrameOutOfRangeError):
            source.read_frame(4)
        with pytest.raises(FrameOutOfRangeError):
            source.read_frame(-1)
        with pytest.raises(FrameOutOfRangeError):
            source.read_frame(1.5)  # type: ignore[arg-type]
    finally:
        source.close()


def test_tiff_single_page_and_float_and_rgb(tmp_path):
    single = tmp_path / "single.tiff"
    tifffile.imwrite(single, np.arange(12, dtype=np.uint16).reshape(3, 4))
    with create_source(single) as source:
        assert source.meta.frame_count == 1
        assert source.meta.bit_depth == 16
        assert source.read_frame(0).raw_gray is not None

    path = tmp_path / "float.tif"
    arr = np.full((2, 12, 16), 0.5, dtype=np.float32)
    tifffile.imwrite(path, arr, photometric="minisblack")
    with create_source(path) as source:
        assert source.meta.bit_depth == 32
        frame = source.read_frame(1)
        assert frame.raw_gray is not None and frame.raw_gray.dtype == np.float32

    rgb_path = tmp_path / "rgb.tif"
    rgb = np.zeros((1, 8, 9, 3), dtype=np.uint8)
    tifffile.imwrite(rgb_path, rgb[0])
    with create_source(rgb_path) as source:
        frame = source.read_frame(0)
        assert frame.raw_gray is None
        assert frame.rgb.shape == (8, 9, 3)


def test_tiff_multichannel_rejected_and_cancel(tmp_path):
    path = tmp_path / "multi.tif"
    arr = np.zeros((2, 2, 10, 10), dtype=np.uint8)
    tifffile.imwrite(path, arr, metadata={"axes": "CZYX"})
    with pytest.raises(UnsupportedVideoError):
        create_source(path)

    stack, _ = _stack(tmp_path, name="cancel.tif")
    with create_source(stack) as source:
        event = __import__("threading").Event()
        event.set()
        with pytest.raises(OperationCancelled):
            list(source.frames(cancel=event))
        with pytest.raises(OperationCancelled):
            source.ensure_index(cancel=event)


def test_corrupt_tiff_raises_video_open_error(tmp_path):
    path = tmp_path / "bad.tif"
    path.write_bytes(b"not a tiff")
    from qtracker.core.errors import VideoOpenError

    with pytest.raises(VideoOpenError):
        create_source(path)


def test_compressed_tiff_stack(tmp_path):
    path = tmp_path / "lzw.tif"
    arr = np.zeros((2, 16, 20), dtype=np.uint16)
    arr[0, 5, 6] = 12345
    tifffile.imwrite(path, arr, photometric="minisblack", compression="lzw")
    with create_source(path) as source:
        assert source.meta.frame_count == 2
        assert int(source.read_frame(0).raw_gray[5, 6]) == 12345


def test_tiff_unsupported_dtype_and_ome_singleton_axes(tmp_path):
    bad = tmp_path / "int16.tif"
    tifffile.imwrite(bad, np.zeros((2, 8, 8), dtype=np.int16), photometric="minisblack")
    with pytest.raises(UnsupportedVideoError):
        create_source(bad)

    ome = tmp_path / "ome.tif"
    arr = np.zeros((3, 1, 1, 10, 12), dtype=np.uint16)
    arr[1, 0, 0, 4, 5] = 5000
    tifffile.imwrite(ome, arr, metadata={"axes": "TCZYX"})
    with create_source(ome) as source:
        assert source.meta.frame_count == 3
        frame = source.read_frame(1)
        assert frame.raw_gray.shape == (10, 12)
        assert int(frame.raw_gray[4, 5]) == 5000


def _synthetic_blobs_16bit() -> np.ndarray:
    h, w = 80, 90
    yy, xx = np.mgrid[0:h, 0:w]
    img = np.full((h, w), 120.0, dtype=np.float64)
    centers = [(25.3, 30.6), (50.7, 60.2)]
    for cy, cx in centers:
        img += 18000.0 * np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * 2.2**2))
    return np.clip(np.rint(img), 0, 65535).astype(np.uint16)


def test_16bit_detection_uses_raw_intensity_and_rmse_not_worse_than_8bit():
    raw16 = _synthetic_blobs_16bit()
    raw8 = (raw16 // 257).astype(np.uint8)
    params = DetectionParams(
        threshold=40,
        min_area=3,
        max_area=300,
        subpixel=True,
        split_enabled=False,
    )
    pipeline = DetectionPipeline(params)
    det16 = pipeline.detect(raw16, 0)
    det8 = pipeline.detect(raw8, 0)
    truth = np.array([[25.3, 30.6], [50.7, 60.2]])
    assert len(det16) == 2 and len(det8) == 2

    def rmse(det):
        pts = np.column_stack([det.ys, det.xs])
        return float(np.sqrt(np.mean((pts - truth) ** 2)))

    assert rmse(det16) <= rmse(det8) + 1e-3
    assert float(np.max(det16.intensities)) > 255.0
    assert float(np.max(det8.intensities)) <= 255.0


def test_16bit_with_roi_and_float():
    from qtracker.core.models import ROI

    raw = _synthetic_blobs_16bit()
    params = DetectionParams(threshold=40, min_area=3, max_area=300, subpixel=True)
    pipeline = DetectionPipeline(params)
    roi_det = pipeline.detect(raw, 0, roi=ROI(10, 10, 80, 60))
    assert len(roi_det) >= 1

    # Ensure float32 input is accepted and localized.
    det_float = pipeline.detect(raw.astype(np.float32), 0)
    assert len(det_float) == 2


def test_16bit_tiff_normalized_gray_reused_by_pipeline(monkeypatch, tmp_path):
    path = tmp_path / "stack_norm.tif"
    arr = np.full((2, 32, 36), 100, dtype=np.uint16)
    arr[0, 10:15, 12:17] = 50000
    tifffile.imwrite(path, arr, photometric="minisblack")
    with create_source(path) as source:
        frame = source.read_frame(0)
        assert frame.normalized_gray is not None
        params = DetectionParams(threshold=40, min_area=3, max_area=300, subpixel=True)
        pipeline = DetectionPipeline(params)
        import qtracker.core.image_utils as image_utils

        real = image_utils.normalize_to_uint8
        calls = []

        def counting(img):
            calls.append(1)
            return real(img)

        monkeypatch.setattr(image_utils, "normalize_to_uint8", counting)
        det = pipeline.detect(frame.analysis_image(), 0, normalized_gray=frame.normalized_gray)
        assert len(det) >= 1
        assert calls == []
