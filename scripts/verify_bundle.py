"""Verify a built QTracker bundle (resources, Qt plugins, FFmpeg libs, translations)."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


def _find(bundle: Path, pattern: str) -> list[Path]:
    return list(bundle.rglob(pattern))


def verify_bundle(bundle_dir: str | Path, *, exe: str | Path | None = None, run_executable: bool = True) -> list[str]:
    bundle = Path(bundle_dir)
    problems: list[str] = []
    if not bundle.is_dir():
        return [f"bundle directory does not exist: {bundle}"]
    # presets
    preset_dir_candidates = [
        bundle / "qtracker_assets" / "presets",
        bundle / "resources" / "presets",
    ]
    presets_ok = any((d / "default.json").is_file() for d in preset_dir_candidates) or bool(
        [p for p in _find(bundle, "default.json") if "presets" in p.parts]
    )
    if not presets_ok:
        problems.append("missing bundled presets (qtracker_assets/presets/default.json)")
    # translations
    if not _find(bundle, "qtracker_en.qm"):
        problems.append("missing translation file translations/qtracker_en.qm")
    for qt_translation in ("qtbase_en.qm", "qtbase_zh_CN.qm"):
        if not _find(bundle, qt_translation):
            problems.append(f"missing Qt base translation file {qt_translation}")
    # sample video
    if not _find(bundle, "sample.mp4"):
        problems.append("missing bundled sample video qtracker_assets/samples/sample.mp4")
    # icons
    if not (_find(bundle, "favicon.ico") or _find(bundle, "about.png") or _find(bundle, "cursor-default.png")):
        problems.append("missing application icons/resources")
    # Qt platform plugin
    platform_files = []
    for platform_dir in bundle.rglob("platforms"):
        if platform_dir.is_dir():
            platform_files.extend([p for p in platform_dir.iterdir() if p.is_file()])
    if not platform_files:
        problems.append("missing Qt platform plugin directory (platforms/)")
    # FFmpeg shared libraries
    ffmpeg_libs = [
        p
        for p in bundle.rglob("*")
        if p.is_file()
        and "avcodec" in p.name.lower()
        and (p.suffix.lower() in (".dll", ".dylib", ".so", ".pyd") or ".so" in p.suffixes)
    ]
    if not ffmpeg_libs:
        problems.append("missing FFmpeg/PyAV libraries (avcodec dll/dylib/so)")
    # Qt dynamic libraries and license texts (LGPL compliance)
    qt_names = (
        "Qt6Core.dll",
        "Qt6Gui.dll",
        "Qt6Widgets.dll",
        "QtCore.framework",
        "QtGui.framework",
        "QtWidgets.framework",
        "libQt6Core.so",
        "libQt6Gui.so",
    )
    qt_libs = _find(bundle, "Qt6Core.dll") or _find(bundle, "QtCore.framework") or _find(bundle, "libQt6Core.so*")
    if not qt_libs:
        problems.append("missing dynamically linked Qt libraries (Qt6Core/QtCore framework/libQt6Core)")
    if not any(_find(bundle, name) for name in qt_names):
        problems.append("missing Qt GUI/Widgets shared libraries")
    license_files = [
        p
        for p in bundle.rglob("*")
        if p.is_file() and ("license" in p.name.lower() or "lgpl" in p.name.lower() or "gpl" in p.name.lower())
    ]
    if not license_files:
        problems.append("missing Qt LGPL/GPL license texts")
    # licenses
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        if not _find(bundle, name):
            problems.append(f"missing {name}")
    # executable smoke checks
    if exe is not None:
        exe_path = Path(exe)
        if not exe_path.is_absolute():
            exe_path = bundle / exe_path
        if not exe_path.is_file():
            problems.append(f"executable not found: {exe_path}")
        else:
            try:
                data = exe_path.read_bytes()
                if exe_path.suffix.lower() == ".exe" and b"Qt6Core.dll" not in data:
                    problems.append("Windows executable does not reference Qt6Core.dll dynamically")
                elif sys.platform == "darwin" and b"QtCore.framework" not in data:
                    problems.append("macOS executable does not dynamically link QtCore.framework")
            except OSError as exc:
                problems.append(f"cannot inspect executable Qt linkage: {exc}")
        if exe_path.is_file() and run_executable:
            env = dict(os.environ)
            env.setdefault("QT_QPA_PLATFORM", "offscreen")
            for flag, expect in (("--version", "QTracker"), ("--smoke-test", "SMOKE_OK")):
                try:
                    proc = subprocess.run(
                        [str(exe_path), flag],
                        cwd=str(exe_path.parent),
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=60,
                    )
                except Exception as exc:
                    problems.append(f"{flag} failed to run: {exc}")
                    continue
                output = (proc.stdout or "") + (proc.stderr or "")
                if proc.returncode != 0:
                    problems.append(f"{flag} exited with code {proc.returncode}: {output.strip()[:300]}")
                elif expect not in output:
                    problems.append(f"{flag} output did not contain {expect!r}: {output.strip()[:300]}")
    return problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Verify a QTracker build bundle")
    parser.add_argument("bundle_dir", nargs="?", default=".", help="bundle/install directory")
    parser.add_argument("--exe", default=None, help="path to QTracker executable (relative to bundle or absolute)")
    parser.add_argument("--skip-run", action="store_true", help="skip running --version/--smoke-test")
    parser.add_argument("--json", action="store_true", help="emit JSON verification summary")
    args = parser.parse_args(argv)
    problems = verify_bundle(args.bundle_dir, exe=args.exe, run_executable=not args.skip_run)
    summary = {"bundle": str(Path(args.bundle_dir).resolve()), "ok": not problems, "problems": problems}
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        if problems:
            print(f"VERIFY FAILED ({len(problems)} problems)")
            for problem in problems:
                print(f" - {problem}")
        else:
            print(f"VERIFY OK: {summary['bundle']}")
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
