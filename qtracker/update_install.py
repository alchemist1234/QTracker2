"""Schedule platform update helpers that install a downloaded package after exit (Qt-free)."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path

from qtracker.core.errors import UpdateError

logger = logging.getLogger(__name__)

WINDOWS_INSTALLER_ARGS = (
    "/SILENT",
    "/SUPPRESSMSGBOXES",
    "/NORESTART",
    "/CLOSEAPPLICATIONS",
)


def is_packaged_build() -> bool:
    """Return True when running from a frozen/compiled distribution."""
    return bool(getattr(sys, "frozen", False)) or "__compiled__" in globals()


def can_auto_install(*, system: str | None = None, packaged: bool | None = None) -> bool:
    """Whether this build/platform supports download + automatic installation."""
    platform_name = (system or sys.platform).lower()
    is_packaged = is_packaged_build() if packaged is None else bool(packaged)
    if not is_packaged:
        return False
    return platform_name.startswith("win") or platform_name == "darwin"


def _ps_quote(value: str | Path) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def build_windows_update_script(
    *,
    pid: int,
    installer_path: str | Path,
    relaunch_path: str | Path,
) -> str:
    """PowerShell helper that waits for QTracker to exit, installs silently and relaunches."""
    args = ", ".join(_ps_quote(arg) for arg in WINDOWS_INSTALLER_ARGS)
    lines = [
        "$ErrorActionPreference = 'SilentlyContinue'",
        f"$updatePid = {int(pid)}",
        "$deadline = (Get-Date).AddSeconds(60)",
        "while ((Get-Process -Id $updatePid -ErrorAction SilentlyContinue) -and ((Get-Date) -lt $deadline)) {",
        "    Start-Sleep -Milliseconds 500",
        "}",
        f"$installer = {_ps_quote(installer_path)}",
        f"Start-Process -FilePath $installer -ArgumentList @({args}) -Wait",
        "$relaunch = " + _ps_quote(relaunch_path),
        "Start-Process -FilePath $relaunch",
        "",
    ]
    return "\r\n".join(lines)


def _sh_quote(value: str | Path) -> str:
    text = str(value)
    return "'" + text.replace("'", "'\"'\"'") + "'"


def build_macos_update_script(
    *,
    pid: int,
    app_path: str | Path,
    dmg_path: str | Path,
) -> str:
    """Bash helper that waits for exit, mounts the dmg, replaces the .app and relaunches."""
    app = _sh_quote(app_path)
    dmg = _sh_quote(dmg_path)
    return "\n".join(
        [
            "#!/bin/bash",
            "set -u",
            f"PID={int(pid)}",
            f"APP={app}",
            f"DMG={dmg}",
            'DEADLINE=$(( $(date +%s) + 60 ))',
            'while kill -0 "$PID" 2>/dev/null && [ "$(date +%s)" -lt "$DEADLINE" ]; do sleep 0.5; done',
            'if kill -0 "$PID" 2>/dev/null; then exit 1; fi',
            'MOUNT="$(mktemp -d "${TMPDIR:-/tmp}/qtracker-update.XXXXXX")"',
            'if hdiutil attach -nobrowse -readonly -mountpoint "$MOUNT" "$DMG" >/dev/null 2>&1; then',
            '  SRC="$(find "$MOUNT" -maxdepth 1 -name \'*.app\' -print -quit 2>/dev/null)"',
            '  if [ -n "$SRC" ]; then',
            '    STAGED="${APP}.updating"',
            '    OLD="${APP}.old"',
            '    rm -rf "$STAGED" "$OLD"',
            '    if /usr/bin/ditto "$SRC" "$STAGED"; then',
            '      if mv "$APP" "$OLD"; then',
            '        if mv "$STAGED" "$APP"; then',
            '          rm -rf "$OLD"',
            '          xattr -dr com.apple.quarantine "$APP" >/dev/null 2>&1 || true',
            "        else",
            '          mv "$OLD" "$APP"',
            "        fi",
            "      else",
            '        rm -rf "$STAGED"',
            "      fi",
            "    fi",
            "  fi",
            '  hdiutil detach "$MOUNT" >/dev/null 2>&1 || true',
            "fi",
            'rmdir "$MOUNT" >/dev/null 2>&1 || true',
            'open "$APP"',
            "",
        ]
    )


def find_macos_app_bundle(executable: str | Path | None = None) -> Path | None:
    executable_path = Path(executable or sys.executable)
    for parent in (executable_path, *executable_path.parents):
        if parent.suffix.lower() == ".app":
            return parent
    return None


def _detached_flags() -> int:
    if os.name != "nt":
        return 0
    return int(getattr(subprocess, "DETACHED_PROCESS", 0)) | int(
        getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    )


def launch_update_install(
    archive_path: str | Path,
    *,
    system: str | None = None,
    executable: str | Path | None = None,
    pid: int | None = None,
    script_dir: str | Path | None = None,
    popen=None,
) -> bool:
    """Schedule installation of a downloaded update.

    Returns True when a helper was started (the caller should quit so it can
    replace/install the app). Returns False when the platform fallback opened
    the downloaded package for manual installation.
    """
    platform_name = (system or sys.platform).lower()
    archive = Path(archive_path)
    if not archive.is_file():
        raise UpdateError("更新安装包不存在", code="update_install_error")
    exe = Path(executable or sys.executable)
    target_dir = Path(script_dir) if script_dir is not None else archive.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    spawn = popen or subprocess.Popen
    current_pid = os.getpid() if pid is None else int(pid)

    if platform_name.startswith("win"):
        script = target_dir / "qtracker_update.ps1"
        content = build_windows_update_script(
            pid=current_pid,
            installer_path=archive,
            relaunch_path=exe,
        )
        try:
            script.write_text(content, encoding="utf-8-sig")
            spawn(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-WindowStyle",
                    "Hidden",
                    "-File",
                    str(script),
                ],
                creationflags=_detached_flags(),
                close_fds=True,
                cwd=str(target_dir),
            )
        except Exception as exc:
            logger.exception("启动 Windows 更新安装脚本失败: %s", script)
            raise UpdateError(f"无法启动更新安装程序：{exc}", code="update_install_error") from exc
        logger.info("已启动 Windows 更新安装脚本: %s", script)
        return True

    if platform_name == "darwin":
        app_bundle = find_macos_app_bundle(exe)
        if app_bundle is None or not os.access(app_bundle.parent, os.W_OK):
            logger.warning("无法自动替换当前 macOS 应用，改为打开安装镜像: %s", archive)
            spawn(["open", str(archive)], close_fds=True)
            return False
        script = target_dir / "qtracker_update.sh"
        try:
            script.write_text(
                build_macos_update_script(pid=current_pid, app_path=app_bundle, dmg_path=archive),
                encoding="utf-8",
            )
            spawn(
                ["/bin/bash", str(script)],
                start_new_session=True,
                close_fds=True,
                cwd=str(target_dir),
            )
        except Exception as exc:
            logger.exception("启动 macOS 更新安装脚本失败: %s", script)
            raise UpdateError(f"无法启动更新安装程序：{exc}", code="update_install_error") from exc
        logger.info("已启动 macOS 更新安装脚本: %s", script)
        return True

    raise UpdateError("当前平台不支持自动安装更新，请前往发布页下载安装包", code="update_unsupported")
