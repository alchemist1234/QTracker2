from pathlib import Path

import pytest
from pydantic import ValidationError

from qtracker.core.config.schema import AppSettings, Preset
from qtracker.core.config.store import (
    delete_preset,
    list_presets,
    load_app_settings,
    load_preset,
    migrate_json_schema,
    save_app_settings,
    save_preset,
)
from qtracker.core.errors import ConfigError
from qtracker.core.params import AnalysisParams, DetectionMode, DetectionParams, DisplaySettings

BUNDLED_DIR = Path(__file__).resolve().parents[3] / "qtracker" / "resources" / "presets"


def test_app_settings_roundtrip_defaults_and_corrupt_backup(tmp_path):
    path = tmp_path / "settings.json"
    assert load_app_settings(path) == AppSettings()

    settings = AppSettings(
        language="en",
        theme="dark",
        cache_budget_mb=512,
        auto_analyze_on_open=True,
        window_geometry="abc",
    )
    save_app_settings(path, settings)
    assert load_app_settings(path) == settings

    path.write_text("{not valid json", encoding="utf-8")
    restored = load_app_settings(path)
    assert restored == AppSettings()
    assert (tmp_path / "settings.json.bak").exists()

    with pytest.raises(ConfigError):
        save_app_settings(path, {"not": "settings"})  # type: ignore[arg-type]


def test_preset_save_load_list_delete(tmp_path):
    presets_dir = tmp_path / "presets"
    preset = Preset(
        name="My Preset",
        description="desc",
        analysis=AnalysisParams(detection=DetectionParams(mode=DetectionMode.OTSU)),
        display=DisplaySettings(),
    )
    target = save_preset(presets_dir, "my-preset", preset)
    assert target == presets_dir / "my-preset.qpreset"
    assert load_preset(target) == preset

    infos = list_presets(presets_dir)
    assert len(infos) == 1
    info = infos[0]
    assert info.slug == "my-preset" and info.name == "My Preset" and info.builtin is False
    assert info.path == target

    delete_preset(presets_dir, "my-preset")
    assert list_presets(presets_dir) == []
    with pytest.raises(ConfigError):
        delete_preset(presets_dir, "my-preset")
    with pytest.raises(ConfigError):
        save_preset(presets_dir, "../escape", preset)
    with pytest.raises(ConfigError):
        save_preset(presets_dir, "bad/slug", preset)
    with pytest.raises(ConfigError):
        load_preset(tmp_path / "missing.qpreset")

    with pytest.raises(ValidationError):
        Preset(name="   ", analysis=AnalysisParams())
    with pytest.raises(ValidationError):
        Preset(name="", analysis=AnalysisParams())


def test_list_presets_bundled_user_override_and_corrupt(tmp_path):
    bundled = tmp_path / "bundled"
    user = tmp_path / "user"
    bundled.mkdir()
    user.mkdir()
    save_preset(bundled, "shared", Preset(name="Bundled Shared", analysis=AnalysisParams()))
    save_preset(bundled, "only-bundled", Preset(name="Bundled Only", analysis=AnalysisParams()))
    save_preset(user, "shared", Preset(name="User Shared", analysis=AnalysisParams()))
    save_preset(user, "user-only", Preset(name="User Only", analysis=AnalysisParams()))
    (user / "broken.qpreset").write_text("{bad", encoding="utf-8")
    (user / "future.qpreset").write_text('{"schema_version": 9, "name": "x"}', encoding="utf-8")

    infos = {info.slug: info for info in list_presets(user, bundled)}
    assert set(infos) == {"shared", "only-bundled", "user-only"}
    assert infos["shared"].builtin is False
    assert infos["shared"].name == "User Shared"
    assert infos["only-bundled"].builtin is True
    assert infos["user-only"].builtin is False
    assert list_presets(tmp_path / "does-not-exist") == []


def test_builtin_presets_are_valid():
    infos = list_presets(BUNDLED_DIR.parents[2] / "nonexistent_dir", BUNDLED_DIR)
    slugs = {info.slug for info in infos}
    assert {"default", "brightfield-microbeads", "legacy-gradient"} <= slugs
    assert all(info.builtin for info in infos)
    for info in infos:
        preset = load_preset(info.path)
        assert preset.name
    legacy = load_preset(BUNDLED_DIR / "legacy-gradient.json")
    assert legacy.analysis.detection.mode == DetectionMode.GRADIENT


def test_preset_version_and_schema_rejection(tmp_path):
    path = tmp_path / "bad.qpreset"
    path.write_text('{"schema_version": 2, "name": "future"}', encoding="utf-8")
    with pytest.raises(ConfigError):
        load_preset(path)
    path.write_text('{"schema_version": 1, "name": "no-extra", "extra": 1}', encoding="utf-8")
    with pytest.raises(ConfigError):
        load_preset(path)


def test_migrate_json_schema_placeholder():
    assert migrate_json_schema({"schema_version": 1, "a": 1}) == {"schema_version": 1, "a": 1}
    data = {"schema_version": 1, "a": 1}
    migrations = {1: lambda d: {**d, "schema_version": 2, "migrated": True}}
    migrated = migrate_json_schema(data, migrations, target_version=2)
    assert migrated == {"schema_version": 2, "a": 1, "migrated": True}
    with pytest.raises(ConfigError):
        migrate_json_schema({"schema_version": 3}, target_version=2)
    with pytest.raises(ConfigError):
        migrate_json_schema({"schema_version": 1}, {}, target_version=2)
    with pytest.raises(ConfigError):
        migrate_json_schema({"schema_version": 0})
    with pytest.raises(ConfigError):
        migrate_json_schema("not-a-dict")  # type: ignore[arg-type]
