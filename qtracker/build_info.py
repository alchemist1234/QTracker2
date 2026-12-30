"""Aggregate version and dependency build information for About/CLI."""

from __future__ import annotations

import platform
import sys
from pathlib import Path


def _read_build_module() -> dict:
    try:
        from qtracker import _build_info

        return {
            "build_sha": getattr(_build_info, "BUILD_SHA", "unknown") or "unknown",
            "build_time": getattr(_build_info, "BUILD_TIME", "unknown") or "unknown",
            "build_channel": getattr(_build_info, "BUILD_CHANNEL", "dev") or "dev",
        }
    except Exception:
        return {"build_sha": "unknown", "build_time": "unknown", "build_channel": "dev"}


def _av_versions() -> tuple[str, dict]:
    try:
        import av

        return str(getattr(av, "__version__", "unknown")), dict(getattr(av, "library_versions", {}))
    except Exception:
        return "unknown", {}


def _qt_versions() -> tuple[str, str]:
    try:
        from PySide6 import __version__ as pyside_version
        from PySide6.QtCore import qVersion

        return str(qVersion()), str(pyside_version)
    except Exception:
        return "unknown", "unknown"


def get_build_info() -> dict:
    from qtracker import __version__

    qt_version, pyside_version = _qt_versions()
    av_version, ffmpeg_versions = _av_versions()
    meta = _read_build_module()
    return {
        "version": __version__,
        "build_sha": meta["build_sha"],
        "build_time": meta["build_time"],
        "build_channel": meta["build_channel"],
        "qt_version": qt_version,
        "pyside6_version": pyside_version,
        "python_version": sys.version.split()[0],
        "platform": platform.platform(),
        "av_version": av_version,
        "ffmpeg_versions": ffmpeg_versions,
    }


def version_line() -> str:
    info = get_build_info()
    return (
        f"QTracker {info['version']} (build {info['build_sha']}, "
        f"Qt {info['qt_version']}, PySide6 {info['pyside6_version']})"
    )


def bundled_resource_root() -> Path:
    """Locate bundled resources in source tree or in a Nuitka distribution."""
    pkg = Path(__file__).resolve().parent
    for candidate in (pkg / "resources", pkg.parent / "qtracker_assets"):
        if candidate.is_dir():
            return candidate
    return pkg / "resources"


def resource_file(*parts: str) -> Path | None:
    """Find a packaged or repository documentation/license resource."""
    pkg = Path(__file__).resolve().parent
    root = pkg.parent
    candidates = [
        bundled_resource_root() / Path(*parts),
        root / Path(*parts),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None
