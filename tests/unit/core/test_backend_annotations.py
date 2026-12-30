"""Tests for detection backends and training annotation export."""

from __future__ import annotations

import json
import sys
import types

import numpy as np
import pytest

from qtracker.core.detection import (
    DetectionPipeline,
    OpenCVDetectionBackend,
    create_detection_backend,
)
from qtracker.core.detection.onnx_backend import (
    OnnxDetectionBackend,
    load_onnx_manifest,
)
from qtracker.core.errors import CoreValidationError, ExportError, OperationCancelled
from qtracker.core.io.annotations import AnnotationExportOptions, export_training_annotations
from qtracker.core.models import Calibration, Track, TrackSet
from qtracker.core.params import DetectionParams
from tests.fixtures.video_factory import make_video


class _Task:
    def check_cancelled(self):
        return None

    def report(self, *_args, **_kwargs):
        return None


def test_default_backend_matches_pipeline():
    img = np.zeros((40, 50, 3), dtype=np.uint8)
    img[10:15, 20:25] = 255
    params = DetectionParams(threshold=100, min_area=1, max_area=1000)
    direct = DetectionPipeline(params).detect(img, 0)
    backend = OpenCVDetectionBackend(params)
    result = backend.detect(img, 0)
    assert np.allclose(result.xs, direct.xs) and np.allclose(result.ys, direct.ys)
    assert create_detection_backend(params).name == "opencv"
    with pytest.raises(CoreValidationError):
        create_detection_backend(params, backend="bad")


def test_onnx_requires_model_and_optional_runtime(tmp_path, monkeypatch):
    with pytest.raises(CoreValidationError):
        OnnxDetectionBackend(DetectionParams())
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"model_path": "model.onnx", "license": "MIT"}), encoding="utf-8")
    loaded = load_onnx_manifest(manifest)
    assert loaded.license == "MIT"
    with pytest.raises(CoreValidationError):
        load_onnx_manifest(tmp_path / "missing.json")
    model = tmp_path / "model.onnx"
    model.write_bytes(b"fake")
    fake_ort = types.ModuleType("onnxruntime")

    class _Session:
        def __init__(self, *args, **kwargs):
            pass

        def get_inputs(self):
            return [types.SimpleNamespace(name="input")]

        def run(self, names, feed):
            return [np.zeros((1, 4, 4), dtype=np.float32)]

    fake_ort.InferenceSession = _Session
    fake_ort.get_available_providers = lambda: ["CPUExecutionProvider"]
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)
    backend = OnnxDetectionBackend(
        DetectionParams(min_area=1, max_area=100),
        model_path=str(model),
        manifest_path=str(manifest),
    )
    frame = np.ones((8, 8), dtype=np.uint16)
    det = backend.detect(frame, 0)
    assert len(det) == 0
    backend.close()
    monkeypatch.delitem(sys.modules, "onnxruntime", raising=False)
    with pytest.raises(CoreValidationError):
        OnnxDetectionBackend(DetectionParams(), model_path=str(model))


def test_export_training_annotations(tmp_path):
    video = make_video(tmp_path / "clip.avi", width=64, height=48, frame_count=5, fps=10, pattern="blobs")
    track = Track(1, [0, 1, 2], [10.0, 11.0, 12.0], [15.0, 15.0, 15.0], [1, 1, 0])
    ts = TrackSet.from_tracks([track], next_id=2)
    out = tmp_path / "dataset"
    export_training_annotations(
        _Task(),
        source_path=video,
        track_set=ts,
        options=AnnotationExportOptions(
            output_dir=out,
            calibration=Calibration(px_per_um=2.0),
            include_raw_images=True,
        ),
    )
    payload = json.loads((out / "annotations.json").read_text(encoding="utf-8"))
    assert payload["schema_version"] == 1
    assert len(payload["frames"]) == 3
    assert payload["frames"][0]["observations"][0]["source"] == 1
    assert (out / payload["frames"][0]["image"]).is_file()
    assert payload["source"]["sha256"]
    with pytest.raises(ExportError):
        export_training_annotations(
            _Task(),
            source_path=video,
            track_set=ts,
            options=AnnotationExportOptions(output_dir=out),
        )

    class _CancelTask(_Task):
        def check_cancelled(self):
            raise OperationCancelled("cancel")

    out2 = tmp_path / "cancelled"
    with pytest.raises(OperationCancelled):
        export_training_annotations(
            _CancelTask(),
            source_path=video,
            track_set=ts,
            options=AnnotationExportOptions(output_dir=out2),
        )
    assert not out2.exists()
