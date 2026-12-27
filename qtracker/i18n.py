"""Runtime translation loading for Chinese source and English UI."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QLibraryInfo, QLocale, QTranslator

from qtracker.build_info import bundled_resource_root

logger = logging.getLogger(__name__)


def resolve_language(setting: str | None) -> str:
    """Map AppSettings.language to concrete 'zh_CN' or 'en'."""
    value = (setting or "system").strip()
    if value in ("zh_CN", "zh", "zh-CN"):
        return "zh_CN"
    if value.lower().startswith("en"):
        return "en"
    try:
        system_name = QLocale.system().name()
    except Exception:
        system_name = "en_US"
    return "zh_CN" if system_name.lower().startswith("zh") else "en"


def translation_search_dirs() -> list[Path]:
    pkg = Path(__file__).resolve().parent
    candidates = [
        bundled_resource_root() / "translations",
        pkg.parent / "translations",
    ]
    return [p for p in candidates if p.is_dir()] or candidates


def translation_path(language: str, *, base: str = "qtracker") -> Path | None:
    language = resolve_language(language)
    if language == "zh_CN":
        names = [f"{base}_zh_CN.qm"]
    else:
        names = [f"{base}_en.qm"]
    for directory in translation_search_dirs():
        for name in names:
            candidate = directory / name
            if candidate.is_file():
                return candidate
    return None


def _load_qt_translator(language: str) -> QTranslator | None:
    qt_dir = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath))
    dirs = [bundled_resource_root() / "translations" / "qt", qt_dir]
    names = [f"qtbase_{language}.qm"]
    for directory in dirs:
        for name in names:
            candidate = directory / name
            if candidate.is_file():
                translator = QTranslator()
                if translator.load(str(candidate)):
                    return translator
    return None


def install_translators(app: QCoreApplication | None, language: str | None = "system"):
    """Install app + Qt translators; returns (app_translator, qt_translator)."""
    if app is None:
        return None, None
    old = getattr(app, "_qtracker_translators", [])
    for translator in old:
        try:
            app.removeTranslator(translator)
        except Exception:
            pass
    concrete = resolve_language(language)
    installed: list[QTranslator] = []
    app_translator: QTranslator | None = None
    qt_translator = _load_qt_translator(concrete)
    if qt_translator is not None:
        app.installTranslator(qt_translator)
        installed.append(qt_translator)
    if concrete == "en":
        path = translation_path("en")
        if path is not None:
            translator = QTranslator()
            if translator.load(str(path)):
                app.installTranslator(translator)
                app_translator = translator
                installed.append(translator)
            else:
                logger.warning("加载英文翻译失败: %s", path)
        else:
            logger.warning("找不到英文翻译文件 qtracker_en.qm")
    setattr(app, "_qtracker_translators", installed)
    setattr(app, "_qtracker_language", concrete)
    return app_translator, qt_translator


def current_language(app: QCoreApplication | None = None) -> str:
    app = app or QCoreApplication.instance()
    if app is None:
        return resolve_language("system")
    return getattr(app, "_qtracker_language", resolve_language("system"))
