"""Optional ONNX Runtime detection backend (local in-process inference only)."""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from qtracker.core.detection.result import DetectionFrame
from qtracker.core.errors import CoreValidationError
from qtracker.core.image_utils import normalize_to_uint8
from qtracker.core.models import ROI
from qtracker.core.params import DetectionParams

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OnnxModelManifest:
    model_path: str
    input_name: str | None = None
    output_name: str | None = None
    input_width: int = 256
    input_height: int = 256
    threshold: float = 0.5
    model_version: str = ""
    license: str = ""
    sha256: str = ""
    output_layout: str = "mask"

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_path": self.model_path,
            "input_name": self.input_name,
            "output_name": self.output_name,
            "input_width": self.input_width,
            "input_height": self.input_height,
            "threshold": self.threshold,
            "model_version": self.model_version,
            "license": self.license,
            "sha256": self.sha256,
            "output_layout": self.output_layout,
        }


def load_onnx_manifest(path: str | Path) -> OnnxModelManifest:
    manifest_path = Path(path)
    if not manifest_path.is_file():
        raise CoreValidationError(f"模型 manifest 不存在: {manifest_path}")
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise CoreValidationError(f"模型 manifest 无法解析: {manifest_path} ({exc})") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("model_path"), str) or not payload["model_path"]:
        raise CoreValidationError("模型 manifest 缺少合法的 model_path")
    unknown = sorted(set(payload) - set(OnnxModelManifest.__dataclass_fields__))
    if unknown:
        raise CoreValidationError(f"模型 manifest 含未知字段: {unknown}")
    if payload.get("output_layout", "mask") not in ("mask", "detections"):
        raise CoreValidationError("模型 manifest output_layout 仅支持 mask/detections")
    for name in ("input_width", "input_height"):
        value = payload.get(name, 256)
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise CoreValidationError(f"模型 manifest {name} 必须是正整数")
    threshold = payload.get("threshold", 0.5)
    if not isinstance(threshold, (int, float)) or not 0.0 <= float(threshold) <= 1.0:
        raise CoreValidationError("模型 manifest threshold 必须在 [0, 1] 范围内")
    return OnnxModelManifest(**{k: payload[k] for k in OnnxModelManifest.__dataclass_fields__ if k in payload})


class OnnxDetectionBackend:
    """Loads a local .onnx model via optional onnxruntime; requires explicit selection."""

    name = "onnx"
    supports_mask = True
    deterministic = True

    def __init__(
        self,
        params: DetectionParams,
        *,
        model_path: str | None = None,
        manifest_path: str | None = None,
    ):
        if not isinstance(params, DetectionParams):
            raise CoreValidationError("OnnxDetectionBackend 需要 DetectionParams")
        self.params = params.model_copy(deep=True)
        if not model_path and not manifest_path:
            raise CoreValidationError("启用 ONNX 后端需要提供模型文件或 manifest")
        if manifest_path:
            manifest = load_onnx_manifest(manifest_path)
            if not model_path:
                model_path = str(Path(manifest_path).resolve().parent / manifest.model_path)
        else:
            manifest = OnnxModelManifest(model_path=str(model_path))
        self.manifest = manifest
        self.model_path = Path(str(model_path)).resolve()
        if not self.model_path.is_file():
            raise CoreValidationError(f"ONNX 模型文件不存在: {self.model_path}")
        if manifest.sha256:
            hasher = hashlib.sha256()
            with open(self.model_path, "rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    hasher.update(chunk)
            if hasher.hexdigest().lower() != manifest.sha256.lower():
                raise CoreValidationError("ONNX 模型 SHA-256 校验失败")
        try:
            import onnxruntime as ort  # type: ignore[import-not-found]
        except Exception as exc:
            raise CoreValidationError(
                "未安装可选依赖 onnxruntime，无法使用 ONNX 检测后端（pip install onnxruntime 或安装 ml extra）"
            ) from exc
        providers = ["CPUExecutionProvider"]
        try:
            available = set(ort.get_available_providers())
            for name in ("CoreMLExecutionProvider", "DmlExecutionProvider", "CUDAExecutionProvider"):
                if name in available:
                    providers.insert(0, name)
                    break
        except Exception as exc:
            logger.warning("ONNX provider 探测失败，回退 CPU: %s", exc)
        self._session = ort.InferenceSession(str(self.model_path), providers=providers)
        logger.debug(
            "ONNX 后端使用 providers=%s",
            self._session.get_providers() if hasattr(self._session, "get_providers") else providers,
        )

    def detect(self, image: np.ndarray, frame_index: int, *, roi: ROI | None = None) -> DetectionFrame:
        gray, raw = normalize_to_uint8(image)
        if roi is not None:
            h, w = gray.shape[:2]
            if roi.x < 0 or roi.y < 0 or roi.x1 > w or roi.y1 > h:
                raise CoreValidationError(f"ROI {roi.to_list()} 超出图像尺寸 {w}x{h}")
            crop_gray = gray[roi.y : roi.y1, roi.x : roi.x1]
            crop_raw = raw[roi.y : roi.y1, roi.x : roi.x1]
            origin_x, origin_y = roi.x, roi.y
        else:
            crop_gray, crop_raw = gray, raw
            origin_x = origin_y = 0
        import cv2

        resized = cv2.resize(
            crop_gray,
            (int(self.manifest.input_width), int(self.manifest.input_height)),
            interpolation=cv2.INTER_AREA,
        )
        tensor = (resized.astype(np.float32) / 255.0)[None, None, :, :]
        input_name = self.manifest.input_name or self._session.get_inputs()[0].name
        outputs = self._session.run(
            [self.manifest.output_name] if self.manifest.output_name else None,
            {input_name: tensor},
        )
        output = np.asarray(outputs[0])
        h, w = crop_gray.shape[:2]
        xs: list[float] = []
        ys: list[float] = []
        areas: list[float] = []
        intensities: list[float] = []
        scores: list[float] = []
        layout = self.manifest.output_layout
        squeezed = output
        while squeezed.ndim > 2 and squeezed.shape[0] == 1:
            squeezed = squeezed[0]
        if layout == "mask" and squeezed.size > 0:
            mask = (squeezed >= float(self.manifest.threshold)).astype(np.uint8)
            if mask.ndim != 2:
                mask = np.squeeze(mask)
            if mask.ndim != 2:
                raise CoreValidationError(f"ONNX mask 输出无法解释为单通道 2D 掩码: shape={output.shape}")
            if mask.shape != (h, w):
                mask = np.asarray(
                    cv2.resize(mask, (w, h), interpolation=cv2.INTER_NEAREST),
                    dtype=np.uint8,
                )
            num, _labels, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
            for label in range(1, num):
                area = float(stats[label, cv2.CC_STAT_AREA])
                if area < self.params.min_area or area > self.params.max_area:
                    continue
                x, y = centroids[label]
                y0 = max(0, min(h - 1, int(y)))
                x0 = max(0, min(w - 1, int(x)))
                xs.append(float(x) + origin_x)
                ys.append(float(y) + origin_y)
                areas.append(area)
                intensities.append(float(crop_raw[y0, x0]))
        elif layout == "detections" and squeezed.ndim == 2 and squeezed.shape[-1] >= 3:
            for row in squeezed:
                score = float(row[4]) if squeezed.shape[-1] > 4 else 1.0
                if score < float(self.manifest.threshold):
                    continue
                x = float(row[0]) * (w / max(1, self.manifest.input_width)) + origin_x
                y = float(row[1]) * (h / max(1, self.manifest.input_height)) + origin_y
                if squeezed.shape[-1] >= 4:
                    scale_x = w / max(1, self.manifest.input_width)
                    scale_y = h / max(1, self.manifest.input_height)
                    bw = float(abs(row[2])) * scale_x
                    bh = float(abs(row[3])) * scale_y
                    area = bw * bh
                    if area < self.params.min_area or area > self.params.max_area:
                        continue
                else:
                    area = 0.0
                xs.append(x)
                ys.append(y)
                areas.append(area)
                y0 = min(h - 1, max(0, int(y - origin_y)))
                x0 = min(w - 1, max(0, int(x - origin_x)))
                intensities.append(float(crop_raw[y0, x0]))
                scores.append(score)
        else:
            raise CoreValidationError(f"ONNX 输出与 manifest output_layout={layout!r} 不匹配: shape={output.shape}")
        values = np.asarray(intensities, dtype=np.float64)
        confidences = None
        if values.size:
            if scores and max(scores) > 0:
                confidences = np.clip(np.asarray(scores, dtype=np.float32), 0.0, 1.0)
            else:
                bg = float(np.median(crop_raw))
                span = max(float(np.percentile(crop_raw, 99.0) - np.percentile(crop_raw, 1.0)), 1e-6)
                confidences = np.clip(np.abs(values - bg) / span, 0.0, 1.0).astype(np.float32)
        return DetectionFrame(
            frame=int(frame_index),
            xs=np.asarray(xs, dtype=np.float32),
            ys=np.asarray(ys, dtype=np.float32),
            areas=np.asarray(areas, dtype=np.float32),
            intensities=np.asarray(intensities, dtype=np.float32),
            confidences=confidences,
        )

    def preview(self, image, frame_index, *, roi=None):
        from qtracker.core.detection.result import DetectionPreview

        detection = self.detect(image, frame_index, roi=roi)
        return DetectionPreview(
            frame=frame_index,
            detections=detection,
            mask=None,
            roi=roi,
            elapsed_ms=0.0,
            counts={},
        )

    def close(self) -> None:
        self._session = None
