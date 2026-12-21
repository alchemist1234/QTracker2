"""In-memory document model wrapping ProjectData (Qt-free)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from qtracker.core.models import TrackSet
from qtracker.core.params import AnalysisParams
from qtracker.core.project.model import ProjectData


class Document:
    """Mutable document with path, dirty flag and revision counters."""

    def __init__(self, data: ProjectData, path: Path | None = None):
        if not isinstance(data, ProjectData):
            raise TypeError("Document 需要 ProjectData")
        self.data: ProjectData = data
        self.path: Path | None = Path(path) if path is not None else None
        self.dirty: bool = False
        self.revision: int = 0
        self.source_missing: bool = False
        self.recovery_project_path: Path | None = None

    def touch(self) -> None:
        self.revision += 1

    def mark_saved(self, path: str | Path) -> None:
        self.path = Path(path)
        self.dirty = False

    @property
    def track_revision(self) -> int:
        return self.data.tracks.revision

    @property
    def tracks(self) -> TrackSet:
        return self.data.tracks

    def effective_analysis_params(self) -> AnalysisParams:
        return self.data.params.model_copy(
            update={
                "roi": self.data.analysis_roi,
                "frame_range": self.data.frame_range,
            }
        )

    def clone_data(self) -> ProjectData:
        return ProjectData(
            source_meta=self.data.source_meta,
            source_path=self.data.source_path,
            frame_range=self.data.frame_range,
            analysis_roi=self.data.analysis_roi,
            export_roi=self.data.export_roi,
            params=self.data.params.model_copy(deep=True),
            calibration=self.data.calibration,
            display=self.data.display.model_copy(deep=True),
            tracks=self.data.tracks.copy(),
            source_schema=self.data.source_schema,
        )

    def snapshot_for_save(self) -> ProjectData:
        return self.clone_data()
