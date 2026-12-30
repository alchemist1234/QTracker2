"""Command-line interface: analyze videos and export metrics data without Qt."""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import multiprocessing
import os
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
        tracks = run_analysis(task, source_path=video, params=params)
        if interrupted["flag"] or task.cancel_event.is_set():
            raise OperationCancelled("操作已取消")
        if args.out:
            out_path = Path(args.out)
            fmt = _format_from_path(out_path, None)
            options = DataExportOptions(
                output_path=out_path,
                fmt=fmt,
                track_ids=None,
                include_summary=True,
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
    options = DataExportOptions(
        output_path=out_path,
        fmt=fmt,
        track_ids=track_ids,
        include_summary=True,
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
    p_analyze.add_argument("--quiet", action="store_true", help="suppress progress output")
    p_analyze.set_defaults(func=cmd_analyze)

    p_export = sub.add_parser("export-data", help="export metrics from a .qtrk project")
    p_export.add_argument("project")
    p_export.add_argument("--format", choices=["csv", "json", "xlsx"], default=None)
    p_export.add_argument("--out", required=False, default=None)
    p_export.add_argument("--tracks", default=None, help="track IDs, e.g. 1-5,8")
    p_export.add_argument("--quiet", action="store_true")
    p_export.set_defaults(func=cmd_export_data)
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
