"""Tests for platform update installer helpers (no real processes are launched)."""

from __future__ import annotations

from pathlib import Path

import pytest

from qtracker.core.errors import UpdateError
from qtracker.update_install import (
    build_macos_update_script,
    build_windows_update_script,
    can_auto_install,
    find_macos_app_bundle,
    launch_update_install,
)


def test_can_auto_install_requires_packaged_supported_platform():
    assert can_auto_install(system="win32", packaged=True) is True
    assert can_auto_install(system="darwin", packaged=True) is True
    assert can_auto_install(system="win32", packaged=False) is False
    assert can_auto_install(system="linux", packaged=True) is False
    assert can_auto_install(system="linux", packaged=False) is False


def test_build_windows_update_script_contents():
    script = build_windows_update_script(
        pid=4242,
        installer_path=r"C:\Users\O'Brien\AppData\Local\QTracker-Setup-3.6.0.exe",
        relaunch_path=r"C:\Program Files\QTracker\QTracker.exe",
    )
    assert "$updatePid = 4242" in script
    assert "$processName" not in script
    assert "Get-Process -Id $updatePid" in script
    assert "C:\\Users\\O''Brien\\AppData\\Local\\QTracker-Setup-3.6.0.exe" in script
    assert "C:\\Program Files\\QTracker\\QTracker.exe" in script
    for flag in ("/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"):
        assert flag in script
    assert "Start-Process -FilePath $installer" in script
    assert "Start-Process -FilePath $relaunch" in script


def test_build_macos_update_script_contents():
    script = build_macos_update_script(
        pid=99,
        app_path="/Applications/QTracker.app",
        dmg_path="/tmp/QTracker-3.6.0-arm64.dmg",
    )
    assert "PID=99" in script
    assert "APP='/Applications/QTracker.app'" in script
    assert "DMG='/tmp/QTracker-3.6.0-arm64.dmg'" in script
    assert "kill -0" in script
    assert "DEADLINE=$(( $(date +%s) + 60 ))" in script
    assert "exit 1" in script
    assert "hdiutil attach" in script
    assert "/usr/bin/ditto" in script
    assert 'open "$APP"' in script


def test_find_macos_app_bundle():
    assert find_macos_app_bundle("/Applications/QTracker.app/Contents/MacOS/QTracker") == Path(
        "/Applications/QTracker.app"
    )
    assert find_macos_app_bundle("/usr/bin/python3") is None


def test_launch_update_install_windows_schedules_powershell(tmp_path):
    archive = tmp_path / "QTracker-Setup-3.6.0.exe"
    archive.write_bytes(b"installer")
    calls = []

    def fake_popen(args, **kwargs):
        calls.append((args, kwargs))
        return object()

    scheduled = launch_update_install(
        archive,
        system="win32",
        executable=tmp_path / "QTracker.exe",
        pid=1234,
        script_dir=tmp_path / "scripts",
        popen=fake_popen,
    )
    assert scheduled is True
    assert len(calls) == 1
    args, kwargs = calls[0]
    assert args[0] == "powershell.exe"
    assert "-File" in args
    script_path = Path(args[args.index("-File") + 1])
    assert script_path.is_file()
    content = script_path.read_text(encoding="utf-8-sig")
    assert "$updatePid = 1234" in content
    assert str(archive) in content
    assert str(tmp_path / "QTracker.exe") in content
    assert kwargs["cwd"] == str(tmp_path / "scripts")


def test_launch_update_install_macos_schedules_or_opens_dmg(tmp_path):
    dmg = tmp_path / "QTracker-3.6.0-arm64.dmg"
    dmg.write_bytes(b"dmg")
    bundle_exe = tmp_path / "QTracker.app" / "Contents" / "MacOS" / "QTracker"
    bundle_exe.parent.mkdir(parents=True)
    bundle_exe.write_bytes(b"exe")
    calls = []

    def fake_popen(args, **kwargs):
        calls.append((args, kwargs))
        return object()

    scheduled = launch_update_install(
        dmg,
        system="darwin",
        executable=bundle_exe,
        pid=77,
        script_dir=tmp_path / "scripts",
        popen=fake_popen,
    )
    assert scheduled is True
    args, _kwargs = calls[0]
    assert args[:2] == ["/bin/bash", str(tmp_path / "scripts" / "qtracker_update.sh")]
    script = (tmp_path / "scripts" / "qtracker_update.sh").read_text(encoding="utf-8")
    assert "PID=77" in script
    assert str(tmp_path / "QTracker.app") in script

    # A non-bundle executable falls back to opening the dmg for manual installation.
    plain_exe = tmp_path / "python"
    plain_exe.write_bytes(b"py")
    calls.clear()
    scheduled = launch_update_install(
        dmg,
        system="darwin",
        executable=plain_exe,
        popen=fake_popen,
        script_dir=tmp_path / "scripts2",
    )
    assert scheduled is False
    assert calls[0][0] == ["open", str(dmg)]


def test_launch_update_install_wraps_spawn_failure(tmp_path):
    archive = tmp_path / "QTracker-Setup-3.6.0.exe"
    archive.write_bytes(b"installer")

    def failing_popen(*args, **kwargs):
        raise OSError("spawn failed")

    with pytest.raises(UpdateError) as excinfo:
        launch_update_install(
            archive,
            system="win32",
            executable=tmp_path / "QTracker.exe",
            popen=failing_popen,
            script_dir=tmp_path / "scripts",
        )
    assert excinfo.value.code == "update_install_error"
    assert "spawn failed" in str(excinfo.value)


def test_launch_update_install_errors(tmp_path):
    with pytest.raises(UpdateError) as excinfo:
        launch_update_install(tmp_path / "missing.exe", system="win32", popen=lambda *a, **k: None)
    assert excinfo.value.code == "update_install_error"

    archive = tmp_path / "update.bin"
    archive.write_bytes(b"x")
    with pytest.raises(UpdateError) as excinfo:
        launch_update_install(archive, system="linux", popen=lambda *a, **k: None)
    assert excinfo.value.code == "update_unsupported"
