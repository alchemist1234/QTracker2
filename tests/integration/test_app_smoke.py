"""End-to-end smoke test for the legacy loading + analysis flow (offscreen)."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SMOKE_SCRIPT = textwrap.dedent(
    """
    import os, sys, tempfile, time
    from pathlib import Path
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    import PySide6.QtAsyncio as QtAsyncio

    app = QApplication([])
    from tests.fixtures.video_factory import make_video
    from src.settings.settings import Settings
    from src.view.main import MainWindow

    tmp = tempfile.TemporaryDirectory()
    video = make_video(Path(tmp.name) / "v.avi", width=120, height=90, frame_count=5, fps=10, pattern="blobs")
    settings = Settings(str(Path(tmp.name) / "config.ini"))
    window = MainWindow(settings)
    window.show()
    window.file_path = str(video)
    window.sig_update_path.emit(str(video))
    window.pre_analyze(str(video))

    deadline = time.time() + 8
    state = {"ok": False}

    def check():
        loaded = len(window.scene.frames_base64)
        receiving = window.analyzer.receiving
        queue_len = len(window.analyzer.data_queue)
        particles = window.scene.data_helper.has_particles()
        if loaded == 5 and not receiving and queue_len == 0 and particles:
            ids = sorted(window.scene.data_helper.particle_positions.particles.keys())
            assert ids == [1, 2], f"unexpected particle ids: {ids}"
            print("SMOKE_OK")
            state["ok"] = True
            window.close()
            app.quit()
            return
        if time.time() > deadline:
            print("SMOKE_TIMEOUT", loaded, receiving, queue_len, particles)
            window.close()
            app.quit()
            return
        QTimer.singleShot(100, check)

    QTimer.singleShot(100, check)
    QtAsyncio.run()
    tmp.cleanup()
    sys.exit(0 if state["ok"] else 1)
    """
)


def test_legacy_open_load_analyze_smoke():
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    result = subprocess.run(
        [sys.executable, "-c", SMOKE_SCRIPT],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=40,
    )
    assert result.returncode == 0, f"stdout={result.stdout}\nstderr={result.stderr}"
    assert "SMOKE_OK" in result.stdout
