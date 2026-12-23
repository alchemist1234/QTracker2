"""Platform application directories based on QStandardPaths."""

from __future__ import annotations

import logging
import os
import shutil
import sys
from pathlib import Path

from PySide6.QtCore import QStandardPaths

logger = logging.getLogger(__name__)
APP_NAME = "QTracker"


def _standard_location(location: QStandardPaths.StandardLocation) -> Path:
    value = QStandardPaths.writableLocation(location)
    if value:
        return Path(value)
    return Path.home() / ".qtracker"


def _ensure_app_named(base: Path) -> Path:
    if base.name.lower() == APP_NAME.lower():
        return base
    return base / APP_NAME


def config_dir() -> Path:
    return _ensure_app_named(_standard_location(QStandardPaths.StandardLocation.AppConfigLocation))


def presets_dir() -> Path:
    return config_dir() / "presets"


def settings_file() -> Path:
    return config_dir() / "settings.json"


def logs_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Logs" / APP_NAME
    return _ensure_app_named(_standard_location(QStandardPaths.StandardLocation.AppLocalDataLocation)) / "logs"


def autosave_dir() -> Path:
    return _ensure_app_named(_standard_location(QStandardPaths.StandardLocation.AppLocalDataLocation)) / "autosave"


def cache_dir() -> Path:
    return _ensure_app_named(_standard_location(QStandardPaths.StandardLocation.CacheLocation))


def updates_dir() -> Path:
    return cache_dir() / "updates"


def bundled_presets_dir() -> Path:
    return Path(__file__).resolve().parent / "resources" / "presets"


def samples_dir() -> Path:
    return Path(__file__).resolve().parent / "resources" / "samples"


def bundled_sample_video() -> Path | None:
    root = Path(__file__).resolve().parent / "resources"
    candidates = [
        root / "samples" / "sample.mp4",
        root / "sample.mp4",
        root / "sample.avi",
        root / "sample.webm",
        root / "example.mp4",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def translations_dir() -> Path:
    return Path(__file__).resolve().parent / "resources" / "translations"


def user_guide_path(language: str | None = None) -> Path | None:
    if language is None:
        try:
            from qtracker.i18n import current_language
            language = current_language()
        except Exception:
            language = "zh_CN"
    try:
        from qtracker.i18n import resolve_language
        resolved = resolve_language(language)
    except Exception:
        resolved = "en" if str(language).lower().startswith("en") else "zh_CN"
    names = ("user-guide.en.md", "user-guide.md") if resolved == "en" else ("user-guide.md",)
    pkg = Path(__file__).resolve().parent
    for directory in (pkg / "resources" / "docs", pkg.parent / "docs"):
        for name in names:
            candidate = directory / name
            if candidate.is_file():
                return candidate
    return None


def third_party_notices_path() -> Path | None:
    pkg = Path(__file__).resolve().parent
    for candidate in (
        pkg / "resources" / "THIRD_PARTY_NOTICES.md",
        pkg.parent / "THIRD_PARTY_NOTICES.md",
    ):
        if candidate.is_file():
            return candidate
    return None


# ----- compatibility aliases -------------------------------------------------
app_config_dir = config_dir
app_log_dir = logs_dir


def config_path() -> Path:
    return config_dir() / "config.ini"


def log_file_path() -> Path:
    return logs_dir() / "qtracker.log"


# ----- legacy v3.0 path compatibility helpers --------------------------------
def config_path_in(directory: str | Path) -> Path:
    return Path(directory) / "config.ini"


def log_file_in(directory: str | Path) -> Path:
    return Path(directory) / "qtracker.log"


def legacy_config_path() -> Path:
    return Path.cwd() / "config.ini"


def legacy_config_candidates() -> list[Path]:
    """Candidate old INI files (v3.0 AppData copy without org layer, current config, cwd)."""
    candidates = [
        config_dir() / "config.ini",
        config_dir().parent / "config.ini",
        legacy_config_path(),
    ]
    seen: set[str] = set()
    result: list[Path] = []
    for path in candidates:
        key = os.path.abspath(str(path))
        if key in seen:
            continue
        seen.add(key)
        result.append(path)
    return result


def migrate_legacy_config(target_path: Path, legacy_path: Path) -> bool:
    target_path = Path(target_path)
    legacy_path = Path(legacy_path)
    if target_path.exists() or not legacy_path.is_file():
        return False
    target_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = target_path.with_name(target_path.name + ".migrating")
    try:
        shutil.copyfile(legacy_path, temp_path)
        os.replace(temp_path, target_path)
    finally:
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                logger.warning("无法清理配置迁移临时文件: %s", temp_path)
    logger.info("已将旧配置迁移到: %s (来源: %s)", target_path, legacy_path)
    return True
