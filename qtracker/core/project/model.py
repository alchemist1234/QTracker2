"""Project domain data containers, source status and source relocation."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from qtracker.core.models import Calibration, FrameRange, ROI, TrackSet, VideoMeta
from qtracker.core.params import AnalysisParams, DisplaySettings


class SourceStatus(Enum):
    OK = "ok"
    RELOCATED = "relocated"
    MISSING = "missing"
    MISMATCH = "mismatch"


@dataclass
class ProjectData:
    source_meta: VideoMeta
    source_path: Path | None = None
    frame_range: FrameRange | None = None
    analysis_roi: ROI | None = None
    export_roi: ROI | None = None
    params: AnalysisParams = field(default_factory=AnalysisParams)
    calibration: Calibration = field(default_factory=Calibration)
    display: DisplaySettings = field(default_factory=DisplaySettings)
    tracks: TrackSet = field(default_factory=TrackSet)
    source_schema: object | None = None


@dataclass
class LoadedProject:
    project_path: Path
    manifest: object  # ProjectManifest
    data: ProjectData
    source_path: Path | None
    source_status: SourceStatus
    source_message: str
    warnings: list[str] = field(default_factory=list)
    ui_state: dict | None = None
    thumbnail_png: bytes | None = None


def source_fingerprint(path: str | Path) -> str:
    """Quick content fingerprint: full SHA-256 for small files, head+tail hash for large."""
    path = Path(path)
    size = path.stat().st_size
    digest = hashlib.sha256()
    limit = 2 * 1024 * 1024
    with open(path, "rb") as file:
        if size <= limit:
            while True:
                chunk = file.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
        else:
            digest.update(size.to_bytes(8, "little", signed=False))
            digest.update(file.read(1024 * 1024))
            file.seek(max(0, size - 1024 * 1024))
            digest.update(file.read(1024 * 1024))
    return "sha256:" + digest.hexdigest()


def _candidate_paths(manifest, project_path: Path) -> list[Path]:
    source = manifest.source
    project_dir = Path(project_path).resolve().parent
    candidates: list[Path] = []
    if source.relative_path:
        rel = Path(source.relative_path)
        candidates.append(rel if rel.is_absolute() else (project_dir / rel))
    if source.absolute_path:
        candidates.append(Path(source.absolute_path))
    return candidates


def _matches_source(path: Path, source) -> bool:
    try:
        if not path.is_file():
            return False
        if path.stat().st_size != source.size_bytes:
            return False
        return source_fingerprint(path) == source.fingerprint
    except OSError:
        return False


def locate_source(
    manifest,
    project_path: str | Path,
    extra_search_dirs: list[str | Path] | None = None,
    *,
    search: bool = True,
) -> tuple[Path | None, SourceStatus, str]:
    """Resolve source video path and classify its status."""
    source = manifest.source
    project_path = Path(project_path)
    project_dir = project_path.resolve().parent

    mismatch_path: Path | None = None
    seen: set[Path] = set()
    for candidate in _candidate_paths(manifest, project_path):
        try:
            key = candidate.resolve()
        except OSError:
            key = candidate
        if key in seen:
            continue
        seen.add(key)
        if _matches_source(candidate, source):
            return candidate.resolve(), SourceStatus.OK, f"源视频正常: {candidate}"
        if candidate.is_file() and mismatch_path is None:
            mismatch_path = candidate

    if search:
        search_dirs: list[Path] = [project_dir]
        for directory in extra_search_dirs or []:
            search_dirs.append(Path(directory))
        filename = source.filename
        for directory in search_dirs:
            if not directory.is_dir():
                continue
            if filename:
                direct = directory / filename
                try:
                    key = direct.resolve()
                except OSError:
                    key = direct
                if key not in seen and direct.exists():
                    seen.add(key)
                    if _matches_source(direct, source):
                        return direct.resolve(), SourceStatus.RELOCATED, f"源视频已重新定位: {direct}"
                    if direct.is_file() and mismatch_path is None:
                        mismatch_path = direct
                # Case-insensitive filename fallback (portable across platforms)
                try:
                    children = list(directory.iterdir())
                except OSError:
                    children = []
                for child in children:
                    if not child.is_file():
                        continue
                    if child.name.casefold() != filename.casefold():
                        continue
                    try:
                        child_key = child.resolve()
                    except OSError:
                        child_key = child
                    if child_key in seen:
                        continue
                    seen.add(child_key)
                    if _matches_source(child, source):
                        return child.resolve(), SourceStatus.RELOCATED, f"源视频已重新定位: {child}"
                    if mismatch_path is None:
                        mismatch_path = child

    if mismatch_path is not None:
        return mismatch_path, SourceStatus.MISMATCH, (
            f"找到同名/原路径文件但内容与项目记录不匹配: {mismatch_path}"
        )
    original = "; ".join(str(p) for p in _candidate_paths(manifest, project_path)) or "(无路径)"
    return None, SourceStatus.MISSING, f"找不到源视频文件: {original}"
