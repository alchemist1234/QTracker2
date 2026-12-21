from src.util.app_paths import (
    config_path_in,
    log_file_in,
    migrate_legacy_config,
)


def test_config_and_log_paths_in_directory(tmp_path):
    assert config_path_in(tmp_path) == tmp_path / "config.ini"
    assert log_file_in(tmp_path) == tmp_path / "qtracker.log"


def test_migrate_legacy_config_copies_once(tmp_path):
    legacy = tmp_path / "cwd" / "config.ini"
    legacy.parent.mkdir()
    legacy.write_text("[analyze]\nthreshold=99\n", encoding="utf-8")
    target = tmp_path / "new" / "config.ini"

    assert migrate_legacy_config(target, legacy) is True
    assert target.read_text(encoding="utf-8") == legacy.read_text(encoding="utf-8")

    # Existing target is never overwritten
    target.write_text("new-value", encoding="utf-8")
    assert migrate_legacy_config(target, legacy) is False
    assert target.read_text(encoding="utf-8") == "new-value"


def test_migrate_legacy_config_missing_source_is_noop(tmp_path):
    target = tmp_path / "config.ini"
    assert migrate_legacy_config(target, tmp_path / "missing.ini") is False
    assert not target.exists()
