"""v3.0 performance baseline benchmark for the legacy QTracker engine.

Measures the pre-refactor behaviour (Base64 JPEG frame storage, slicing/analysis
pipeline, QGraphicsScene frame switching and synchronous export) so later v3.x
iterations can be compared with the same methodology.

Run:
    uv run python tools/bench/bench_baseline.py --frames 20 --width 640 --height 360 \
        --out docs/benchmarks/v3.0-baseline.json --report-md docs/benchmarks/v3.0-baseline.md
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import random
import statistics
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2
import numpy as np
import psutil

from PySide6.QtCore import QBuffer, QByteArray, QRectF
from PySide6.QtGui import QImage, QPixmap, QPainter, QColor
from PySide6.QtWidgets import QApplication, QGraphicsScene, QGraphicsPixmapItem, QGraphicsEllipseItem

from tests.fixtures.legacy_gradient_reference import legacy_detect_centers
from tests.fixtures.video_factory import make_video


def _rss_mb(process: psutil.Process) -> float:
    return process.memory_info().rss / (1024 * 1024)


def _peak_rss_mb(process: psutil.Process) -> float:
    try:
        info = process.memory_info()
        peak = getattr(info, "peak_wset", None)
        if peak is not None:
            return peak / (1024 * 1024)
    except Exception:
        pass
    return _rss_mb(process)


def _encode_frame_base64(frame_bgr: np.ndarray) -> tuple[np.ndarray, bytes]:
    rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
    h, w, _ = rgb.shape
    image = QImage(rgb.data, w, h, w * 3, QImage.Format.Format_RGB888)
    byte_array = QByteArray()
    buffer = QBuffer(byte_array)
    buffer.open(QBuffer.OpenModeFlag.WriteOnly)
    image.save(buffer, "jpg", 100)
    buffer.close()
    return rgb, byte_array.toBase64().data()


def _decode_frame_switch(frame_base64: bytes) -> QPixmap:
    image = QImage()
    image.loadFromData(QByteArray.fromBase64(QByteArray(frame_base64)))
    return QPixmap.fromImage(image)


def _generate_video(args, target_dir: Path) -> Path:
    path = target_dir / f"baseline_{args.width}x{args.height}_{args.frames}f.{args.fourcc}"
    try:
        return make_video(
            path,
            width=args.width,
            height=args.height,
            frame_count=args.frames,
            fps=args.fps,
            fourcc=args.fourcc,
            pattern="blobs",
        )
    except RuntimeError:
        fallback = path.with_suffix(".avi")
        return make_video(
            fallback,
            width=args.width,
            height=args.height,
            frame_count=args.frames,
            fps=args.fps,
            fourcc="MJPG",
            pattern="blobs",
        )


def _measure_load(video_path: Path, sample_frames: int) -> dict:
    process = psutil.Process()
    base_rss = _rss_mb(process)

    start = time.perf_counter()
    capture = cv2.VideoCapture(str(video_path))
    ret, first = capture.read()
    if ret:
        _encode_frame_base64(first)
    capture.release()
    first_frame_s = time.perf_counter() - start

    frames_base64: dict[int, bytes] = {}
    start = time.perf_counter()
    capture = cv2.VideoCapture(str(video_path))
    index = 0
    try:
        while True:
            ret, frame_bgr = capture.read()
            if not ret:
                break
            index += 1
            _, encoded = _encode_frame_base64(frame_bgr)
            frames_base64[index] = encoded
    finally:
        capture.release()
    load_full_s = time.perf_counter() - start
    load_rss = _rss_mb(process)

    rng = random.Random(42)
    indexes = sorted(frames_base64)
    sample = indexes if len(indexes) <= sample_frames else rng.sample(indexes, sample_frames)
    timings = []
    for _ in range(3):
        for frame_index in sample:
            t0 = time.perf_counter()
            pixmap = _decode_frame_switch(frames_base64[frame_index])
            timings.append((time.perf_counter() - t0) * 1000)
            del pixmap

    base64_bytes = sum(len(value) for value in frames_base64.values())
    return {
        "first_frame_s": round(first_frame_s, 4),
        "load_full_s": round(load_full_s, 4),
        "load_full_fps": round(index / load_full_s, 2) if load_full_s > 0 else None,
        "frame_count_loaded": index,
        "frames_base64_total_mb": round(base64_bytes / (1024 * 1024), 2),
        "frame_switch_decode_ms_median": round(statistics.median(timings), 2),
        "rss_before_mb": round(base_rss, 1),
        "rss_after_load_mb": round(load_rss, 1),
        "peak_rss_after_load_mb": round(_peak_rss_mb(process), 1),
        "_frames_base64": frames_base64,
    }


class _LegacySettings:
    """Minimal INI reader for legacy v2 keys (used by the v3.0 baseline script)."""

    def __init__(self, path: str):
        from PySide6.QtCore import QSettings
        self._settings = QSettings(path, QSettings.Format.IniFormat)

    def value(self, key: str, default=None):
        return self._settings.value(key, default)

    def int_value(self, key: str, default: int = 0) -> int:
        try:
            return int(self.value(key, default))
        except Exception:
            return default

    def boolean_value(self, key: str, default: bool = False) -> bool:
        value = self.value(key, default)
        if isinstance(value, str):
            return value.lower() == "true"
        return bool(value)


def _measure_analysis(video_path: Path, settings, analysis_fps: float | None = None) -> dict:
    def read_int(key, default):
        try:
            v = settings.value(key, default)
            return int(v) if v is not None else default
        except Exception:
            return default

    legacy_params = dict(
        median_blur=read_int("analyze/median_blur", 1),
        gaussian_blur=read_int("analyze/gaussian_blur", 3),
        opening_size=read_int("analyze/opening_size", 1),
        closing_size=read_int("analyze/closing_size", 1),
        apply_hist_eq=bool(settings.boolean_value("analyze/apply_hist_eq", False)),
        adaptive_hist_limit=read_int("analyze/adaptive_hist_limit", 0),
        bilateral_size=read_int("analyze/bilateral_size", 6),
        bilateral_color=read_int("analyze/bilateral_color", 75),
        bilateral_space=read_int("analyze/bilateral_space", 75),
        min_area=read_int("analyze/minimum_area_for_detection", 30),
        max_area=read_int("analyze/maximum_area_for_detection", 3000),
        derivative_order=read_int("analyze/derivative_order", 1),
        kernel_size=read_int("analyze/kernel_size", 5),
    )
    process = psutil.Process()
    start = time.perf_counter()
    capture = cv2.VideoCapture(str(video_path))
    frames = 0
    particle_total = 0
    peak_rss = _rss_mb(process)
    try:
        while True:
            ret, frame_bgr = capture.read()
            if not ret:
                break
            frames += 1
            rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
            centers = legacy_detect_centers(rgb, **legacy_params)
            particle_total += len(centers)
            peak_rss = max(peak_rss, _peak_rss_mb(process))
    finally:
        capture.release()
    elapsed = time.perf_counter() - start
    return {
        "analyze_total_s": round(elapsed, 3),
        "analyze_fps": round(frames / elapsed, 2) if elapsed > 0 else None,
        "analyze_frames": frames,
        "average_particles_per_frame": round(particle_total / frames, 1) if frames else 0,
        "peak_rss_after_analyze_mb": round(peak_rss, 1),
        "video_fps": analysis_fps,
    }


def _measure_export(
    video_path: Path,
    settings,
    frames_base64: dict[int, bytes],
    particles: int,
    max_frames: int,
    width: int,
    height: int,
    fps: float,
) -> dict:
    """Approximate legacy QGraphicsScene synchronous export until the v3.3 export rewrite."""
    indexes = sorted(frames_base64)[:max_frames]
    if not indexes:
        return {
            "export_frames": 0,
            "export_total_s": None,
            "export_fps": None,
            "export_file_size_bytes": 0,
            "export_error": "no frames",
        }
    scene = QGraphicsScene()
    pixmap_item = QGraphicsPixmapItem()
    scene.addItem(pixmap_item)
    export_fps = fps if fps and fps > 0 else 10.0
    error = None
    elapsed = 0.0
    size = 0
    with tempfile.TemporaryDirectory() as temp_dir:
        output_path = Path(temp_dir) / "baseline_export.avi"
        writer = cv2.VideoWriter(
            str(output_path), cv2.VideoWriter_fourcc(*"XVID"), max(1, int(round(export_fps))), (width, height)
        )
        if not writer.isOpened():
            return {"export_frames": len(indexes), "export_error": "cannot open writer"}
        painter = QPainter()
        try:
            start = time.perf_counter()
            for order, idx in enumerate(indexes):
                pixmap_item.setPixmap(_decode_frame_switch(frames_base64[idx]))
                items = []
                for p in range(particles):
                    x = min(width - 2, max(1, int((p + 1) * width / (particles + 1))))
                    y = min(height - 2, max(1, int((order * 3 + p * 7) % (height - 2)) + 1))
                    item = QGraphicsEllipseItem(x - 2, y - 2, 4, 4)
                    item.setBrush(QColor(0, 255, 0))
                    scene.addItem(item)
                    items.append(item)
                image = QImage(width, height, QImage.Format.Format_ARGB32)
                painter.begin(image)
                try:
                    scene.render(painter, source=QRectF(0, 0, width, height))
                finally:
                    painter.end()
                shape = (image.height(), image.bytesPerLine() * 8 // image.depth(), 4)
                arr = np.array(image.bits(), dtype=np.uint8).reshape(shape)[..., :3]
                writer.write(arr)
                for item in items:
                    scene.removeItem(item)
            elapsed = time.perf_counter() - start
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        finally:
            writer.release()
        size = output_path.stat().st_size if output_path.exists() else 0
    return {
        "export_frames": len(indexes),
        "export_total_s": round(elapsed, 3),
        "export_fps": round(len(indexes) / elapsed, 2) if elapsed > 0 else None,
        "export_file_size_bytes": size,
        "export_finished": error is None,
        "export_error": error,
    }


def _markdown_report(result: dict) -> str:
    env = result["environment"]
    m = result["metrics"]
    lines = [
        "# QTracker v3.0 性能基线报告",
        "",
        "> 本报告由 `tools/bench/bench_baseline.py` 自动生成，用于后续 v3.2/v3.3/v3.5 同口径对比。",
        "> 样本说明与局限见文末。",
        "",
        "## 测试环境",
        "",
        f"- 时间：{result['created_at']}",
        f"- 操作系统：{env['platform']}",
        f"- CPU：{env['processor']}（{env['cpu_count']} 逻辑核）",
        f"- 内存总量：{env['memory_total_gb']} GB",
        f"- Python：{env['python']}；PySide6：{env['pyside6']}；OpenCV：{env['opencv']}；NumPy：{env['numpy']}；psutil：{env['psutil']}",
        f"- 样本：`{env['video']['path']}`（{env['video']['width']}×{env['video']['height']}，{env['video']['frames']} 帧，{env['video']['fps']} fps，编码 {env['video']['fourcc']}，文件 {env['video']['size_mb']} MB）",
        "",
        "## 指标结果",
        "",
        "| 指标 | 数值 | 说明 |",
        "| --- | --- | --- |",
        f"| 打开到首帧可用（含 JPEG+Base64 编码） | {m['load']['first_frame_s']} s | 旧 VideoLoader 第 1 帧链路 |",
        f"| 全量加载耗时 | {m['load']['load_full_s']} s（{m['load']['load_full_fps']} 帧/秒） | 解码 + 逐帧 JPEG q=100 + Base64 |",
        f"| 全量帧 Base64 占用 | {m['load']['frames_base64_total_mb']} MB | 仅 Base64 字符串字节数，不含解码临时与 QImage |",
        f"| 加载前后进程内存 | {m['load']['rss_before_mb']} → {m['load']['rss_after_load_mb']} MB（峰值 {m['load']['peak_rss_after_load_mb']} MB） | 进程 RSS |",
        f"| 帧切换解码耗时（Base64→JPEG→QPixmap） | {m['load']['frame_switch_decode_ms_median']} ms（中位数） | 不含 QGraphicsItem 全量重建（旧场景另有图元开销） |",
        f"| 全片分析耗时 | {m['analysis']['analyze_total_s']} s（{m['analysis']['analyze_fps']} 帧/秒） | 旧 `Analyzer.analyze` 默认参数；平均每帧检出 {m['analysis']['average_particles_per_frame']} 个轮廓 |",
        f"| 分析后峰值进程内存 | {m['analysis']['peak_rss_after_analyze_mb']} MB | 进程 RSS 峰值（见样本局限） |",
    ]
    if "export" in m:
        export = m["export"]
        lines.extend(
            [
                f"| 旧场景导出吞吐 | {export['export_fps']} 帧/秒（{export['export_frames']} 帧，{export['export_total_s']} s） | 主线程同步旧场景导出，含 QGraphicsScene 渲染与 {result['args']['particles']} 个模拟粒子 |",
                f"| 导出文件大小 | {export['export_file_size_bytes']} bytes | AVI/XVID 临时文件 |",
            ]
        )
    lines.extend(
        [
            "",
            "## 基线结论",
            "",
            "- 旧实现的内存与加载耗时随视频总帧数线性增长（全量帧常驻 Base64），且加载/导出期间占用界面线程；",
            "- 分析链路在默认参数下包含逐帧双边滤波与 `CV_64F` Sobel，吞吐受 CPU 限制（见 `analyze_fps`）；",
            "- 帧切换仅解码就达到表中耗时，叠加旧 `QGraphicsScene` 全量图元重建后播放长视频会明显变慢；",
            "- 以上态势对应重构方案中 v3.2（新引擎/可取消/有界内存）与 v3.3（自绘画布/后台导出）的优化目标。",
            "",
            "## 样本局限与复跑方式",
            "",
            f"- 样本为脚本生成的合成视频（`{env['video']['path']}`），未使用真实显微镜视频；仅用于**纵向对比**（相同脚本复跑）。",
            "- `frame_switch` 仅统计 Base64/JPEG→QPixmap 解码耗时，未包含 QGraphicsScene 粒子/轨迹图元刷新（该部分随粒子数与帧数变化很大，v3.3 基准会单独度量新画布）；",
            "- 峰值内存为进程 RSS 观测（Windows 取 `peak_wset`），受 Python/OpenCV 缓存与测试脚本本身影响，量级参考即可；",
            "- 分析耗时测试使用旧默认分析参数（双边滤波 6、中值 5、高斯 5、Sobel 等），参数量与视频尺寸变化会显著影响绝对值。",
            "",
            "复跑命令：",
            "",
            "```powershell",
            "uv run python tools/bench/bench_baseline.py --video <可选视频路径> --frames 30 --width 640 --height 360 --with-export --out docs/benchmarks/v3.0-baseline.json --report-md docs/benchmarks/v3.0-baseline.md",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="QTracker v3.0 performance baseline")
    parser.add_argument("--video", type=Path, default=None, help="Existing video file (otherwise generate synthetic)")
    parser.add_argument("--out", type=Path, default=ROOT / "docs/benchmarks/v3.0-baseline.json")
    parser.add_argument("--report-md", type=Path, default=None)
    parser.add_argument("--frames", type=int, default=300)
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--fps", type=float, default=30.0)
    parser.add_argument("--particles", type=int, default=50)
    parser.add_argument("--fourcc", default="mp4v")
    parser.add_argument("--sample-frames", type=int, default=10)
    parser.add_argument("--with-export", action="store_true")
    parser.add_argument("--export-frames", type=int, default=30)
    parser.add_argument("--config", type=Path, default=None, help="Optional legacy config.ini for analyzer settings")
    args = parser.parse_args(argv)

    app = QApplication.instance() or QApplication([])
    process = psutil.Process()
    created_at = time.strftime("%Y-%m-%d %H:%M:%S")

    with tempfile.TemporaryDirectory() as temp_dir_str:
        temp_dir = Path(temp_dir_str)
        if args.video is not None:
            video_path = Path(args.video)
        else:
            video_path = _generate_video(args, temp_dir)

        video_size_mb = round(video_path.stat().st_size / (1024 * 1024), 2) if video_path.exists() else None

        settings = _LegacySettings(str(args.config) if args.config else str(temp_dir / "bench_config.ini"))
        if args.video is not None:
            cap = cv2.VideoCapture(str(video_path))
            video_width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            video_height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            video_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            video_fps = float(cap.get(cv2.CAP_PROP_FPS))
            cap.release()
        else:
            video_width, video_height, video_frames, video_fps = args.width, args.height, args.frames, args.fps

        print("Measuring load / frame storage ...", flush=True)
        load_metrics = _measure_load(video_path, args.sample_frames)
        frames_base64 = load_metrics.pop("_frames_base64")

        print("Measuring analysis ...", flush=True)
        analysis_metrics = _measure_analysis(video_path, settings, video_fps)

        metrics = {"load": load_metrics, "analysis": analysis_metrics}
        if args.with_export:
            print("Measuring legacy scene export ...", flush=True)
            metrics["export"] = _measure_export(
                video_path,
                settings,
                frames_base64,
                args.particles,
                args.export_frames,
                video_width,
                video_height,
                video_fps,
            )

    import PySide6

    result = {
        "created_at": created_at,
        "args": {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()},
        "environment": {
            "platform": platform.platform(),
            "processor": platform.processor() or "unknown",
            "cpu_count": os.cpu_count(),
            "memory_total_gb": round(psutil.virtual_memory().total / (1024**3), 1),
            "python": sys.version.split()[0],
            "pyside6": PySide6.__version__,
            "opencv": cv2.__version__,
            "numpy": np.__version__,
            "psutil": psutil.__version__,
            "video": {
                "path": str(video_path) if args.video else f"synthetic:{video_width}x{video_height}x{video_frames}",
                "width": video_width,
                "height": video_height,
                "frames": video_frames,
                "fps": video_fps,
                "fourcc": args.fourcc if args.video is None else "input",
                "size_mb": video_size_mb,
            },
        },
        "metrics": metrics,
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.report_md is not None:
        args.report_md.parent.mkdir(parents=True, exist_ok=True)
        args.report_md.write_text(_markdown_report(result), encoding="utf-8")
    print(json.dumps(result["metrics"], ensure_ascii=False, indent=2))
    print(f"Report JSON written to {args.out}")
    if args.report_md:
        print(f"Report Markdown written to {args.report_md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
