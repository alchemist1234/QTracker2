"""Particle detection package."""

from qtracker.core.detection.autotune import (
    AutoTuneResult,
    DiagnosticHint,
    ImageProfile,
    SampleBox,
    SemanticAnalysisConfig,
    analyze_image_profile,
    autotune_parameters,
    compile_semantic_to_params,
    diagnose_preview,
    extract_semantic_from_params,
    infer_params_from_samples,
)
from qtracker.core.detection.backend import (
    DetectionBackend,
    OpenCVDetectionBackend,
    create_detection_backend,
)
from qtracker.core.detection.pipeline import DetectionPipeline
from qtracker.core.detection.result import (
    DetectionFrame,
    DetectionPreview,
    empty_detection_frame,
)

__all__ = [
    "DetectionBackend",
    "OpenCVDetectionBackend",
    "create_detection_backend",
    "AutoTuneResult",
    "DetectionFrame",
    "DetectionPipeline",
    "DetectionPreview",
    "DiagnosticHint",
    "ImageProfile",
    "SampleBox",
    "SemanticAnalysisConfig",
    "analyze_image_profile",
    "autotune_parameters",
    "compile_semantic_to_params",
    "diagnose_preview",
    "empty_detection_frame",
    "extract_semantic_from_params",
    "infer_params_from_samples",
]
