"""Update Qt .ts files with pyside6-lupdate and compile .qm files with lrelease."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON_FILES = [str(ROOT / "qtracker")]
TS_FILE = ROOT / "translations" / "qtracker_en.ts"
RESOURCE_QM = ROOT / "qtracker" / "resources" / "translations" / "qtracker_en.qm"


def _tool(name: str) -> str:
    exe = shutil.which(name) or shutil.which(name + ".exe")
    if exe:
        return exe
    script_dirs = [Path(sys.executable).parent]
    resolved_dir = Path(sys.executable).resolve().parent
    if resolved_dir not in script_dirs:
        script_dirs.append(resolved_dir)
    for script_dir in script_dirs:
        for suffix in (".exe", ""):
            candidate = script_dir / (name + suffix)
            if candidate.exists():
                return str(candidate)
    raise FileNotFoundError(f"找不到 Qt 工具: {name}（请确保已安装 PySide6）")


def update_translations(*, compile_only: bool = False) -> int:
    translations = ROOT / "translations"
    translations.mkdir(parents=True, exist_ok=True)
    if not compile_only:
        lupdate = _tool("pyside6-lupdate")
        cmd = [
            lupdate,
            "-extensions",
            "py",
            "-locations",
            "none",
            "-source-language",
            "zh_CN",
            "-target-language",
            "en_US",
            *PYTHON_FILES,
            "-ts",
            str(TS_FILE),
        ]
        result = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True)
        if result.returncode != 0:
            sys.stderr.write(result.stdout + "\n" + result.stderr + "\n")
            return result.returncode
    lrelease = _tool("pyside6-lrelease")
    qm_path = translations / "qtracker_en.qm"
    result = subprocess.run(
        [lrelease, str(TS_FILE), "-qm", str(qm_path)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        sys.stderr.write(result.stdout + "\n" + result.stderr + "\n")
        return result.returncode
    RESOURCE_QM.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(qm_path, RESOURCE_QM)
    print(f"Translations compiled: {qm_path} -> {RESOURCE_QM}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Update and compile QTracker translations")
    parser.add_argument("--compile-only", action="store_true", help="Skip lupdate, only run lrelease")
    args = parser.parse_args(argv)
    try:
        return update_translations(compile_only=args.compile_only)
    except FileNotFoundError as exc:
        sys.stderr.write(str(exc) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
