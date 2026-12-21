"""End-to-end smoke test for the v3.2 legacy UI loading + analysis flow (offscreen)."""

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

    app = QApplication([])
    from tests.fixtures.video_factory import make_video
    from src.settings.settings import Settings
    from src.view.main import MainWindow

    tmp = tempfile.TemporaryDirectory()
    video = make_video(Path(tmp.name) / "v.avi", width=120, height=90, frame_count=5, fps=10, pattern="blobs")
    settings = Settings(str(Path(tmp.name) / "config.ini"))
    window = MainWindow(settings)
    window.show()

    state = {"ok": False}
    deadline = time.time() + 10

    def start():
        window.file_path = str(video)
        window.update_file_path(str(video))
        window.pre_analyze(str(video))
        QTimer.singleShot(100, check)

    def check():
        meta = window.meta
        frame_ok = not window.scene.current_frame_item.pixmap().isNull()
        particles = window.scene.data_helper.has_particles()
        analysis_done = window.analysis_task_id is None and window.scene.data_helper.analyze_result == {}
        index_done = window.frame_provider.index is not None
        if meta is not None and meta.frame_count == 5 and frame_ok and particles and index_done and window.analysis_task_id is None:
            ids = window.scene.data_helper.particle_positions.get_all_particle_ids()
            assert ids and min(ids) >= 1, f"unexpected particle ids: {ids}"
            assert window.scene.particle_items, "scene particle items missing"
            assert window.ui.sl_frame.maximum() == 5 and window.ui.sl_frame.value() == 1
            print("SMOKE_OK", ids)
            state["ok"] = True
            window.close()
            app.quit()
            return
        if time.time() > deadline:
            print("SMOKE_TIMEOUT", meta, frame_ok, particles, index_done, window.analysis_task_id)
            window.close()
            app.quit()
            return
        QTimer.singleShot(100, check)

    QTimer.singleShot(0, start)
    app.exec()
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
