"""Read/write .qtrk project files with validation and atomic replacement."""

from __future__ import annotations

import io
import hashlib
import json
import os
import re
import logging
import tempfile
import time
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import numpy as np
from pydantic import ValidationError

from qtracker.core.errors import (
    CoreValidationError,
    ProjectCorruptError,
    ProjectError,
    ProjectVersionError,
)
from qtracker.core.models import (
    Calibration,
    FrameRange,
    ROI,
    TrackSet,
    VideoMeta,
)
from qtracker.core.project.model import (
    LoadedProject,
    ProjectData,
    SourceStatus,
    locate_source as _locate_source,
    source_fingerprint,
)
from qtracker.core.project.schema import (
    CURRENT_PROJECT_SCHEMA_VERSION,
    ProjectManifest,
    SourceSchema,
    TracksManifest,
    VideoMetaSchema,
)

PROJECT_FILE_JSON = "project.json"
PROJECT_FILE_TRACKS = "tracks.npz"
PROJECT_FILE_THUMBNAIL = "thumbnail.png"
EMPTY_FINGERPRINT = "sha256:" + "0" * 64
logger = logging.getLogger(__name__)
MIGRATIONS: dict[int, Callable[[dict], dict]] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _read_existing_created_at(target: Path) -> str | None:
    try:
        with zipfile.ZipFile(target) as archive:
            raw = json.loads(archive.read(PROJECT_FILE_JSON).decode("utf-8"))
            created = raw.get("created_at")
            if isinstance(created, str) and created:
                return created
    except Exception:
        return None
    return None


def _read_existing_source(target: Path) -> SourceSchema | None:
    """Read the previous manifest source block (best effort) to preserve metadata."""
    try:
        with zipfile.ZipFile(target) as archive:
            raw = json.loads(archive.read(PROJECT_FILE_JSON).decode("utf-8"))
        source = raw.get("source") if isinstance(raw, dict) else None
        if isinstance(source, dict):
            return SourceSchema.model_validate(source)
    except Exception:
        return None
    return None


def _source_to_schema(data: ProjectData, target_path: Path) -> SourceSchema:
    source_path = Path(data.source_path) if data.source_path is not None else None
    previous = None
    stored = getattr(data, "source_schema", None)
    if isinstance(stored, SourceSchema):
        previous = stored
    elif isinstance(stored, dict):
        try:
            previous = SourceSchema.model_validate(stored)
        except Exception:
            previous = None
    if previous is None:
        previous = _read_existing_source(target_path)
    filename = ""
    relative_path = None
    absolute_path = None
    size_bytes = 0
    fingerprint = EMPTY_FINGERPRINT

    if source_path is None:
        # Read-only/missing source: preserve the original manifest locator/fingerprint.
        if previous is not None:
            filename = previous.filename
            relative_path = previous.relative_path
            absolute_path = previous.absolute_path
            size_bytes = int(previous.size_bytes)
            fingerprint = previous.fingerprint or EMPTY_FINGERPRINT
    else:
        filename = source_path.name
        absolute_path = os.path.abspath(str(source_path))
        try:
            project_dir = target_path.resolve().parent
            relative_path = os.path.relpath(os.path.abspath(str(source_path)), str(project_dir))
        except ValueError:
            relative_path = None
        if source_path.is_file():
            try:
                size_bytes = source_path.stat().st_size
                fingerprint = source_fingerprint(source_path)
            except OSError:
                # Keep previously recorded fingerprint when the source temporarily cannot be read.
                if previous is not None and (
                    previous.absolute_path == absolute_path or previous.filename == filename
                ):
                    size_bytes = int(previous.size_bytes)
                    fingerprint = previous.fingerprint or EMPTY_FINGERPRINT
                else:
                    size_bytes = 0
                    fingerprint = EMPTY_FINGERPRINT
        elif previous is not None and (
            previous.absolute_path == absolute_path or previous.filename == filename
        ):
            # Source temporarily missing/moved: preserve locator/fingerprint from previous save.
            filename = previous.filename or filename
            relative_path = previous.relative_path if previous.relative_path is not None else relative_path
            absolute_path = previous.absolute_path or absolute_path
            size_bytes = int(previous.size_bytes)
            fingerprint = previous.fingerprint or EMPTY_FINGERPRINT

    return SourceSchema(
        filename=filename,
        relative_path=relative_path,
        absolute_path=absolute_path,
        size_bytes=size_bytes,
        fingerprint=fingerprint,
        meta=VideoMetaSchema.from_meta(data.source_meta),
        frame_count_exact=data.source_meta.frame_count is not None,
        frame_times_s=None,
    )


def _build_manifest(
    target_path: Path,
    data: ProjectData,
    app_version: str,
    ui_state: dict | None,
) -> ProjectManifest:
    if not isinstance(data, ProjectData):
        raise CoreValidationError("save_project 需要 ProjectData")
    data.tracks.validate()
    synced_params = data.params.model_copy(
        update={"roi": data.analysis_roi, "frame_range": data.frame_range}
    )
    synced_params.validate_for_meta(data.source_meta)
    if data.analysis_roi is not None:
        if data.analysis_roi.x1 > data.source_meta.width or data.analysis_roi.y1 > data.source_meta.height:
            raise CoreValidationError("analysis_roi 超出视频画面")
    if data.export_roi is not None:
        if data.export_roi.x1 > data.source_meta.width or data.export_roi.y1 > data.source_meta.height:
            raise CoreValidationError("export_roi 超出视频画面")

    created_at = _read_existing_created_at(target_path) or _now_iso()
    manifest = ProjectManifest(
        schema_version=CURRENT_PROJECT_SCHEMA_VERSION,
        app_version=app_version,
        created_at=created_at,
        updated_at=_now_iso(),
        source=_source_to_schema(data, target_path),
        frame_range=(data.frame_range.start, data.frame_range.end) if data.frame_range else None,
        analysis_roi=tuple(data.analysis_roi.to_list()) if data.analysis_roi else None,
        export_roi=tuple(data.export_roi.to_list()) if data.export_roi else None,
        analysis=synced_params,
        calibration=data.calibration,
        display=data.display,
        tracks=TracksManifest(
            track_count=len(data.tracks),
            observation_count=data.tracks.all_observation_count(),
            next_id=data.tracks.next_id,
            arrays=["offsets", "track_ids", "frames", "xs", "ys", "sources", "next_id"],
            encoding="csr-v1",
        ),
        ui=ui_state,
    )
    return manifest


def save_project(
    path: str | Path,
    data: ProjectData,
    *,
    app_version: str,
    thumbnail_png: bytes | None = None,
    ui_state: dict | None = None,
) -> None:
    """Save project atomically. Existing target is untouched on failure."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    manifest = _build_manifest(target, data, app_version, ui_state)
    if thumbnail_png is not None and not isinstance(thumbnail_png, (bytes, bytearray)):
        raise CoreValidationError("thumbnail_png 必须是 bytes 或 None")

    json_bytes = manifest.model_dump_json(indent=2).encode("utf-8")
    npz_buffer = io.BytesIO()
    np.savez(npz_buffer, **data.tracks.to_csr())
    npz_bytes = npz_buffer.getvalue()

    temp_path: Path | None = None
    tmp_file = None
    try:
        tmp_file = tempfile.NamedTemporaryFile(
            dir=str(target.parent), prefix=".qtrk-tmp-", delete=False
        )
        temp_path = Path(tmp_file.name)
        with zipfile.ZipFile(tmp_file, "w") as archive:
            archive.writestr(
                zipfile.ZipInfo(PROJECT_FILE_JSON),
                json_bytes,
                compress_type=zipfile.ZIP_DEFLATED,
            )
            info = zipfile.ZipInfo(PROJECT_FILE_TRACKS)
            info.compress_type = zipfile.ZIP_STORED
            archive.writestr(info, npz_bytes)
            if thumbnail_png is not None:
                archive.writestr(
                    PROJECT_FILE_THUMBNAIL, bytes(thumbnail_png), compress_type=zipfile.ZIP_DEFLATED
                )
        tmp_file.flush()
        os.fsync(tmp_file.fileno())
        tmp_file.close()
        tmp_file = None
        os.replace(temp_path, target)
        temp_path = None
    finally:
        if tmp_file is not None:
            try:
                tmp_file.close()
            except Exception:
                pass
        if temp_path is not None and temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass


def migrate_json_schema(
    data: dict,
    migrations: dict[int, Callable[[dict], dict]] | None = None,
    *,
    target_version: int = CURRENT_PROJECT_SCHEMA_VERSION,
) -> dict:
    """Apply sequential schema migrations to a JSON-serializable dict."""
    if not isinstance(data, dict):
        raise ProjectError("待迁移的数据必须是 JSON 对象")
    migrations = migrations or {}
    version = data.get("schema_version", 1)
    if not isinstance(version, int) or version < 1:
        raise ProjectVersionError(f"无效的 schema_version: {version!r}")
    if version > target_version:
        raise ProjectVersionError(
            f"项目由更新版本创建（schema_version={version}，当前支持 {target_version}）"
        )
    current = dict(data)
    while version < target_version:
        migration = migrations.get(version)
        if migration is None:
            raise ProjectVersionError(f"缺少从 schema_version={version} 升级的迁移函数")
        current = migration(current)
        new_version = current.get("schema_version")
        if not isinstance(new_version, int) or new_version <= version:
            raise ProjectVersionError(f"schema 迁移 {version} 未提升 schema_version")
        version = new_version
    return current


def _load_manifest(raw_bytes: bytes) -> ProjectManifest:
    try:
        raw = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise ProjectCorruptError(f"项目清单 project.json 解析失败: {exc}", cause=exc) from exc
    if not isinstance(raw, dict):
        raise ProjectCorruptError("项目清单 project.json 必须是 JSON 对象")
    version = raw.get("schema_version")
    if not isinstance(version, int) or version < 1:
        raise ProjectCorruptError(f"项目清单缺少或包含无效的 schema_version: {version!r}")
    if version > CURRENT_PROJECT_SCHEMA_VERSION:
        raise ProjectVersionError(
            f"项目由更新版本创建（schema_version={version}，当前支持 {CURRENT_PROJECT_SCHEMA_VERSION}）"
        )
    if version < CURRENT_PROJECT_SCHEMA_VERSION:
        raw = migrate_json_schema(raw, MIGRATIONS, target_version=CURRENT_PROJECT_SCHEMA_VERSION)
    try:
        manifest = ProjectManifest.model_validate(raw)
    except ValidationError as exc:
        raise ProjectCorruptError(f"项目清单字段校验失败: {exc}", cause=exc) from exc
    # Validate calibration dataclass constraints explicitly (Pydantic dataclass support varies)
    try:
        calibration = manifest.calibration
        if isinstance(calibration, Calibration):
            Calibration(
                px_per_um=calibration.px_per_um,
                fps_override=calibration.fps_override,
                note=calibration.note,
            )
        else:
            Calibration(**dict(calibration))
    except Exception as exc:
        raise ProjectCorruptError(f"项目校准信息无效: {exc}", cause=exc) from exc
    return manifest


def _load_tracks(npz_bytes: bytes) -> TrackSet:
    try:
        with np.load(io.BytesIO(npz_bytes), allow_pickle=False) as npz:
            required = ["offsets", "track_ids", "frames", "xs", "ys", "sources"]
            missing = [key for key in required if key not in npz.files]
            if missing:
                raise ProjectCorruptError(f"tracks.npz 缺少数组: {', '.join(missing)}")
            arrays = {key: np.array(npz[key], copy=True) for key in npz.files}
        return TrackSet.from_csr(arrays)
    except ProjectCorruptError:
        raise
    except Exception as exc:
        raise ProjectCorruptError(f"轨迹数据校验失败: {exc}", cause=exc) from exc


def _parse_roi(value, meta: VideoMeta) -> ROI | None:
    if value is None:
        return None
    try:
        roi = ROI(int(value[0]), int(value[1]), int(value[2]), int(value[3]))
    except Exception as exc:
        raise ProjectCorruptError(f"项目 ROI 无效: {value!r} ({exc})", cause=exc) from exc
    if roi.x1 > meta.width or roi.y1 > meta.height:
        raise ProjectCorruptError(
            f"项目 ROI {roi.to_list()} 超出视频画面 {meta.width}x{meta.height}"
        )
    return roi


def _sanitize_ui(ui: Any) -> tuple[dict | None, list[str]]:
    warnings: list[str] = []
    if ui is None:
        return None, warnings
    if not isinstance(ui, dict):
        return None, ["项目 ui 字段不是对象，已忽略"]
    result: dict[str, Any] = {}
    if "current_frame" in ui:
        value = ui["current_frame"]
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            result["current_frame"] = value
        else:
            warnings.append("项目 ui.current_frame 无效，已忽略")
    if "selection" in ui:
        value = ui["selection"]
        if isinstance(value, list) and all(
            isinstance(item, int) and not isinstance(item, bool) and item >= 1 for item in value
        ):
            result["selection"] = value
        else:
            warnings.append("项目 ui.selection 无效，已忽略")
    return (result or None), warnings


def load_project(
    path: str | Path,
    *,
    extra_search_dirs: list[str | Path] | None = None,
    locate_source: bool = True,
) -> LoadedProject:
    """Load and validate a .qtrk project. Source may be missing (read-only data)."""
    project_path = Path(path)
    if not project_path.is_file():
        raise ProjectError(f"项目文件不存在: {project_path}")

    try:
        archive = zipfile.ZipFile(project_path, "r")
    except (zipfile.BadZipFile, OSError) as exc:
        raise ProjectCorruptError(f"项目文件损坏或不是有效的 .qtrk: {project_path} ({exc})", cause=exc) from exc

    with archive:
        names = set(archive.namelist())
        if PROJECT_FILE_JSON not in names:
            raise ProjectCorruptError("项目文件缺少 project.json")
        if PROJECT_FILE_TRACKS not in names:
            raise ProjectCorruptError("项目文件缺少 tracks.npz")
        try:
            manifest_bytes = archive.read(PROJECT_FILE_JSON)
        except Exception as exc:
            raise ProjectCorruptError(f"读取 project.json 失败: {exc}", cause=exc) from exc
        try:
            tracks_bytes = archive.read(PROJECT_FILE_TRACKS)
        except Exception as exc:
            raise ProjectCorruptError(f"读取 tracks.npz 失败: {exc}", cause=exc) from exc
        thumbnail = None
        if PROJECT_FILE_THUMBNAIL in names:
            try:
                thumbnail = archive.read(PROJECT_FILE_THUMBNAIL)
            except Exception:
                thumbnail = None

    manifest = _load_manifest(manifest_bytes)
    tracks = _load_tracks(tracks_bytes)

    source_path, source_status, source_message = _locate_source(
        manifest, project_path, extra_search_dirs, search=locate_source
    )
    warnings: list[str] = []

    meta = manifest.source.meta.to_meta()
    frame_range = None
    if manifest.frame_range is not None:
        start, end = manifest.frame_range
        try:
            frame_range = FrameRange(start, end)
        except CoreValidationError as exc:
            raise ProjectCorruptError(f"项目帧范围无效: {exc}", cause=exc) from exc
        if meta.frame_count is not None and frame_range.end > meta.frame_count:
            raise ProjectCorruptError(
                f"项目帧范围超出视频总帧数: {frame_range.end} > {meta.frame_count}"
            )
    analysis_roi = _parse_roi(manifest.analysis_roi, meta)
    export_roi = _parse_roi(manifest.export_roi, meta)

    params = manifest.analysis.model_copy(
        update={"roi": analysis_roi, "frame_range": frame_range}
    )
    try:
        params.validate_for_meta(meta)
    except CoreValidationError as exc:
        raise ProjectCorruptError(f"项目分析参数与视频不匹配: {exc}", cause=exc) from exc

    calibration = manifest.calibration
    if not isinstance(calibration, Calibration):
        calibration = Calibration(**dict(calibration))

    data = ProjectData(
        source_meta=meta,
        source_path=(
            source_path
            if source_status in (SourceStatus.OK, SourceStatus.RELOCATED)
            else None
        ),
        frame_range=frame_range,
        analysis_roi=analysis_roi,
        export_roi=export_roi,
        params=params,
        calibration=calibration,
        display=manifest.display,
        tracks=tracks,
        source_schema=manifest.source,
    )

    ui_state, ui_warnings = _sanitize_ui(manifest.ui)
    warnings.extend(ui_warnings)

    return LoadedProject(
        project_path=project_path,
        manifest=manifest,
        data=data,
        source_path=source_path,
        source_status=source_status,
        source_message=source_message,
        warnings=warnings,
        ui_state=ui_state,
        thumbnail_png=thumbnail,
    )


def autosave_path(
    autosave_dir: str | Path,
    project_path: str | Path | None = None,
    *,
    session_id: str | None = None,
) -> Path:
    """Deterministic recovery file path for a saved project or untitled session."""
    directory = Path(autosave_dir)
    if project_path is not None:
        absolute = os.path.abspath(str(project_path))
        key = hashlib.sha1(absolute.encode("utf-8")).hexdigest()[:16]
        return directory / f"{key}.qtrk"
    if not session_id:
        session_id = f"{int(time.time())}-{os.getpid()}"
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", str(session_id))
    return directory / f"untitled-{safe}.qtrk"


def write_autosave(
    autosave_dir: str | Path,
    data: ProjectData,
    *,
    app_version: str,
    project_path: str | Path | None = None,
    session_id: str | None = None,
    thumbnail_png: bytes | None = None,
    ui_state: dict | None = None,
) -> Path:
    target = autosave_path(autosave_dir, project_path, session_id=session_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    autosave_ui = dict(ui_state or {})
    if project_path is not None:
        autosave_ui["project_path"] = os.path.abspath(str(project_path))
    save_project(
        target,
        data,
        app_version=app_version,
        thumbnail_png=thumbnail_png,
        ui_state=autosave_ui,
    )
    return target


@dataclass(frozen=True)
class AutosaveInfo:
    path: Path
    updated_at: str
    source_filename: str
    source_path: str | None
    app_version: str
    project_path: str | None = None


def scan_autosaves(autosave_dir: str | Path) -> list[AutosaveInfo]:
    """List readable autosave .qtrk files with manifest metadata (newest first)."""
    directory = Path(autosave_dir)
    if not directory.is_dir():
        return []
    results: list[AutosaveInfo] = []
    for path in sorted(directory.glob("*.qtrk")):
        try:
            with zipfile.ZipFile(path) as archive:
                raw = json.loads(archive.read(PROJECT_FILE_JSON).decode("utf-8"))
            source = raw.get("source", {}) if isinstance(raw, dict) else {}
            ui = raw.get("ui", {}) if isinstance(raw, dict) else {}
            project_path = ui.get("project_path") if isinstance(ui, dict) else None
            results.append(
                AutosaveInfo(
                    path=path,
                    updated_at=str(raw.get("updated_at", "")) if isinstance(raw, dict) else "",
                    source_filename=str(source.get("filename", "")) if isinstance(source, dict) else "",
                    source_path=source.get("absolute_path") if isinstance(source, dict) else None,
                    app_version=str(raw.get("app_version", "")) if isinstance(raw, dict) else "",
                    project_path=str(project_path) if isinstance(project_path, str) and project_path else None,
                )
            )
        except Exception as exc:
            logger.warning("跳过无法读取的自动保存文件: %s (%s)", path, exc)
    results.sort(key=lambda info: info.updated_at, reverse=True)
    return results


def remove_autosave(path: str | Path) -> bool:
    target = Path(path)
    try:
        if target.is_file():
            target.unlink()
            return True
    except OSError as exc:
        logger.warning("无法删除自动保存文件: %s (%s)", path, exc)
    return False
