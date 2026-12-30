"""v3.5 release/packaging/i18n/CLI acceptance tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from qtracker import __version__, app_paths
from qtracker.core.errors import ExportError, ProjectVersionError, QTrackerError
from tests.fixtures.video_factory import make_video

ROOT = Path(__file__).resolve().parents[2]


def _run(args, *, env=None, timeout=60):
    merged = dict(os.environ)
    if env:
        merged.update(env)
    return subprocess.run(args, cwd=str(ROOT), env=merged, capture_output=True, text=True, timeout=timeout)


def test_version_single_source():
    import tomllib

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert __version__
    assert pyproject["project"]["version"] == __version__
    iss = (ROOT / "packaging/windows/QTracker.iss").read_text(encoding="utf-8")
    assert f'#define AppVersion "{__version__}"' in iss
    plist = (ROOT / "packaging/macos/Info.plist.template").read_text(encoding="utf-8")
    assert "CFBundleShortVersionString" not in plist and "CFBundleVersion" not in plist
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"QTracker-Setup-{__version__}.exe" in readme
    assert f"QTracker-{__version__}-arm64.dmg" in readme
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    top_version_heading = next(line for line in changelog.splitlines() if line.startswith("## "))
    assert top_version_heading.startswith(f"## v{__version__}")
    release = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert "tag == 'v' + qtracker.__version__" in release
    build_script = (ROOT / "scripts/build.py").read_text(encoding="utf-8")
    assert "from qtracker import __version__" in build_script
    update_module = (ROOT / "qtracker/core/update.py").read_text(encoding="utf-8")
    assert "from qtracker import __version__" in update_module


def test_build_info_fields():
    from qtracker.build_info import get_build_info, version_line

    info = get_build_info()
    for key in ("version", "build_sha", "qt_version", "pyside6_version", "python_version", "av_version"):
        assert key in info
    line = version_line()
    assert line.startswith(f"QTracker {__version__}")
    assert "Qt " in line and "PySide6 " in line


def test_error_codes_and_dict():
    err = ProjectVersionError("newer", context={"found": 9})
    assert isinstance(err, QTrackerError)
    assert err.code == "project_version_too_new"
    payload = err.to_dict()
    assert payload["code"] == err.code
    assert payload["context"] == {"found": 9}
    export_err = ExportError("missing encoder", code="export_encoder_missing", context={"codec": "libx264"})
    assert export_err.code == "export_encoder_missing"


def test_app_version_and_unknown_arg(tmp_path):
    env = {"QT_QPA_PLATFORM": "offscreen", "APPDATA": str(tmp_path / "a"), "LOCALAPPDATA": str(tmp_path / "l")}
    version = _run([sys.executable, "app.py", "--version"], env=env)
    assert version.returncode == 0
    assert f"QTracker {__version__}" in version.stdout
    assert "smoke" not in version.stdout.lower()
    unknown = _run([sys.executable, "app.py", "--no-such-option"], env=env)
    assert unknown.returncode == 2


def test_app_smoke_test(tmp_path):
    env = {
        "QT_QPA_PLATFORM": "offscreen",
        "APPDATA": str(tmp_path / "appdata"),
        "LOCALAPPDATA": str(tmp_path / "localappdata"),
        "QT_LOGGING_RULES": "*.debug=false",
    }
    result = _run([sys.executable, "app.py", "--smoke-test"], env=env, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "SMOKE_OK" in result.stdout


def test_cli_import_does_not_load_qt():
    script = (
        "import sys, qtracker.cli; "
        "assert not any(m.startswith('PySide6') for m in sys.modules), [m for m in sys.modules if m.startswith('PySide6')]"
    )
    result = _run([sys.executable, "-c", script])
    assert result.returncode == 0, result.stdout + result.stderr


def test_cli_analyze_project_export_and_exit_codes(tmp_path):
    video = make_video(tmp_path / "clip.avi", width=160, height=120, frame_count=8, fps=10, pattern="blobs")
    project = tmp_path / "out.qtrk"
    csv_path = tmp_path / "out.csv"
    result = _run(
        [
            sys.executable,
            "-m",
            "qtracker.cli",
            "analyze",
            str(video),
            "--frames",
            "1-6",
            "--scale",
            "2.0",
            "--fps",
            "10",
            "--project",
            str(project),
            "--out",
            str(csv_path),
            "--quiet",
        ]
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert project.is_file() and csv_path.is_file()
    header = csv_path.read_text(encoding="utf-8-sig").splitlines()[0]
    assert "x_um" in header and "speed_um_s" in header and header.startswith("track_id,frame")
    json_path = tmp_path / "out.json"
    exported = _run(
        [
            sys.executable,
            "-m",
            "qtracker.cli",
            "export-data",
            str(project),
            "--format",
            "json",
            "--out",
            str(json_path),
            "--quiet",
        ]
    )
    assert exported.returncode == 0, exported.stdout + exported.stderr
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 1
    assert payload["units"]["space"] == "um"
    assert len(payload["tracks"]) >= 1
    bad_range = _run([sys.executable, "-m", "qtracker.cli", "analyze", str(video), "--frames", "5-1", "--quiet"])
    assert bad_range.returncode == 2
    missing = _run([sys.executable, "-m", "qtracker.cli", "analyze", str(tmp_path / "missing.mp4"), "--quiet"])
    assert missing.returncode == 3
    bad_out = _run(
        [sys.executable, "-m", "qtracker.cli", "analyze", str(video), "--out", str(tmp_path / "out.xyz"), "--quiet"]
    )
    assert bad_out.returncode == 2


def test_sample_video_resource_and_welcome():
    sample = app_paths.bundled_sample_video()
    assert sample is not None and sample.is_file()
    assert sample.stat().st_size <= 2 * 1024 * 1024
    from qtracker.core.video.source import create_source
    from qtracker.engine.source_factory import ensure_frame_count

    source = create_source(sample)
    try:
        meta = source.meta
        assert (meta.width, meta.height) == (640, 360)
        assert float(meta.fps) == pytest.approx(30.0)
        assert ensure_frame_count(source) == 90
    finally:
        source.close()
    assert app_paths.samples_dir().is_dir()
    assert app_paths.translations_dir().is_dir()


def test_i18n_resources_compiled_and_translated():
    ts = ROOT / "translations" / "qtracker_en.ts"
    qm = ROOT / "translations" / "qtracker_en.qm"
    res_qm = ROOT / "qtracker" / "resources" / "translations" / "qtracker_en.qm"
    assert ts.is_file() and qm.is_file() and res_qm.is_file()
    tree = ET.parse(ts)
    messages = tree.getroot().findall(".//message")
    assert len(messages) >= 300
    for message in messages:
        tr = message.find("translation")
        assert tr is not None
        assert tr.attrib.get("type") != "unfinished"
        assert (tr.text or "").strip(), f"untranslated: {message.find('source').text}"
    compiled = _run([sys.executable, "scripts/update_translations.py", "--compile-only"])
    assert compiled.returncode == 0, compiled.stdout + compiled.stderr
    assert (ROOT / "translations" / "qt" / "qtbase_zh_CN.qm").is_file()


def test_english_translation_installed():
    from PySide6.QtCore import QCoreApplication

    from qtracker.i18n import install_translators, resolve_language

    app = QCoreApplication.instance() or QCoreApplication([])
    assert resolve_language("en_US") == "en"
    assert resolve_language("zh_CN") == "zh_CN"
    install_translators(app, "en")
    assert app.translate("MainWindow", "文件") == "File"
    install_translators(app, "zh_CN")


def test_docs_licenses_and_images_exist():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "readme/main.png" not in readme
    for rel in (
        "docs/user-guide.md",
        "docs/formats.md",
        "docs/dev/architecture.md",
        "docs/dev/release.md",
        "docs/dev/glossary.md",
        "docs/benchmarks/v3.5.md",
        "THIRD_PARTY_NOTICES.md",
        "LICENSE",
        "CHANGELOG.md",
    ):
        path = ROOT / rel
        assert path.is_file() and path.stat().st_size > 100, rel
    for image in ("docs/images/main.png", "docs/images/results.png", "docs/images/settings.png"):
        path = ROOT / image
        assert path.is_file() and path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        assert image in readme
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    for name in (
        "PySide6",
        "Qt",
        "OpenCV",
        "NumPy",
        "SciPy",
        "PyAV",
        "FFmpeg",
        "Pydantic",
        "openpyxl",
        "Inno Setup",
        "LGPL",
    ):
        assert name in notices
    assert app_paths.user_guide_path() is not None and app_paths.user_guide_path().is_file()
    assert app_paths.third_party_notices_path() is not None and app_paths.third_party_notices_path().is_file()


def test_packaging_files_and_build_dry_run(tmp_path):
    iss = (ROOT / "packaging/windows/QTracker.iss").read_text(encoding="utf-8")
    assert "AppId=" in iss and "PrivilegesRequired=lowest" in iss
    assert "QTracker.Project" in iss and "Applications\\QTracker.exe\\SupportedTypes" in iss
    assert "UninstallDelete" in iss and "{app}" in iss
    assert "SignTool=" in iss
    for rel in (
        "scripts/build.py",
        "scripts/build_windows.ps1",
        "scripts/build_macos.sh",
        "scripts/verify_bundle.py",
        "scripts/verify_windows.ps1",
        "packaging/windows/QTracker.iss",
        "packaging/windows/ChineseSimplified.isl",
        "packaging/macos/Info.plist.template",
        "packaging/macos/entitlements.plist",
        "packaging/macos/sign_notarize.sh",
        "packaging/macos/verify_macos.sh",
        "packaging/pyinstaller/qtracker.spec",
        "resources/favicon.icns",
        "requirements-build.txt",
        ".github/workflows/ci.yml",
        ".github/workflows/release.yml",
    ):
        assert (ROOT / rel).is_file(), rel
    release = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert "windows-latest" in release and "macos-15" in release and "SHA256SUMS.txt" in release
    assert "release-assets" in release
    dry = _run([sys.executable, "scripts/build.py", "--dry-run", "--output-dir", str(tmp_path / "dist")])
    assert dry.returncode == 0, dry.stdout + dry.stderr
    flags = ["--standalone", "--enable-plugin=pyside6", "--nofollow-import-to=PySide6.QtQml", "favicon"]
    flags.append("--windows-console-mode=disable" if sys.platform == "win32" else "--macos-create-app-bundle")
    for flag in flags:
        assert flag in dry.stdout
    assert "=qtracker_assets" in dry.stdout


def test_verify_bundle_detects_missing_and_complete(tmp_path):
    from scripts.verify_bundle import verify_bundle

    bundle = tmp_path / "build"
    (bundle / "qtracker_assets" / "presets").mkdir(parents=True)
    (bundle / "qtracker_assets" / "presets" / "default.json").write_text("{}", encoding="utf-8")
    (bundle / "qtracker_assets" / "samples").mkdir(parents=True)
    (bundle / "qtracker_assets" / "samples" / "sample.mp4").write_bytes(b"mp4")
    (bundle / "translations" / "qt").mkdir(parents=True)
    (bundle / "translations" / "qtracker_en.qm").write_bytes(b"qm")
    (bundle / "translations" / "qt" / "qtbase_en.qm").write_bytes(b"qm")
    (bundle / "translations" / "qt" / "qtbase_zh_CN.qm").write_bytes(b"qm")
    (bundle / "platforms").mkdir()
    (bundle / "platforms" / "qwindows.dll").write_bytes(b"qt")
    (bundle / "Qt6Core.dll").write_bytes(b"Qt6Core.dll")
    (bundle / "Qt6Gui.dll").write_bytes(b"Qt6Gui.dll")
    (bundle / "Qt6Widgets.dll").write_bytes(b"Qt6Widgets.dll")
    (bundle / "licenses").mkdir()
    (bundle / "licenses" / "LGPLv3.txt").write_text("LGPL", encoding="utf-8")
    (bundle / "avcodec-61.dll").write_bytes(b"ffmpeg")
    (bundle / "resources").mkdir()
    (bundle / "resources" / "favicon.ico").write_bytes(b"ico")
    (bundle / "LICENSE").write_text("MIT", encoding="utf-8")
    (bundle / "THIRD_PARTY_NOTICES.md").write_text("notices", encoding="utf-8")
    assert verify_bundle(bundle, run_executable=False) == []
    # Missing executable should be reported
    problems = verify_bundle(bundle, exe="QTracker.exe", run_executable=False)
    assert any("executable not found" in p for p in problems)
    (bundle / "platforms" / "qwindows.dll").unlink()
    problems = verify_bundle(bundle, run_executable=False)
    assert any("Qt platform plugin" in p for p in problems)


def test_autotune_sample_video_particles_not_oversplit():
    from qtracker.core.detection import DetectionPipeline, autotune_parameters
    from qtracker.core.video.source import create_source

    sample = app_paths.bundled_sample_video()
    assert sample is not None
    source = create_source(sample)
    try:
        frame = source.read_frame(0).rgb
    finally:
        source.close()
    result = autotune_parameters([frame])
    assert result.profile.polarity == "bright_on_dark"
    dets = DetectionPipeline(result.params.detection).detect(frame, 0)
    assert len(dets.xs) == 7
    assert result.params.detection.invert is False
