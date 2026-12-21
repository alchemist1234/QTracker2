import sys
import logging

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication
import PySide6.QtAsyncio as QtAsyncio

from src.util.app_paths import (
    app_log_dir,
    config_path,
    legacy_config_path,
    migrate_legacy_config,
)
from src.util.logging_setup import install_exception_hooks, setup_logging
from src.view.main import MainWindow, Settings

logger = logging.getLogger(__name__)


def main(argv=None) -> int:
    QCoreApplication.setApplicationName("QTracker")
    app = QApplication(argv if argv is not None else sys.argv)

    log_path = setup_logging(app_log_dir())
    install_exception_hooks(show_dialog=True)
    logger.info("QTracker 启动，日志文件: %s", log_path)

    migrate_legacy_config(config_path(), legacy_config_path())
    settings = Settings(str(config_path()))
    window = MainWindow(settings)
    window.show()
    QtAsyncio.run()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
