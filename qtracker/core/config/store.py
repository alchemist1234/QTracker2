"""JSON settings and preset file storage with atomic writes."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from pydantic import ValidationError

from qtracker.core.config.schema import AppSettings, Preset
from qtracker.core.errors import ConfigError

logger = logging.getLogger(__name__)

_SLUG_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
PRESET_SUFFIX = ".qpreset"


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=str(path.parent), prefix=".tmp-", delete=False
        ) as tmp:
            temp_path = Path(tmp.name)
            tmp.write(payload)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(temp_path, path)
        temp_path = None
    finally:
        if temp_path is not None and temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass


def load_app_settings(path: str | Path) -> AppSettings:
    """Load settings JSON; missing file -> defaults; corrupt file -> backup + defaults."""
    path = Path(path)
    if not path.exists():
        return AppSettings()
    try:
        text = path.read_text(encoding="utf-8")
        raw = json.loads(text)
        if isinstance(raw, dict):
            version = raw.get("schema_version", 1)
            if isinstance(version, bool) or not isinstance(version, int) or version != 1:
                raise ConfigError(f"不支持的设置 schema_version: {version!r}")
        return AppSettings.model_validate(raw)
    except Exception as exc:
        logger.warning("应用设置文件损坏，已备份并使用默认设置: %s (%s)", path, exc)
        backup = path.with_name(path.name + ".bak")
        try:
            shutil.copyfile(path, backup)
        except OSError:
            logger.warning("无法备份损坏的设置文件: %s", path)
        return AppSettings()


def save_app_settings(path: str | Path, settings: AppSettings) -> None:
    if not isinstance(settings, AppSettings):
        raise ConfigError("save_app_settings 需要 AppSettings")
    payload = settings.model_dump_json(indent=2).encode("utf-8")
    _atomic_write_bytes(Path(path), payload)


@dataclass(frozen=True)
class PresetInfo:
    slug: str
    name: str
    description: str
    builtin: bool
    path: Path


def _validate_slug(slug: str) -> str:
    if not isinstance(slug, str) or not _SLUG_PATTERN.fullmatch(slug) or ".." in slug:
        raise ConfigError(f"无效的预设标识(slug): {slug!r}")
    return slug


def migrate_json_schema(
    data: dict,
    migrations: dict[int, Callable[[dict], dict]] | None = None,
    *,
    target_version: int = 1,
) -> dict:
    """Apply sequential migrations keyed by the current schema_version."""
    if not isinstance(data, dict):
        raise ConfigError("待迁移的数据必须是 JSON 对象")
    migrations = migrations or {}
    version = data.get("schema_version", 1)
    if not isinstance(version, int) or version < 1:
        raise ConfigError(f"无效的 schema_version: {version!r}")
    if version > target_version:
        raise ConfigError(f"不支持的 schema_version={version}（当前支持 {target_version}）")
    current = dict(data)
    while version < target_version:
        migration = migrations.get(version)
        if migration is None:
            raise ConfigError(f"缺少 schema_version={version} 的迁移函数")
        current = migration(current)
        new_version = current.get("schema_version")
        if not isinstance(new_version, int) or new_version <= version:
            raise ConfigError(f"schema 迁移 {version} 未提升 schema_version")
        version = new_version
    return current


def load_preset(path: str | Path) -> Preset:
    path = Path(path)
    if not path.is_file():
        raise ConfigError(f"预设文件不存在: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ConfigError(f"预设文件解析失败: {path} ({exc})", cause=exc) from exc
    if isinstance(raw, dict):
        version = raw.get("schema_version", 1)
        if not isinstance(version, int) or version < 1:
            raise ConfigError(f"预设 schema_version 无效: {version!r}")
        if version > 1:
            raise ConfigError(f"预设由更新版本创建（schema_version={version}）")
    try:
        return Preset.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(f"预设内容校验失败: {path} ({exc})", cause=exc) from exc


def save_preset(presets_dir: str | Path, slug: str, preset: Preset) -> Path:
    slug = _validate_slug(slug)
    if not isinstance(preset, Preset):
        raise ConfigError("save_preset 需要 Preset 对象")
    target = Path(presets_dir) / f"{slug}{PRESET_SUFFIX}"
    payload = preset.model_dump_json(indent=2).encode("utf-8")
    _atomic_write_bytes(target, payload)
    return target


def delete_preset(presets_dir: str | Path, slug: str) -> None:
    slug = _validate_slug(slug)
    target = Path(presets_dir) / f"{slug}{PRESET_SUFFIX}"
    if not target.is_file():
        raise ConfigError(f"预设不存在或为内置预设，无法删除: {slug}")
    target.unlink()


def list_presets(
    presets_dir: str | Path, bundled_dir: str | Path | None = None
) -> list[PresetInfo]:
    collected: dict[str, PresetInfo] = {}

    def scan(directory: Path, builtin: bool) -> None:
        if not directory.is_dir():
            return
        patterns = [f"*{PRESET_SUFFIX}"]
        if builtin:
            patterns.append("*.json")
        paths = sorted({path for pattern in patterns for path in directory.glob(pattern)})
        for path in paths:
            slug = path.stem
            try:
                preset = load_preset(path)
            except ConfigError as exc:
                logger.warning("跳过无效预设文件: %s (%s)", path, exc)
                continue
            collected[slug] = PresetInfo(
                slug=slug,
                name=preset.name,
                description=preset.description,
                builtin=builtin,
                path=path,
            )

    if bundled_dir is not None:
        scan(Path(bundled_dir), True)
    scan(Path(presets_dir), False)
    return sorted(
        collected.values(),
        key=lambda info: (0 if info.builtin else 1, info.name.casefold(), info.slug),
    )
