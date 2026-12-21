"""End-to-end smoke test for the legacy MainWindow shell on the v3.3 canvas/controller stack."""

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
        frame_ok = window.canvas.image() is not None
        tracks = window.track_controller.track_set
        index_done = window.frame_provider.index is not None
        if meta is not None and meta.frame_count == 5 and frame_ok and len(tracks) > 0 and index_done and window.analysis_task_id is None:
            ids = tracks.ids()
            assert ids and min(ids) >= 1, f"unexpected particle ids: {ids}"
            assert window.canvas.display_list() is not None, "display list missing"
            assert window.ui.sl_frame.maximum() == 5 and window.ui.sl_frame.value() == 1
            assert window.canvas.display_list().primitives, "no primitives in display list"
            print("SMOKE_OK", ids)
            state["ok"] = True
            window.close()
            app.quit()
            return
        if time.time() > deadline:
            print("SMOKE_TIMEOUT", meta, frame_ok, len(tracks), index_done, window.analysis_task_id)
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
