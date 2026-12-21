import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CORE_DIR = ROOT / "qtracker" / "core"
FORBIDDEN = re.compile(r"^\s*(?:from|import)\s+(?:PySide6|PyQt\d?|qtpy)\b", re.MULTILINE)


def test_core_sources_do_not_import_qt():
    offenders = []
    for path in CORE_DIR.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if FORBIDDEN.search(text):
            offenders.append(str(path.relative_to(ROOT)))
    assert offenders == [], f"core files must not import Qt: {offenders}"


def test_importing_core_does_not_load_qt_modules():
    script = """
import sys
import qtracker.core
import qtracker.core.models
import qtracker.core.params
import qtracker.core.timebase
import qtracker.core.video
import qtracker.core.project
import qtracker.core.config
for name in list(sys.modules):
    if name.startswith(("PySide6", "PyQt", "qtpy")):
        raise SystemExit(f"Qt module imported: {name}")
print("CORE_NO_QT_OK")
"""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, f"stdout={result.stdout}\nstderr={result.stderr}"
    assert "CORE_NO_QT_OK" in result.stdout
