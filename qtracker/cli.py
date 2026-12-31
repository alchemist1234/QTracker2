"""Command-line interface: analyze videos and export metrics data without Qt."""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import multiprocessing
import os
import re
import signal
import sys
import threading
import time
from fractions import Fraction
from pathlib import Path

from qtracker import __version__
from qtracker.build_info import bundled_resource_root
from qtracker.core.errors import (
    CoreValidationError,
    DecodeError,
    ExportError,
    OperationCancelled,
    QTrackerError,
    UnsupportedVideoError,
    VideoOpenError,
)
from qtracker.core.io import DataExportFormat, DataExportOptions, export_metrics_data
from qtracker.core.models import ROI, Calibration, FrameRange, VideoMeta
from qtracker.core.params import AnalysisParams, DisplaySettings
from qtracker.core.project import ProjectData, load_project, save_project
from qtracker.core.timebase import TimeBase
from qtracker.core.util import split_indexes_text
from qtracker.core.video.source import create_source
from qtracker.engine.analysis_runner import run_analysis

BUNDLED_PRESETS = bundled_resource_root() / "presets"

EXIT_OK = 0
EXIT_ARGS = 2
EXIT_VIDEO = 3
EXIT_TASK = 4
EXIT_CANCELLED = 130


class CliArgumentError(Exception):
    pass


class CliTask:
    def __init__(self, *, quiet: bool = False):
        self.cancel_event = threading.Event()
        self.quiet = quiet
        self._last_emit = 0.0

    def check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise OperationCancelled("操作已取消")

    def report(self, progress: float | None, message: str = "") -> None:
        if self.quiet:
            return
        now = time.monotonic()
        if progress is not None and (now - self._last_emit >= 0.2 or progress >= 1.0):
            self._last_emit = now
            sys.stderr.write(f"[{int(max(0.0, min(1.0, progress)) * 100):3d}%] {message}\n")
            sys.stderr.flush()


def _preset_dirs() -> list[Path]:
    dirs = [BUNDLED_PRESETS]
    seen = {BUNDLED_PRESETS}

    def add(path: Path) -> None:
        if path not in seen:
            seen.add(path)
            dirs.append(path)

    for env_name in ("LOCALAPPDATA", "APPDATA"):
        value = os.environ.get(env_name)
        if value:
            add(Path(value) / "QTracker" / "QTracker" / "presets")
            add(Path(value) / "QTracker" / "presets")
    home = Path.home()
    if sys.platform == "darwin":
        config = home / "Library" / "Preferences"
    else:
        config = Path(os.environ.get("XDG_CONFIG_HOME") or (home / ".config"))
    add(config / "QTracker" / "QTracker" / "presets")
    add(config / "QTracker" / "presets")
    return dirs


def resolve_preset(spec: str | None):
    from qtracker.core.config import load_preset

    if spec is None or spec == "default":
        return load_preset(BUNDLED_PRESETS / "default.json")
    path = Path(spec)
    if path.is_file():
        return load_preset(path)
    for directory in _preset_dirs():
        for suffix in (".qpreset", ".json"):
            candidate = directory / f"{spec}{suffix}"
            if candidate.is_file():
                return load_preset(candidate)
    raise CliArgumentError(f"预设不存在: {spec}")


def _parse_roi(text: str) -> ROI:
    parts = [p.strip() for p in text.split(",")]
    if len(parts) != 4:
        raise CliArgumentError("ROI 格式应为 x,y,w,h")
    try:
        values = [float(p) for p in parts]
        if not all(math.isfinite(value) for value in values):
            raise ValueError("非有限数值")
        x, y, w, h = (int(value) for value in values)
    except (ValueError, OverflowError) as exc:
        raise CliArgumentError(f"ROI 数值无效: {text}") from exc
    try:
        return ROI(x, y, w, h)
    except QTrackerError as exc:
        raise CliArgumentError(str(exc)) from exc


def _parse_frames(text: str, total: int) -> FrameRange:
    cleaned = text.replace(":", "-")
    if "-" in cleaned:
        left, right = cleaned.split("-", 1)
    else:
        left = right = cleaned
    try:
        start = int(left)
        end = int(right)
    except ValueError as exc:
        raise CliArgumentError(f"帧范围格式应为 start-end（1-based 闭区间）: {text}") from exc
    if start < 1 or end < start:
        raise CliArgumentError(f"帧范围无效: {text}")
    if total and end > total:
        raise CliArgumentError(f"帧范围超出视频总帧数 {total}: {text}")
    return FrameRange(start - 1, end)


def _format_from_path(path: Path, explicit: str | None) -> DataExportFormat:
    if explicit:
        try:
            return DataExportFormat(explicit.lower())
        except ValueError as exc:
            raise CliArgumentError(f"不支持的数据格式: {explicit}") from exc
    suffix = path.suffix.lower()
    mapping = {".csv": DataExportFormat.CSV, ".json": DataExportFormat.JSON, ".xlsx": DataExportFormat.XLSX}
    if suffix in mapping:
        return mapping[suffix]
    raise CliArgumentError(f"无法从输出路径推断格式（支持 .csv/.json/.xlsx）: {path}")


def _source_meta(video: Path) -> VideoMeta:
    from qtracker.engine.source_factory import ensure_frame_count

    source = create_source(video)
    try:
        total = ensure_frame_count(source)
        meta = source.meta
        return VideoMeta(
            width=meta.width,
            height=meta.height,
            fps=meta.fps,
            frame_count=total,
            rotation=meta.rotation,
            duration_s=meta.duration_s,
            codec=meta.codec,
            pixel_format=meta.pixel_format,
            is_vfr=meta.is_vfr,
            bit_depth=meta.bit_depth,
        )
    finally:
        source.close()


def _install_sigint(task: CliTask):
    interrupted = {"flag": False}
    old = None

    def handler(signum, frame):
        interrupted["flag"] = True
        task.cancel_event.set()

    try:
        old = signal.getsignal(signal.SIGINT)
        signal.signal(signal.SIGINT, handler)
    except Exception:
        old = None
    return interrupted, old


def _restore_sigint(old) -> None:
    if old is not None:
        with contextlib.suppress(Exception):
            signal.signal(signal.SIGINT, old)


def cmd_analyze(args) -> int:
    video = Path(args.video)
    if not video.is_file():
        raise VideoOpenError(f"视频文件不存在: {video}")
    preset = resolve_preset(args.preset)
    params: AnalysisParams = preset.analysis.model_copy(deep=True)
    updates = {}
    if args.roi:
        updates["roi"] = _parse_roi(args.roi)
    if args.scale is not None and (not math.isfinite(args.scale) or args.scale <= 0):
        raise CliArgumentError("--scale 必须为大于 0 的有限数值")
    if args.fps is not None and (not math.isfinite(args.fps) or args.fps <= 0):
        raise CliArgumentError("--fps 必须为大于 0 的有限数值")
    meta = _source_meta(video)
    if args.frames:
        updates["frame_range"] = _parse_frames(args.frames, meta.frame_count or 0)
    if updates:
        params = params.model_copy(update=updates)
    try:
        params.validate_for_meta(meta)
    except QTrackerError as exc:
        raise CliArgumentError(str(exc)) from exc
    calibration = Calibration(
        px_per_um=float(args.scale) if args.scale is not None else None,
        fps_override=Fraction(str(args.fps)).limit_denominator(1_000_000) if args.fps is not None else None,
    )
    timebase = TimeBase(meta, fps_override=calibration.fps_override)
    task = CliTask(quiet=args.quiet)
    interrupted, old_handler = _install_sigint(task)
    try:
        tracks = run_analysis(
            task,
            source_path=video,
            params=params,
            workers=getattr(args, "_workers", None),
            execution=getattr(args, "execution", "auto"),
        )
        if interrupted["flag"] or task.cancel_event.is_set():
            raise OperationCancelled("操作已取消")
        if args.out:
            out_path = Path(args.out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            fmt = _format_from_path(out_path, None)
            options = DataExportOptions(
                output_path=out_path,
                fmt=fmt,
                track_ids=None,
                include_summary=True,
                frame_range=params.frame_range,
            )
            export_metrics_data(
                task,
                track_set=tracks,
                timebase=timebase,
                calibration=calibration,
                options=options,
            )
        if args.project:
            project_path = Path(args.project)
            display = preset.display.model_copy(deep=True) if preset.display is not None else DisplaySettings()
            data = ProjectData(
                source_meta=meta,
                source_path=video.resolve(),
                frame_range=params.frame_range,
                analysis_roi=params.roi,
                export_roi=None,
                params=params.model_copy(update={"roi": params.roi, "frame_range": params.frame_range}),
                calibration=calibration,
                display=display,
                tracks=tracks,
            )
            save_project(project_path, data, app_version=__version__)
        if not args.out and not args.project and not args.quiet:
            print(
                json.dumps(
                    {
                        "tracks": len(tracks),
                        "observations": tracks.all_observation_count(),
                        "track_ids": tracks.ids(),
                    },
                    ensure_ascii=False,
                )
            )
        return EXIT_OK
    finally:
        _restore_sigint(old_handler)


def cmd_export_data(args) -> int:
    project_path = Path(args.project)
    if not project_path.is_file():
        raise CliArgumentError(f"项目文件不存在: {project_path}")
    if not args.out:
        raise CliArgumentError("需要 --out 参数")
    out_path = Path(args.out)
    fmt = _format_from_path(out_path, args.format)
    loaded = load_project(project_path, locate_source=False)
    calibration = loaded.data.calibration
    meta = loaded.data.source_meta
    if meta.fps > 0 or calibration.fps_override is not None:
        timebase = TimeBase(meta, fps_override=calibration.fps_override)
    else:
        timebase = TimeBase(meta, fps_override=Fraction(1, 1))
    track_ids = None
    if args.tracks:
        parsed = split_indexes_text(args.tracks)
        if not parsed:
            raise CliArgumentError(f"无法解析 --tracks: {args.tracks}")
        track_ids = tuple(sorted(parsed))
    frame_range = None
    if getattr(args, "frames", None):
        frame_range = _parse_frames(args.frames, int(meta.frame_count or 0))
    elif not getattr(args, "all_frames", False):
        frame_range = loaded.data.frame_range
    options = DataExportOptions(
        output_path=out_path,
        fmt=fmt,
        track_ids=track_ids,
        include_summary=True,
        frame_range=frame_range,
    )
    task = CliTask(quiet=args.quiet)
    interrupted, old_handler = _install_sigint(task)
    try:
        export_metrics_data(
            task,
            track_set=loaded.data.tracks,
            timebase=timebase,
            calibration=calibration,
            options=options,
        )
        if interrupted["flag"]:
            raise OperationCancelled("操作已取消")
        return EXIT_OK
    finally:
        _restore_sigint(old_handler)


def _validate_batch_execution(value) -> str:
    if value is None:
        return "auto"
    if value not in ("auto", "thread", "process"):
        raise CliArgumentError(f"manifest execution 仅支持 auto/thread/process: {value!r}")
    return str(value)


def _write_batch_state(path: Path, state: dict) -> None:
    temp = path.with_name(".part-" + path.name)
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def _batch_job_namespace(job: dict, defaults: dict, output_dir: Path, manifest_dir: Path):
    if not isinstance(job, dict) or not job.get("id") or not job.get("video"):
        raise CliArgumentError("batch job 必须包含 id 和 video")
    raw_id = job["id"]
    if not isinstance(raw_id, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", raw_id) or raw_id in (".", ".."):
        raise CliArgumentError(f"非法 batch job id: {raw_id!r}")
    job_id = raw_id
    video = Path(str(job["video"]))
    if not video.is_absolute():
        video = manifest_dir / video
    preset = job.get("preset") or defaults.get("preset") or "default"
    if isinstance(preset, str) and not Path(preset).is_file():
        candidate = manifest_dir / preset
        if candidate.is_file():
            preset = str(candidate)
    job_dir = output_dir / job_id
    outputs = job.get("outputs") or defaults.get("outputs") or ["project"]
    if isinstance(outputs, str):
        outputs = [outputs]
    allowed_outputs = {"project", "csv", "json", "xlsx"}
    if not isinstance(outputs, list) or any(item not in allowed_outputs for item in outputs):
        raise CliArgumentError(f"jobs outputs 仅支持 {sorted(allowed_outputs)}")
    metric_formats = [item for item in outputs if item in ("csv", "json", "xlsx")]
    out_path = job_dir / f"{job_id}.{metric_formats[0]}" if metric_formats else None
    project_path = job_dir / f"{job_id}.qtrk" if ("project" in outputs or len(metric_formats) > 1) else None
    # CLI analyze supports one metrics output; export additional requested formats after run.
    roi = job.get("roi")
    if isinstance(roi, (list, tuple)):
        if len(roi) != 4:
            raise CliArgumentError("roi 列表必须为 [x,y,w,h]")
        roi = ",".join(str(v) for v in roi)
    frames = job.get("frames")
    if isinstance(frames, (list, tuple)):
        if len(frames) != 2:
            raise CliArgumentError("frames 列表必须为 [start,end]")
        frames = f"{frames[0]}-{frames[1]}"
    return argparse.Namespace(
        video=str(video),
        preset=str(preset),
        roi=roi,
        frames=frames,
        out=str(out_path) if out_path else None,
        project=str(project_path) if project_path else None,
        scale=job.get("scale", defaults.get("scale")),
        fps=job.get("fps", defaults.get("fps")),
        quiet=True,
        _job_id=job_id,
        _job_dir=job_dir,
        _outputs=list(outputs),
        _metric_formats=list(metric_formats),
        _workers=1 if job.get("_parallel") else None,
        execution=_validate_batch_execution(job.get("execution", defaults.get("execution", "auto"))),
        _fingerprint=job.get("_fingerprint"),
    )


def _run_batch_job(
    job: dict,
    defaults: dict,
    output_dir: Path,
    manifest_dir: Path,
    *,
    parallel: bool = False,
) -> dict:
    job = {**job, "_parallel": parallel}
    ns = _batch_job_namespace(job, defaults, output_dir, manifest_dir)
    started = time.perf_counter()
    try:
        ns._job_dir.mkdir(parents=True, exist_ok=True)
        rc = cmd_analyze(ns)
        if rc != EXIT_OK:
            return {
                "id": ns._job_id,
                "status": "failed",
                "error": f"exit_code={rc}",
                "elapsed_s": time.perf_counter() - started,
            }
        if ns.project and Path(ns.project).is_file() and ns._metric_formats:
            from qtracker.core.project import load_project

            loaded = load_project(ns.project, locate_source=False)
            timebase = TimeBase(
                loaded.data.source_meta,
                fps_override=loaded.data.calibration.fps_override,
            )
            task = CliTask(quiet=True)
            for fmt in ns._metric_formats:
                path = ns._job_dir / f"{ns._job_id}.{fmt}"
                if ns.out and Path(ns.out) == path:
                    continue
                export_metrics_data(
                    task,
                    track_set=loaded.data.tracks,
                    timebase=timebase,
                    calibration=loaded.data.calibration,
                    options=DataExportOptions(
                        output_path=path,
                        fmt=DataExportFormat(fmt),
                        include_summary=True,
                        frame_range=loaded.data.frame_range,
                    ),
                )
        artifacts = []
        if ns.project and Path(ns.project).is_file():
            artifacts.append(ns.project)
        if ns.out and Path(ns.out).is_file():
            artifacts.append(ns.out)
        for fmt in getattr(ns, "_metric_formats", []):
            candidate = ns._job_dir / f"{ns._job_id}.{fmt}"
            if candidate.is_file() and str(candidate) not in artifacts:
                artifacts.append(str(candidate))
        return {
            "id": ns._job_id,
            "status": "done",
            "project": ns.project,
            "output": ns.out,
            "artifacts": artifacts,
            "fingerprint": getattr(ns, "_fingerprint", None),
            "elapsed_s": time.perf_counter() - started,
        }
    except OperationCancelled:
        raise
    except Exception as exc:
        return {
            "id": ns._job_id,
            "status": "failed",
            "error": str(exc),
            "elapsed_s": time.perf_counter() - started,
        }


def cmd_batch(args) -> int:
    manifest_path = Path(args.manifest)
    if not manifest_path.is_file():
        raise CliArgumentError(f"manifest 不存在: {manifest_path}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise CliArgumentError(f"manifest 无法解析: {exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("schema_version") != 1:
        raise CliArgumentError("manifest schema_version 必须为 1")
    jobs = manifest.get("jobs")
    if not isinstance(jobs, list) or not jobs:
        raise CliArgumentError("manifest jobs 必须是非空数组")
    ids = []
    for job in jobs:
        raw = job.get("id") if isinstance(job, dict) else None
        if not isinstance(raw, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", raw) or raw in (".", ".."):
            raise CliArgumentError(f"manifest job id 必须是非空安全字符串: {raw!r}")
        ids.append(raw)
    if len(set(ids)) != len(ids):
        raise CliArgumentError("manifest job id 必须唯一")
    defaults = manifest.get("defaults") or {}
    if not isinstance(defaults, dict):
        raise CliArgumentError("manifest defaults 必须是对象")
    manifest_dir = manifest_path.resolve().parent
    output_dir_preview = Path(str(args.output_dir or manifest.get("output_dir") or "qtracker-batch"))
    if not output_dir_preview.is_absolute():
        output_dir_preview = manifest_dir / output_dir_preview
    for job in jobs:
        _batch_job_namespace(job, defaults, output_dir_preview, manifest_dir)
    output_dir = Path(str(args.output_dir or manifest.get("output_dir") or "qtracker-batch"))
    if not output_dir.is_absolute():
        output_dir = manifest_dir / output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    state_path = output_dir / "batch_state.json"
    state: dict = {"schema_version": 1, "jobs": {}}
    if state_path.is_file():
        try:
            loaded = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("jobs"), dict):
                state = loaded
        except Exception:
            state = {"schema_version": 1, "jobs": {}}
    results: list[dict] = []
    pending: list[dict] = []
    import hashlib

    def _job_fingerprint(job: dict) -> str:
        payload = {
            "job": {k: v for k, v in job.items() if k != "_parallel"},
            "defaults": defaults,
        }
        return hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()

    for job in jobs:
        job_id = str(job["id"])
        previous = state["jobs"].get(job_id)
        fingerprint = _job_fingerprint(job)
        if (
            args.resume
            and isinstance(previous, dict)
            and previous.get("status") == "done"
            and previous.get("fingerprint") == fingerprint
        ):
            outputs = previous.get("artifacts") or []
            if all(Path(str(item)).exists() for item in outputs):
                results.append(previous)
                continue
        job = {**job, "_fingerprint": fingerprint}
        pending.append(job)
    if args.jobs and args.jobs > 1 and len(pending) > 1:
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=int(args.jobs)) as pool:
            futures = {
                pool.submit(_run_batch_job, job, defaults, output_dir, manifest_dir, parallel=True): str(job["id"])
                for job in pending
            }
            for future, job_id in futures.items():
                try:
                    result = future.result()
                except OperationCancelled:
                    raise
                except Exception as exc:
                    result = {"id": job_id, "status": "failed", "error": str(exc), "elapsed_s": 0.0}
                state["jobs"][job_id] = result
                results.append(result)
                _write_batch_state(state_path, state)
    else:
        for job in pending:
            result = _run_batch_job(job, defaults, output_dir, manifest_dir)
            state["jobs"][str(job["id"])] = result
            results.append(result)
            _write_batch_state(state_path, state)
    results.sort(key=lambda item: str(item.get("id", "")))
    summary_json = output_dir / "summary.json"
    summary_json.write_text(
        json.dumps({"schema_version": 1, "jobs": results}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    summary_csv = output_dir / "summary.csv"
    import csv

    with open(summary_csv, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "status", "project", "output", "elapsed_s", "error"])
        for item in results:
            writer.writerow(
                [
                    item.get("id", ""),
                    item.get("status", ""),
                    item.get("project") or "",
                    item.get("output") or "",
                    f"{float(item.get('elapsed_s', 0.0)):.3f}",
                    item.get("error", ""),
                ]
            )
    failed = [item for item in results if item.get("status") != "done"]
    if failed:
        for item in failed:
            sys.stderr.write(f"job {item.get('id')} failed: {item.get('error')}\n")
        if not args.quiet:
            print(json.dumps({"jobs": len(results), "failed": len(failed)}, ensure_ascii=False))
        return EXIT_TASK
    if not args.quiet:
        print(json.dumps({"jobs": len(results), "failed": 0}, ensure_ascii=False))
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="qtracker-cli", description="QTracker command line tools")
    parser.add_argument("--version", action="store_true", help="print version and exit")
    sub = parser.add_subparsers(dest="command")
    p_analyze = sub.add_parser("analyze", help="analyze a video and optionally export results/project")
    p_analyze.add_argument("video")
    p_analyze.add_argument("--preset", default=None, help="preset name or .qpreset path (default: default)")
    p_analyze.add_argument("--roi", default=None, help="analysis ROI: x,y,w,h (pixels)")
    p_analyze.add_argument("--frames", default=None, help="1-based inclusive frame range: start-end")
    p_analyze.add_argument("--out", default=None, help="metrics output: .csv, .json or .xlsx")
    p_analyze.add_argument("--project", default=None, help="write a .qtrk project file")
    p_analyze.add_argument("--scale", type=float, default=None, help="px per µm (spatial calibration)")
    p_analyze.add_argument("--fps", type=float, default=None, help="override frame rate (fps)")
    p_analyze.add_argument(
        "--execution",
        choices=["auto", "thread", "process"],
        default="auto",
        help="analysis concurrency mode (default: auto -> thread)",
    )
    p_analyze.add_argument("--quiet", action="store_true", help="suppress progress output")
    p_analyze.set_defaults(func=cmd_analyze)

    p_export = sub.add_parser("export-data", help="export metrics from a .qtrk project")
    p_export.add_argument("project")
    p_export.add_argument("--format", choices=["csv", "json", "xlsx"], default=None)
    p_export.add_argument("--out", required=False, default=None)
    p_export.add_argument("--tracks", default=None, help="track IDs, e.g. 1-5,8")
    export_frames = p_export.add_mutually_exclusive_group()
    export_frames.add_argument("--frames", default=None, help="1-based inclusive export frame range: start-end")
    export_frames.add_argument(
        "--all-frames", action="store_true", help="export all frames, ignoring project frame_range"
    )
    p_export.add_argument("--quiet", action="store_true")
    p_export.set_defaults(func=cmd_export_data)
    p_batch = sub.add_parser("batch", help="run analyses from a JSON manifest")
    p_batch.add_argument("manifest")
    p_batch.add_argument("--output-dir", default=None)
    p_batch.add_argument("--jobs", type=int, default=1)
    p_batch.add_argument("--resume", action="store_true")
    p_batch.add_argument("--quiet", action="store_true")
    p_batch.set_defaults(func=cmd_batch)
    return parser


def main(argv=None) -> int:
    multiprocessing.freeze_support()
    parser = build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else sys.argv[1:])
    except SystemExit as exc:
        code = exc.code
        return int(code) if isinstance(code, int) else EXIT_ARGS
    if getattr(args, "version", False):
        print(f"QTracker {__version__}")
        return EXIT_OK
    if not getattr(args, "command", None):
        parser.print_help()
        return EXIT_ARGS
    try:
        return int(args.func(args))
    except CliArgumentError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return EXIT_ARGS
    except (VideoOpenError, UnsupportedVideoError, DecodeError) as exc:
        sys.stderr.write(f"video error: {exc}\n")
        return EXIT_VIDEO
    except CoreValidationError as exc:
        sys.stderr.write(f"parameter error: {exc}\n")
        return EXIT_ARGS
    except OperationCancelled:
        sys.stderr.write("cancelled\n")
        return EXIT_CANCELLED
    except (ExportError, QTrackerError) as exc:
        sys.stderr.write(f"task error: {exc}\n")
        return EXIT_TASK
    except KeyboardInterrupt:
        sys.stderr.write("cancelled\n")
        return EXIT_CANCELLED
    except Exception as exc:
        sys.stderr.write(f"error: {type(exc).__name__}: {exc}\n")
        return EXIT_TASK


if __name__ == "__main__":
    raise SystemExit(main())
