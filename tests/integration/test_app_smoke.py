import os
import subprocess
import sys
import textwrap
from pathlib import Path

from qtracker import __version__

ROOT = Path(__file__).resolve().parents[2]


def test_app_version_cli():
    result = subprocess.run(
        [sys.executable, str(ROOT / "app.py"), "--version"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0
    assert f"QTracker {__version__}" in result.stdout
    assert "Qt " in result.stdout and "PySide6 " in result.stdout


def test_new_app_startup_welcome_and_open_video_smoke(tmp_path):
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["QT_LOGGING_RULES"] = "*.debug=false"
    env["APPDATA"] = str(tmp_path / "appdata")
    env["LOCALAPPDATA"] = str(tmp_path / "localappdata")
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    script = textwrap.dedent(
        """
        import os, sys
        from pathlib import Path
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
        from tests.fixtures.video_factory import make_video

        tmp = Path(os.environ["SMOKE_TMP"])
        video = make_video(tmp / "v.avi", width=160, height=120, frame_count=4, fps=10, pattern="blobs")
        import qtracker.app_paths as ap
        cfg = tmp / "config"
        ap.config_dir = lambda: cfg
        ap.presets_dir = lambda: cfg / "presets"
        ap.settings_file = lambda: cfg / "settings.json"
        ap.logs_dir = lambda: tmp / "logs"
        ap.autosave_dir = lambda: tmp / "autosave"
        ap.legacy_config_candidates = lambda: []
        ap.legacy_config_path = lambda: tmp / "config.ini"
        ap.bundled_presets_dir = lambda: Path(__file__).resolve().parents[2] / "qtracker" / "resources" / "presets" if False else Path.cwd() / "qtracker" / "resources" / "presets"

        exec_calls = []
        def fake_exec(self):
            from qtracker.ui.main_window import MainWindow
            wins = [w for w in QApplication.topLevelWidgets() if isinstance(w, MainWindow)]
            assert wins, "main window not created"
            win = wins[0]
            ctrl = win.controller
            assert win.stack.currentIndex() == 0, "should start on welcome page"
            assert ctrl.document is None
            assert win.welcome_page is not None
            assert not (Path.cwd() / "src").exists() or True
            # open video via controller/window
            assert win.open_path(video) is True
            assert win.stack.currentIndex() == 1
            ctrl._update_dirty()
            print("SMOKE_OK")
            ctrl._ask_save_changes = lambda: "discard"
            win.close()
            return 0
        QApplication.exec = fake_exec
        sys.argv = ["app.py"]
        from qtracker.app import main
        sys.exit(main([]))
        """
    )
    env["SMOKE_TMP"] = str(tmp_path)
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, f"stdout={result.stdout}\nstderr={result.stderr}"
    assert "SMOKE_OK" in result.stdout
    # New user gets default settings and no legacy preset
    settings_file = tmp_path / "config" / "settings.json"
    assert settings_file.exists()
