from pathlib import Path

from qtracker import app_paths, build_info


def test_bundled_resource_root_finds_packaged_assets(tmp_path, monkeypatch):
    pkg = tmp_path / "qtracker"
    pkg.mkdir()
    (pkg / "resources").mkdir()
    monkeypatch.setattr(build_info, "__file__", str(pkg / "build_info.py"))
    assert build_info.bundled_resource_root() == pkg / "resources"

    (pkg / "resources").rmdir()
    assets = tmp_path / "qtracker_assets"
    assets.mkdir()
    assert build_info.bundled_resource_root() == assets


def test_path_helpers_are_named_consistently():
    assert app_paths.presets_dir() == app_paths.config_dir() / "presets"
    assert app_paths.settings_file() == app_paths.config_dir() / "settings.json"
    assert app_paths.autosave_dir().name == "autosave"
    assert app_paths.logs_dir().name == "logs" or app_paths.logs_dir().name == "QTracker"
    assert app_paths.cache_dir().name == "QTracker" or app_paths.cache_dir().name == app_paths.config_dir().name
    assert app_paths.bundled_presets_dir().is_dir()
    assert app_paths.config_path_in("x") == Path("x") / "config.ini"
    assert app_paths.log_file_in("x") == Path("x") / "qtracker.log"
    assert app_paths.migrate_legacy_config(Path("missing_target"), Path("missing_source")) is False


def test_bundled_presets_exist():
    names = {p.name for p in app_paths.bundled_presets_dir().glob("*.json")}
    assert {"default.json", "brightfield-microbeads.json", "legacy-gradient.json"} <= names
