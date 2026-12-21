"""Platform application directories and legacy configuration migration."""

from __future__ import annotations

import logging
import os
import shutil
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


def app_config_dir() -> Path:
    """Directory for application configuration files."""
    return _ensure_app_named(
        _standard_location(QStandardPaths.StandardLocation.AppConfigLocation)
    )


def app_log_dir() -> Path:
    """Directory for application log files."""
    return _ensure_app_named(
        _standard_location(QStandardPaths.StandardLocation.AppLocalDataLocation)
    ) / "logs"


def config_path_in(config_dir: Path) -> Path:
    """Return the INI configuration path inside ``config_dir``."""
    return Path(config_dir) / "config.ini"


def log_file_in(log_dir: Path) -> Path:
    """Return the application log path inside ``log_dir``."""
    return Path(log_dir) / "qtracker.log"


def config_path() -> Path:
    return config_path_in(app_config_dir())


def log_file_path() -> Path:
    return log_file_in(app_log_dir())


def legacy_config_path() -> Path:
    """Path of the legacy config file next to the current working directory."""
    return Path.cwd() / "config.ini"


def migrate_legacy_config(target_path: Path, legacy_path: Path) -> bool:
    """Copy a legacy config file to ``target_path`` once.

    Returns True when a migration was performed. An existing target is never
    overwritten, and a missing legacy file is a no-op.
    """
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
