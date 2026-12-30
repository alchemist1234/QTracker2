"""Export human-corrected frames/tracks as training annotations."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from qtracker.core.errors import ExportError, OperationCancelled
from qtracker.core.models import Calibration, TrackSet
from qtracker.core.video.source import VideoSource, create_source

SourceFactory = Callable[[str | Path], VideoSource]


@dataclass(frozen=True)
class AnnotationExportOptions:
    output_dir: Path
    track_ids: tuple[int, ...] | None = None
    include_images: bool = True
    include_raw_images: bool = False
    overwrite: bool = False
    calibration: Calibration | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "output_dir", Path(self.output_dir))
        if self.include_raw_images and not self.include_images:
            raise ExportError("include_raw_images 需要同时开启 include_images")
        if self.track_ids is not None:
            object.__setattr__(self, "track_ids", tuple(sorted(int(i) for i in self.track_ids)))


def _check(task) -> None:
    if task is None:
        return
    check = getattr(task, "check_cancelled", None)
    if callable(check):
        check()
        return
    event = getattr(task, "cancel_event", None)
    if event is not None and event.is_set():
        raise OperationCancelled("导出标注已取消")


def _fingerprint(path: Path, *, check=None) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            if check is not None:
                check()
            digest.update(chunk)
    return digest.hexdigest()


def export_training_annotations(
    task,
    *,
    source_path: str | Path,
    track_set: TrackSet,
    options: AnnotationExportOptions,
    source_factory: SourceFactory = create_source,
) -> Path:
    """Export selected tracks/frames to JSON metadata plus optional PNG/TIFF images."""
    if not isinstance(track_set, TrackSet):
        raise ExportError("export_training_annotations 需要 TrackSet")
    if not isinstance(options, AnnotationExportOptions):
        raise ExportError("export_training_annotations 需要 AnnotationExportOptions")
    source_path = Path(source_path)
    target = options.output_dir
    if target.exists() and not options.overwrite:
        raise ExportError(f"输出目录已存在: {target}")
    selected = track_set.subset(options.track_ids) if options.track_ids is not None else track_set
    selected.validate()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temp_dir = Path(tempfile.mkdtemp(prefix=".part-annotations-", dir=str(target.parent)))
    except OSError as exc:
        raise ExportError(f"无法准备标注输出目录: {target.parent} ({exc})") from exc
    source: VideoSource | None = None
    try:
        source = source_factory(source_path)
        meta = source.meta
        total = int(meta.frame_count or 0)
        if total <= 0:
            cancel = getattr(task, "cancel_event", None)
            total = int(source.ensure_index(cancel=cancel if hasattr(cancel, "is_set") else None).frame_count)
        observations_by_frame: dict[int, list[dict[str, Any]]] = {}
        for track in selected:
            for idx, obs_frame in enumerate(track.frames.tolist()):
                if obs_frame < 0 or obs_frame >= total:
                    raise ExportError(f"标注帧号超出视频范围: {obs_frame} >= {total}")
                observations_by_frame.setdefault(int(obs_frame), []).append(
                    {
                        "track_id": int(track.id),
                        "x_px": float(track.xs[idx]),
                        "y_px": float(track.ys[idx]),
                        "source": int(track.sources[idx]),
                    }
                )
        frames_meta: list[dict[str, Any]] = []
        image_dir = temp_dir / "images"
        if options.include_images:
            image_dir.mkdir(parents=True, exist_ok=True)
        frame_indices = sorted(observations_by_frame)
        for pos, frame_index in enumerate(frame_indices):
            _check(task)
            entry: dict[str, Any] = {
                "frame": int(frame_index),
                "observations": observations_by_frame[frame_index],
            }
            if options.include_images:
                frame_obj = source.read_frame(int(frame_index))
                image_name = f"frame_{int(frame_index):06d}.png"
                try:
                    import cv2

                    encoded_ok, encoded = cv2.imencode(".png", cv2.cvtColor(frame_obj.rgb, cv2.COLOR_RGB2BGR))
                    if not encoded_ok:
                        raise ExportError(f"保存标注帧失败: {image_name}")
                    (image_dir / image_name).write_bytes(encoded.tobytes())
                    ok = True
                except Exception as exc:
                    raise ExportError(f"保存标注帧失败: {exc}") from exc
                if not ok:
                    raise ExportError(f"保存标注帧失败: {image_name}")
                entry["image"] = f"images/{image_name}"
                if options.include_raw_images and frame_obj.raw_gray is not None:
                    raw_name = f"frame_{int(frame_index):06d}.tif"
                    try:
                        import tifffile

                        tifffile.imwrite(image_dir / raw_name, frame_obj.raw_gray)
                    except Exception as exc:
                        raise ExportError(f"保存原始位深帧失败: {exc}") from exc
                    entry["raw_image"] = f"images/{raw_name}"
            frames_meta.append(entry)
            report = getattr(task, "report", None)
            if callable(report):
                report((pos + 1) / max(1, len(frame_indices)) * 0.9, "导出训练标注")
        payload = {
            "schema_version": 1,
            "exported_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
            "source": {
                "path": str(source_path),
                "sha256": _fingerprint(source_path, check=lambda: _check(task)),
                "width": meta.width,
                "height": meta.height,
                "frame_count": total,
                "fps_num": meta.fps.numerator,
                "fps_den": meta.fps.denominator,
                "bit_depth": meta.bit_depth,
                "pixel_format": meta.pixel_format,
            },
            "calibration": {
                "px_per_um": options.calibration.px_per_um if options.calibration else None,
            },
            "frames": frames_meta,
        }
        (temp_dir / "annotations.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False),
            encoding="utf-8",
        )
        _check(task)
        if target.exists():
            backup = Path(tempfile.mkdtemp(prefix=".old-annotations-", dir=str(target.parent)))
            backup.rmdir()
            os.replace(target, backup)
            try:
                os.replace(temp_dir, target)
            except OSError:
                os.replace(backup, target)
                raise
            if backup.is_dir():
                shutil.rmtree(backup, ignore_errors=True)
            else:
                backup.unlink(missing_ok=True)
        else:
            os.replace(temp_dir, target)
        report = getattr(task, "report", None)
        if callable(report):
            report(1.0, "导出训练标注完成")
        return target
    except OperationCancelled:
        raise
    except ExportError:
        raise
    except Exception as exc:
        raise ExportError(f"导出训练标注失败: {exc}", cause=exc) from exc
    finally:
        if source is not None:
            source.close()
        if temp_dir.exists():
            shutil.rmtree(temp_dir, ignore_errors=True)
