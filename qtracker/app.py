"""QTracker application entry point and CLI startup helpers."""

from __future__ import annotations

import argparse
import json
import logging
import multiprocessing
import sys
import traceback

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from qtracker import __version__, app_paths
from qtracker.build_info import get_build_info, version_line
from qtracker.compat.legacy_config import first_run_migration
from qtracker.core.config import load_app_settings, save_app_settings
from qtracker.i18n import install_translators
from qtracker.logging_setup import (
    enable_faulthandler,
    install_exception_hooks,
    setup_logging,
)
from qtracker.ui.controllers import DocumentController
from qtracker.ui.fonts import apply_default_font
from qtracker.ui.main_window import MainWindow
from qtracker.ui.theme import apply_theme, install_system_theme_watcher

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
    parser.add_argument("--version", action="store_true", help="print version/build information and exit")
    parser.add_argument("--smoke-test", action="store_true", help="initialize the UI and exit (CI smoke test)")
    parser.add_argument("--log-level", choices=["DEBUG", "INFO", "WARNING"], default=None)
    return parser.parse_args(list(argv) if argv is not None else sys.argv[1:])


def _load_settings(settings_path, *, log_level=None):
    migration = migrate_if_needed(settings_path, app_paths.presets_dir())
    settings_existed = settings_path.exists()
    corrupt_settings = False
    if settings_existed:
        try:
            from qtracker.core.config import AppSettings as _AppSettings
            _AppSettings.model_validate(json.loads(settings_path.read_text(encoding="utf-8")))
        except Exception:
            corrupt_settings = True
    settings = load_app_settings(settings_path)
    if log_level:
        settings.log_level = log_level
    if (not settings_existed and not migration.migrated) or corrupt_settings:
        try:
            save_app_settings(settings_path, settings)
        except Exception:
            logger.warning("无法写入默认设置文件", exc_info=True)
    return settings, migration


def _configure_app_identity(app) -> None:
    app.setOrganizationName("QTracker")
    app.setApplicationName("QTracker")
    app.setApplicationVersion(__version__)


def _prepare_application(app, settings):
    _configure_app_identity(app)
    level = getattr(logging, settings.log_level, logging.INFO)
    log_path = setup_logging(app_paths.logs_dir(), level=level)
    enable_faulthandler(log_path)
    install_exception_hooks(show_dialog=True)
    logger.info("QTracker %s 启动，日志文件: %s", __version__, log_path)
    resolved_theme = apply_theme(app, settings.theme)
    install_system_theme_watcher(app, settings.theme)
    apply_default_font(app)
    install_translators(app, settings.language)
    return log_path, resolved_theme


def run_smoke_test() -> int:
    """Initialize config/logging/controller/MainWindow and exit without event loop."""
    app = QApplication.instance() or QApplication([sys.argv[0]])
    _configure_app_identity(app)
    window = None
    controller = None
    try:
        settings_path = app_paths.settings_file()
        settings, _migration = _load_settings(settings_path)
        _prepare_application(app, settings)
        controller = DocumentController(
            app_settings=settings,
            app_settings_path=settings_path,
            autosave_dir=app_paths.autosave_dir(),
            presets_dir=app_paths.presets_dir(),
            bundled_presets_dir=app_paths.bundled_presets_dir(),
            save_settings=True,
        )
        controller.source_locate_handler = lambda loaded: ("cancel", None)
        window = MainWindow(controller)
        window.show()
        app.processEvents()
        if window.stack.currentIndex() != 0:
            raise RuntimeError("smoke test: 初始页面不是欢迎页")
        if window.welcome_page is None:
            raise RuntimeError("smoke test: 欢迎页未创建")
        print("SMOKE_OK")
        return 0
    except Exception:
        traceback.print_exc()
        return 1
    finally:
        try:
            if window is not None:
                if controller is not None and controller.document is not None:
                    controller._ask_save_changes = lambda: "discard"
                window.close()
                app.processEvents()
        except Exception:
            pass
        try:
            if controller is not None:
                controller.shutdown()
        except Exception:
            pass


def _critical_error(title: str, message: str) -> None:
    try:
        app = QApplication.instance()
        if app is not None:
            QMessageBox.critical(None, title, f"{message}\n\n{app_paths.logs_dir()}")
        else:
            sys.stderr.write(f"{title}: {message}\n")
    except Exception:
        sys.stderr.write(f"{title}: {message}\n")


def main(argv=None) -> int:
    multiprocessing.freeze_support()
    raw_argv = list(argv) if argv is not None else sys.argv[1:]
    try:
        args = parse_args(raw_argv)
    except SystemExit as exc:
        code = exc.code
        return int(code) if isinstance(code, int) else 2
    if args.version:
        print(version_line())
        return 0
    if args.smoke_test:
        return run_smoke_test()

    app = None
    try:
        app = QApplication.instance() or QApplication([sys.argv[0]])
        _configure_app_identity(app)
        settings_path = app_paths.settings_file()
        settings, migration = _load_settings(settings_path, log_level=args.log_level)
        _prepare_application(app, settings)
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
        if getattr(settings, "auto_check_updates", False):
            QTimer.singleShot(0, window.start_startup_update_check)
        if migration.migrated and settings.pending_migration_notice:
            QTimer.singleShot(
                0,
                lambda: _show_migration_notice(window, controller, settings, migration.warnings),
            )
        if args.path:
            window.open_path(args.path)
        return app.exec()
    except Exception as exc:
        logger.exception("启动失败")
        _critical_error("QTracker", f"启动失败：{exc}")
        return 1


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
