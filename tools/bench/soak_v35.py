"""Lightweight soak/leak check: repeated open/preview/analysis/export cycles."""

from __future__ import annotations

import argparse
import gc
import json
import os
import tempfile
import threading
import time
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import psutil
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from qtracker import app_paths
from qtracker.core.config import AppSettings
from qtracker.ui.controllers import DocumentController


def _pump(ms=10):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def run_soak(cycles: int = 3, export_every: int = 1) -> dict:
    app = QApplication.instance() or QApplication([])
    process = psutil.Process()
    sample = app_paths.bundled_sample_video()
    if sample is None:
        raise SystemExit("bundled sample video missing")
    tmp = Path(tempfile.mkdtemp(prefix="qtracker_soak_"))
    settings = AppSettings(auto_analyze_on_open=False, auto_preview=False)
    ctrl = DocumentController(
        app_settings=settings,
        app_settings_path=tmp / "settings.json",
        autosave_dir=tmp / "autosave",
        presets_dir=tmp / "presets",
        save_settings=False,
    )
    if cycles < 1:
        raise SystemExit("cycles must be >= 1")
    rss_samples = []
    thread_samples = []
    results = []
    ready: list[int] = []
    ctrl.sig_frame_ready.connect(lambda idx, g, a: ready.append(idx))
    try:
        for i in range(cycles):
            ready.clear()
            t0 = time.perf_counter()
            if not ctrl.open_video(sample):
                raise RuntimeError(f"soak: failed to open sample video: {sample}")
            while 0 not in ready and time.perf_counter() - t0 < 5:
                _pump(5)
            if ctrl.start_analysis():
                t1 = time.perf_counter()
                while ctrl.is_analyzing and time.perf_counter() - t1 < 20:
                    _pump(20)
            tracks = len(ctrl.document.data.tracks) if ctrl.document else 0
            if export_every and (i + 1) % export_every == 0:
                out = tmp / f"cycle_{i}.csv"
                task_id = ctrl.submit_data_export(None, "csv", False, out)
                if task_id is None:
                    raise RuntimeError("soak: failed to submit data export")
                t2 = time.perf_counter()
                while ctrl.export_controller.active_data_task_id is not None and time.perf_counter() - t2 < 10:
                    _pump(10)
                if not out.is_file():
                    raise RuntimeError(f"soak: export output missing: {out}")
            ctrl.close_document()
            _pump(20)
            gc.collect()
            rss = process.memory_info().rss / (1024 * 1024)
            threads = threading.active_count()
            rss_samples.append(round(rss, 1))
            thread_samples.append(threads)
            results.append({"cycle": i + 1, "tracks": tracks, "rss_mb": round(rss, 1), "threads": threads})
        stable_start = rss_samples[len(rss_samples) // 3] if len(rss_samples) >= 3 else rss_samples[0]
        last = rss_samples[-1]
        growth_pct = ((last - stable_start) / stable_start * 100.0) if stable_start else 0.0
        return {
            "cycles": cycles,
            "rss_mb_samples": rss_samples,
            "threads_samples": thread_samples,
            "stable_start_rss_mb": round(stable_start, 1),
            "last_rss_mb": round(last, 1),
            "growth_pct": round(growth_pct, 2),
            "no_significant_leak": growth_pct < 10.0,
            "cycles_detail": results,
        }
    finally:
        ctrl.shutdown()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="QTracker soak/leak test")
    parser.add_argument("--cycles", type=int, default=3)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    result = run_soak(args.cycles)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    print(text)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
