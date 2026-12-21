"""QTracker application entry point."""

from __future__ import annotations

import argparse
import logging
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from qtracker import __version__, app_paths
from qtracker.compat.legacy_config import first_run_migration
from qtracker.core.config import load_app_settings, save_app_settings
from qtracker.logging_setup import install_exception_hooks, setup_logging
from qtracker.ui.controllers import DocumentController
from qtracker.ui.fonts import apply_default_font
from qtracker.ui.main_window import MainWindow
from qtracker.ui.theme import apply_theme

logger = logging.getLogger(__name__)


def migrate_if_needed(
    settings_path=None,
    presets_dir=None,
    legacy_candidates=None,
    *,
    bundled_presets_dir=None,
):
    settings_path = settings_path if settings_path is not None else app_paths.settings_file()
    presets_dir = presets_dir if presets_dir is not None else app_paths.presets_dir()
    return first_run_migration(
        settings_path,
        presets_dir,
        legacy_candidates,
        bundled_presets_dir=bundled_presets_dir,
    )


def parse_args(argv=None):
    parser = argparse.ArgumentParser(prog="qtracker", add_help=True)
    parser.add_argument("path", nargs="?", default=None)
    parser.add_argument("--version", action="store_true")
    parser.add_argument("--log-level", choices=["DEBUG", "INFO", "WARNING"], default=None)
    args, _unknown = parser.parse_known_args(list(argv) if argv is not None else sys.argv[1:])
    return args


def main(argv=None) -> int:
    raw_argv = list(argv) if argv is not None else sys.argv[1:]
    args = parse_args(raw_argv)
    if args.version:
        print(f"QTracker {__version__}")
        return 0
    app = QApplication.instance() or QApplication([sys.argv[0]])
    app.setOrganizationName("QTracker")
    app.setApplicationName("QTracker")
    app.setApplicationVersion(__version__)

    settings_path = app_paths.settings_file()
    migration = migrate_if_needed(settings_path, app_paths.presets_dir())
    settings_existed = settings_path.exists()
    corrupt_settings = False
    if settings_existed:
        try:
            import json as _json
            from qtracker.core.config import AppSettings as _AppSettings
            _AppSettings.model_validate(_json.loads(settings_path.read_text(encoding="utf-8")))
        except Exception:
            corrupt_settings = True
    settings = load_app_settings(settings_path)
    if args.log_level:
        settings.log_level = args.log_level
    if (not settings_existed and not migration.migrated) or corrupt_settings:
        try:
            save_app_settings(settings_path, settings)
        except Exception:
            logger.warning("无法写入默认设置文件", exc_info=True)

    level = getattr(logging, settings.log_level, logging.INFO)
    log_path = setup_logging(app_paths.logs_dir(), level=level)
    install_exception_hooks(show_dialog=True)
    logger.info("QTracker %s 启动，日志文件: %s", __version__, log_path)
    apply_theme(app, settings.theme)
    apply_default_font(app)

    controller = DocumentController(
        app_settings=settings,
        app_settings_path=settings_path,
        autosave_dir=app_paths.autosave_dir(),
        presets_dir=app_paths.presets_dir(),
        bundled_presets_dir=app_paths.bundled_presets_dir(),
        save_settings=True,
    )
    window = MainWindow(controller)
    window.show()

    if migration.migrated and settings.pending_migration_notice:
        QTimer.singleShot(
            0,
            lambda: _show_migration_notice(window, controller, settings, migration.warnings),
        )

    if args.path:
        window.open_path(args.path)
    return app.exec()


def _show_migration_notice(window, controller, settings, warnings) -> None:
    summary = "\n".join(f"• {w}" for w in warnings[:8])
    if len(warnings) > 8:
        summary += "\n…"
    QMessageBox.information(
        window,
        "旧配置已迁移",
        "检测到旧版 QTracker 配置，已迁移为预设 legacy-v2 并调整以下行为：\n\n" + summary,
    )
    settings.pending_migration_notice = ""
    try:
        save_app_settings(controller.app_settings_path, settings)
    except Exception:
        pass


if __name__ == "__main__":
    raise SystemExit(main())
