"""P0 baseline benchmark: staged timing, recognition ground-truth set, env probes.

Usage examples:
    uv run python tools/bench/bench_p0.py --quick
    uv run python tools/bench/bench_p0.py --out .benchmarks/p0-after.json
    uv run python tools/bench/bench_p0.py --only recognition --out results.json

The script only reads the repository; it does not change project files.
It records wall/process times with min/median/p95, peak RSS, deterministic
recognition metrics (recall/precision@2px, RMSE vs empirical floor/CRLB) and
environment capabilities (OpenCL/UMat, hardware decode, worker RSS, threading).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2
import numpy as np
import psutil

from qtracker import app_paths
from qtracker.core.detection import DetectionPipeline, analyze_image_profile, autotune_parameters
from qtracker.core.detection.result import DetectionFrame
from qtracker.core.models import FrameRange
from qtracker.core.params import AnalysisParams, DetectionMode, DetectionParams, TrackingParams
from qtracker.core.tracking import Tracker
from qtracker.core.video.source import create_source
from qtracker.engine.analysis_runner import run_analysis
from qtracker.engine.source_factory import ensure_frame_count
from tests.fixtures.synthetic_images import draw_gaussian_blobs


class _FakeTask:
    def __init__(self) -> None:
        import threading

        self.cancel_event = threading.Event()
        self.progress: list[float | None] = []
        self.messages: list[str] = []

    def check_cancelled(self) -> None:
        return None

    def report(self, progress, message: str = "") -> None:
        self.progress.append(progress)
        self.messages.append(message)


def _process():
    return psutil.Process()


def _rss_mb() -> float:
    return _process().memory_info().rss / (1024 * 1024)


def _peak_rss_mb() -> float:
    try:
        info = _process().memory_info()
        peak = getattr(info, "peak_wset", None)
        if peak is not None:
            return peak / (1024 * 1024)
    except Exception:
        pass
    try:
        import resource
    except ImportError:
        return _rss_mb()
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # ru_maxrss is bytes on macOS and kilobytes on Linux/BSD.
    return peak / (1024 * 1024 if sys.platform == "darwin" else 1024)


def _summary(samples: list[float]) -> dict[str, float]:
    arr = np.asarray(samples, dtype=np.float64)
    return {
        "n": int(len(samples)),
        "min_ms": round(float(np.min(arr)) * 1000.0, 3),
        "median_ms": round(float(np.median(arr)) * 1000.0, 3),
        "p95_ms": round(float(np.percentile(arr, 95)) * 1000.0, 3),
        "mean_ms": round(float(np.mean(arr)) * 1000.0, 3),
    }


def _measure(fn: Callable[[], Any], repeats: int) -> tuple[dict[str, float], Any]:
    wall: list[float] = []
    cpu: list[float] = []
    result = None
    for _ in range(max(1, repeats)):
        t0 = time.perf_counter()
        c0 = time.process_time()
        result = fn()
        cpu.append(time.process_time() - c0)
        wall.append(time.perf_counter() - t0)
    out = _summary(wall)
    cpu_summary = _summary(cpu)
    out["cpu_min_ms"] = cpu_summary["min_ms"]
    out["cpu_median_ms"] = cpu_summary["median_ms"]
    return out, result


def _det_params() -> DetectionParams:
    return DetectionParams(
        mode=DetectionMode.THRESHOLD,
        threshold=128,
        min_area=10,
        max_area=500,
        subpixel=True,
    )


def _make_synthetic_video(path: Path, *, frames: int, width: int = 1920, height: int = 1080) -> Path:
    from tools.bench.bench_v32 import generate_video

    return generate_video(path, width=width, height=height, frames=frames, fps=30.0, particles=100)


def run_stage_bench(video_frames: int, quick: bool) -> dict[str, Any]:
    repeats_detect = 5 if quick else 15
    repeats_track = 3 if quick else 8
    repeats_decode = 1 if quick else 2
    metrics: dict[str, Any] = {}
    with tempfile.TemporaryDirectory() as td:
        video = _make_synthetic_video(Path(td) / "p0.mp4", frames=video_frames)
        source = create_source(video)
        try:
            frames_rgb = [source.read_frame(0).rgb, source.read_frame(video_frames // 2).rgb]
        finally:
            source.close()

        def decode_once():
            src = create_source(video)
            count = 0
            try:
                for _ in src.frames(0, video_frames):
                    count += 1
            finally:
                src.close()
            return count

        decode_stats, decoded_count = _measure(decode_once, repeats_decode)
        metrics["decode_only"] = {
            **decode_stats,
            "frames": int(decoded_count),
            "fps_median": round(1000.0 / max(1e-9, decode_stats["median_ms"]) * video_frames, 2),
        }

        pipe = DetectionPipeline(_det_params())
        detect_stats, detect_res = _measure(lambda: pipe.detect(frames_rgb[0], 0), repeats_detect)
        metrics["detect_only_1080p_clean100"] = {
            **detect_stats,
            "detections": int(len(detect_res)),
        }

        detection = pipe.detect(frames_rgb[0], 0)
        # Track synthetic constant-velocity detections for a stable workload.
        track_frames = []
        base_x = detection.xs.astype(np.float64)
        base_y = detection.ys.astype(np.float64)
        n = len(base_x)
        for frame_idx in range(60):
            track_frames.append(
                DetectionFrame(
                    frame_idx,
                    (base_x + 0.05 * frame_idx).astype(np.float32),
                    (base_y + 0.02 * frame_idx).astype(np.float32),
                    np.full(n, 29.0, dtype=np.float32),
                    np.full(n, 235.0, dtype=np.float32),
                )
            )
        tracker_params = TrackingParams(search_radius_px=20.0, max_missing_frames=5, min_confirm_frames=1)
        track_stats, track_res = _measure(
            lambda: Tracker(tracker_params).run(track_frames, total_frames=60),
            repeats_track,
        )
        metrics["track_only_100p_60f"] = {
            **track_stats,
            "per_frame_ms": round(track_stats["median_ms"] / 60.0, 3),
            "tracks": int(len(track_res)),
        }

        preview_stats, preview_res = _measure(lambda: pipe.preview(frames_rgb[0], 0), max(2, repeats_detect))
        metrics["preview_1080p_smart_default"] = {
            **preview_stats,
            "detections": int(len(preview_res.detections)),
            "diagnostics": int(len(preview_res.diagnostics)),
        }

        # autotune: record crash instead of failing the whole benchmark (known P3 defect).
        def autotune_1080p():
            started = time.perf_counter()
            try:
                result = autotune_parameters(frames_rgb, frame_indices=[0, video_frames // 2])
                return {
                    "status": "ok",
                    "elapsed_ms": (time.perf_counter() - started) * 1000.0,
                    "preview_count": int(result.preview_count),
                    "estimated_radius_px": float(result.profile.estimated_radius_px),
                }
            except Exception as exc:  # noqa: BLE001 - benchmark records failure
                return {
                    "status": "error",
                    "error": f"{type(exc).__name__}: {exc}",
                    "elapsed_ms": (time.perf_counter() - started) * 1000.0,
                }

        at_1080, at_res = _measure(autotune_1080p, 1)
        metrics["autotune_1080p_2f"] = {**at_1080, "result": at_res}

        sample = app_paths.bundled_sample_video()
        if sample is not None and sample.is_file():
            s = create_source(sample)
            try:
                total = int(s.meta.frame_count or ensure_frame_count(s))
                sample_rgb = [
                    s.read_frame(0).rgb,
                    s.read_frame(total // 2).rgb,
                    s.read_frame(max(0, total - 2)).rgb,
                ]
            finally:
                s.close()

            def autotune_sample():
                started = time.perf_counter()
                try:
                    result = autotune_parameters(sample_rgb)
                    return {
                        "status": "ok",
                        "elapsed_ms": (time.perf_counter() - started) * 1000.0,
                        "preview_count": int(result.preview_count),
                    }
                except Exception as exc:  # noqa: BLE001
                    return {
                        "status": "error",
                        "error": f"{type(exc).__name__}: {exc}",
                        "elapsed_ms": (time.perf_counter() - started) * 1000.0,
                    }

            at_s_stats, at_s_res = _measure(autotune_sample, 1)
            metrics["autotune_sample_3f"] = {**at_s_stats, "result": at_s_res}

        # End-to-end analysis (limited frames for benchmark runtime).
        analysis_frames = min(video_frames, 60 if quick else 120)
        params = AnalysisParams(
            detection=_det_params(),
            tracking=tracker_params,
            frame_range=FrameRange(0, analysis_frames),
        )
        for label, kwargs in (
            ("analysis_thread_w1", {"workers": 1}),
            ("analysis_thread_auto", {"workers": None}),
        ):

            def run_once(kw=kwargs):
                return run_analysis(_FakeTask(), source_path=video, params=params, **kw)

            st, result = _measure(run_once, 1)
            metrics[label] = {
                **st,
                "frames": analysis_frames,
                "fps_median": round(analysis_frames / max(1e-9, st["median_ms"] / 1000.0), 2),
                "tracks": int(len(result)),
            }
        metrics["peak_rss_mb_after_stage_bench"] = round(_peak_rss_mb(), 1)
    return metrics


def _match_metrics(
    xs: np.ndarray, ys: np.ndarray, truth: list[tuple[float, float]], tol: float = 2.0
) -> dict[str, Any]:
    dets = [(float(x), float(y)) for x, y in zip(xs, ys, strict=False)]
    matched_truth: set[int] = set()
    matched_det: set[int] = set()
    errors: list[float] = []
    # Greedy nearest matching, deterministic tie-break by indices.
    pairs = []
    for di, (dx, dy) in enumerate(dets):
        for ti, (tx, ty) in enumerate(truth):
            dist = math.hypot(dx - tx, dy - ty)
            if dist <= tol:
                pairs.append((dist, di, ti))
    pairs.sort(key=lambda item: (item[0], item[1], item[2]))
    for dist, di, ti in pairs:
        if di in matched_det or ti in matched_truth:
            continue
        matched_det.add(di)
        matched_truth.add(ti)
        errors.append(dist)
    tp = len(errors)
    nd = len(dets)
    nt = len(truth)
    recall = tp / nt if nt else 0.0
    precision = tp / nd if nd else 0.0
    f1 = (2 * recall * precision / (recall + precision)) if (recall + precision) else 0.0
    rmse = float(math.sqrt(sum(e * e for e in errors) / len(errors))) if errors else None
    return {
        "n_det": nd,
        "n_truth": nt,
        "tp": tp,
        "fp": nd - tp,
        "fn": nt - tp,
        "recall": round(recall, 4),
        "precision": round(precision, 4),
        "f1": round(f1, 4),
        "rmse_px": round(rmse, 4) if rmse is not None else None,
    }


def _crlb_gaussian(amplitude: float, noise_std: float) -> float | None:
    """Approximate centroid CRLB for an untruncated 2D Gaussian PSF.

    For independent Gaussian pixel noise sigma_n and peak amplitude A, Fisher
    information for x0 is A^2 * (pi/2) / sigma_n^2, so std >= sigma_n/(A*sqrt(pi/2)).
    Assumes known sigma/PSF, no truncation/quantization/background error.
    """
    if amplitude <= 0 or noise_std <= 0:
        return None
    return float(noise_std / (amplitude * math.sqrt(math.pi / 2.0)))


def _grid_centers(width: int, height: int, count: int, margin: float = 25.0) -> list[tuple[float, float]]:
    cols = int(math.ceil(math.sqrt(count)))
    rows = int(math.ceil(count / cols))
    xs = np.linspace(margin, width - margin, cols)
    ys = np.linspace(margin, height - margin, rows)
    out: list[tuple[float, float]] = []
    for r, y in enumerate(ys):
        for c, x in enumerate(xs):
            if len(out) >= count:
                break
            out.append((float(x + 0.13 * ((r * 7 + c * 3) % 5 - 2)), float(y + 0.11 * ((r * 5 + c * 2) % 5 - 2))))
    return out[:count]


def _run_recognition_scenario(
    name: str,
    frame: np.ndarray,
    centers: list[tuple[float, float]],
    *,
    amplitude: float | None = None,
    noise_std: float | None = None,
    true_radius_px: float | None = None,
    note: str = "",
) -> dict[str, Any]:
    started = time.perf_counter()
    status = "ok"
    error = None
    est_radius = None
    try:
        result = autotune_parameters([frame], frame_indices=[0])
        detection = DetectionPipeline(result.params.detection).detect(frame, 0)
        elapsed = time.perf_counter() - started
        est_radius = float(result.profile.estimated_radius_px)
        dets = detection
    except Exception as exc:  # noqa: BLE001 - baseline records crash
        elapsed = time.perf_counter() - started
        status = "error"
        error = f"{type(exc).__name__}: {exc}"
        dets = DetectionFrame(
            0, np.empty(0, np.float32), np.empty(0, np.float32), np.empty(0, np.float32), np.empty(0, np.float32)
        )
        try:
            profile = analyze_image_profile([frame])
            est_radius = float(profile.estimated_radius_px)
        except Exception:
            pass
    match = _match_metrics(dets.xs, dets.ys, centers, tol=2.0)
    out = {
        "name": name,
        "status": status,
        "error": error,
        "elapsed_ms": round(elapsed * 1000.0, 1),
        "estimated_radius_px": round(est_radius, 2) if est_radius is not None else None,
        "true_radius_px": true_radius_px,
        **match,
        "note": note,
    }
    if amplitude is not None and noise_std is not None:
        crlb = _crlb_gaussian(amplitude, noise_std)
        out["crlb_px"] = round(crlb, 4) if crlb is not None else None
    return out


def run_recognition_bench(quick: bool) -> dict[str, Any]:
    rng = np.random.default_rng(20261224)
    width = height = 512
    base = _grid_centers(width, height, 40)
    cases: list[tuple[str, np.ndarray, list[tuple[float, float]], dict[str, Any]]] = []

    for noise in (2.0, 6.0, 12.0, 20.0):
        frame = draw_gaussian_blobs(
            (height, width),
            base,
            sigma=2.5,
            amplitude=120,
            background=20,
            noise_std=noise,
            seed=int(100 + noise),
        )
        cases.append((f"gauss_s2.5_a120_n{noise:g}", frame, base, {"amplitude": 120.0, "noise_std": noise}))

    frame_grad = draw_gaussian_blobs(
        (height, width),
        base,
        sigma=2.5,
        amplitude=90,
        background=40,
        gradient=120,
        noise_std=3.0,
        seed=301,
    )
    cases.append(("illum_gradient120_n3", frame_grad, base, {"amplitude": 90.0, "noise_std": 3.0}))

    for sigma, amp, noise, seed, tag in (
        (1.2, 80.0, 12.0, 401, "small_s1.2_a80_n12"),
        (2.0, 40.0, 15.0, 501, "dim_s2_a40_n15"),
        (2.0, 30.0, 20.0, 601, "verylow_s2_a30_n20"),
    ):
        frame = draw_gaussian_blobs(
            (height, width),
            base,
            sigma=sigma,
            amplitude=amp,
            background=18,
            noise_std=noise,
            seed=seed,
        )
        cases.append((tag, frame, base, {"amplitude": amp, "noise_std": noise}))

    # Touching pairs (d=5 px, sigma=3): 15 pairs inside the 512x512 frame.
    touching_centers: list[tuple[float, float]] = []
    pair_centers = [(80.0 + 150.0 * c, 60.0 + 90.0 * r) for r in range(5) for c in range(3)]
    for cx, cy in pair_centers:  # 15 pairs -> 30 truth centers
        touching_centers.extend([(cx - 2.5, cy), (cx + 2.5, cy)])
    frame_touch = draw_gaussian_blobs(
        (height, width),
        touching_centers,
        sigma=3.0,
        amplitude=210,
        background=15,
        noise_std=1.0,
        seed=701,
    )
    cases.append(("touching_pairs_d5_s3", frame_touch, touching_centers, {"amplitude": 210.0, "noise_std": 1.0}))

    # 1080p clean small disks (known regression): true radius ~3px.
    H, W = 1080, 1920
    frame1080 = np.full((H, W, 3), 16, dtype=np.uint8)
    yy, xx = np.mgrid[-3:4, -3:4]
    disk = (xx * xx + yy * yy) <= 9
    centers1080: list[tuple[float, float]] = []
    grid_x = np.linspace(40, W - 40, 12)
    grid_y = np.linspace(40, H - 40, 9)
    for gy in grid_y:
        for gx in grid_x:
            if len(centers1080) >= 100:
                break
            cx = int(round(gx + rng.uniform(-8, 8)))
            cy = int(round(gy + rng.uniform(-8, 8)))
            centers1080.append((float(cx), float(cy)))
            frame1080[cy - 3 : cy + 4, cx - 3 : cx + 4][disk] = 235
    cases.append(
        (
            "clean_1080p_disks_r3",
            frame1080,
            centers1080,
            {"note": "known P3 scale/crash defect regression", "true_radius_px": 3.0},
        )
    )

    if quick:
        cases = cases[::2]
    results = [_run_recognition_scenario(name, frame, centers, **meta) for name, frame, centers, meta in cases]

    # Empirical noiseless quantization floor using a fixed conservative detector.
    floor_centers = _grid_centers(256, 256, 25, margin=20.0)
    floor_frame = draw_gaussian_blobs(
        (256, 256), floor_centers, sigma=2.0, amplitude=180.0, background=0.0, noise_std=0.0, seed=0
    )
    floor_pipe = DetectionPipeline(
        DetectionParams(
            mode=DetectionMode.THRESHOLD,
            threshold=80,
            min_area=2,
            max_area=400,
            subpixel=True,
        )
    )
    floor_det = floor_pipe.detect(floor_frame, 0)
    floor_metrics = _match_metrics(floor_det.xs, floor_det.ys, floor_centers, tol=2.0)
    return {
        "scenarios": results,
        "empirical_quantization_floor": {
            **floor_metrics,
            "note": "noiseless high-SNR Gaussian detections with fixed threshold detector; reference floor, not a universal CRLB",
        },
    }


def _timed_min(fn: Callable[[], Any], repeats: int = 7) -> float:
    best = 1e9
    for _ in range(repeats):
        t = time.perf_counter()
        fn()
        best = min(best, (time.perf_counter() - t) * 1000.0)
    return best


def run_environment_probe(probe_workers: bool) -> dict[str, Any]:
    import av

    out: dict[str, Any] = {
        "platform": platform.platform(),
        "processor": platform.processor() or "unknown",
        "cpu_count_logical": os.cpu_count(),
        "python": sys.version.split()[0],
        "numpy": np.__version__,
        "opencv": cv2.__version__,
        "pyav": av.__version__,
    }
    # OpenCL/UMat probe.
    ocl: dict[str, Any] = {"haveOpenCL": None, "useOpenCL": None}
    try:
        ocl["haveOpenCL"] = bool(cv2.ocl.haveOpenCL())
        ocl["useOpenCL_before"] = bool(cv2.ocl.useOpenCL())
        if not ocl["useOpenCL_before"]:
            cv2.ocl.setUseOpenCL(True)
        ocl["useOpenCL_after"] = bool(cv2.ocl.useOpenCL())
    except Exception as exc:  # noqa: BLE001
        ocl["error"] = f"{type(exc).__name__}: {exc}"
    H, W = 1080, 1920
    pickle_mask = np.zeros((H, W), dtype=np.uint8)
    rng = np.random.default_rng(3)
    for _ in range(100):
        cx, cy = int(rng.integers(5, W - 5)), int(rng.integers(5, H - 5))
        cv2.circle(pickle_mask, (cx, cy), 3, 255, -1)
    try:
        cpu_ms = _timed_min(lambda: cv2.connectedComponentsWithStats(pickle_mask, connectivity=8))
        ocl["cc_job"] = "1080p_100_disks"
        ocl["cpu_ccwa_ms"] = round(cpu_ms, 2)
        if ocl.get("useOpenCL_after"):

            def umat_cc():
                n, lab, stats, cents = cv2.connectedComponentsWithStats(cv2.UMat(pickle_mask), connectivity=8)
                lab.get()
                stats.get()
                cents.get()

            umat_ms = _timed_min(umat_cc)
            n1, l1, s1, c1 = cv2.connectedComponentsWithStats(pickle_mask, connectivity=8)
            n2, l2, s2, c2 = cv2.connectedComponentsWithStats(cv2.UMat(pickle_mask), connectivity=8)
            l2, s2, c2 = l2.get(), s2.get(), c2.get()
            ocl["umat_ccwa_ms"] = round(umat_ms, 2)
            ocl["bitwise_equal"] = bool(
                n1 == n2 and np.array_equal(l1, l2) and np.array_equal(s1, s2) and np.array_equal(c1, c2)
            )
            ocl["speedup_vs_cpu"] = round(cpu_ms / max(1e-9, umat_ms), 2)
    except Exception as exc:  # noqa: BLE001
        ocl["error"] = f"{type(exc).__name__}: {exc}"
    out["opencl"] = ocl

    # Hardware decode probe.
    hw: dict[str, Any] = {"h264_mf_listed": "h264_mf" in av.codecs_available}
    try:
        av.CodecContext.create("h264_mf", "r")
        hw["h264_mf_created"] = True
    except Exception as exc:  # noqa: BLE001
        hw["h264_mf_created"] = False
        hw["h264_mf_error"] = f"{type(exc).__name__}: {exc}"
    try:
        ctx = av.CodecContext.create("h264", "r")
        hw["h264_hw_configs"] = getattr(ctx, "hw_configs", None)
    except Exception as exc:  # noqa: BLE001
        hw["h264_error"] = f"{type(exc).__name__}: {exc}"
    out["hardware_decode"] = hw

    if probe_workers:
        # Worker base RSS: child process loads core scientific libs (no Qt).
        code = (
            "import json, os, psutil;"
            "import numpy, cv2, scipy, av;"
            "p=psutil.Process(os.getpid());"
            "print(json.dumps({'rss_mb': p.memory_info().rss/1048576, "
            "'imports': [numpy.__version__, cv2.__version__, scipy.__version__, av.__version__]}))"
        )
        try:
            completed = subprocess.run(
                [sys.executable, "-c", code],
                capture_output=True,
                text=True,
                timeout=120,
                check=True,
            )
            last = [line for line in completed.stdout.splitlines() if line.strip()][-1]
            out["worker_base"] = json.loads(last)
        except Exception as exc:  # noqa: BLE001
            out["worker_base"] = {"error": f"{type(exc).__name__}: {exc}"}
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="QTracker P0 baseline measurements")
    parser.add_argument("--only", choices=["all", "stages", "recognition", "env"], default="all")
    parser.add_argument("--quick", action="store_true", help="fewer repeats/scenarios for smoke runs")
    parser.add_argument("--frames", type=int, default=120, help="synthetic 1080p frames for stage bench")
    parser.add_argument("--probe-workers", action="store_true", help="spawn a child to record worker base RSS")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    created_at = time.strftime("%Y-%m-%d %H:%M:%S")
    started_at = time.perf_counter()
    result: dict[str, Any] = {
        "created_at": created_at,
        "quick": bool(args.quick),
        "rss_start_mb": round(_rss_mb(), 1),
        "results": {},
    }
    try:
        if args.only in ("all", "stages"):
            print("Running stage benchmark ...", flush=True)
            result["results"]["stages"] = run_stage_bench(args.frames, args.quick)
        if args.only in ("all", "recognition"):
            print("Running recognition benchmark ...", flush=True)
            result["results"]["recognition"] = run_recognition_bench(args.quick)
        if args.only in ("all", "env"):
            print("Running environment probe ...", flush=True)
            result["results"]["environment"] = run_environment_probe(args.probe_workers)
    finally:
        result["rss_end_mb"] = round(_rss_mb(), 1)
        result["peak_rss_mb"] = round(_peak_rss_mb(), 1)
        result["duration_s"] = round(time.perf_counter() - started_at, 1)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    print(text)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
        print(f"Written {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
