# -*- mode: python ; coding: utf-8 -*-
"""Backup PyInstaller one-dir spec for QTracker (primary build uses Nuitka)."""

from pathlib import Path

ROOT = Path(SPECPATH).resolve().parents[1]
datas = [
    (str(ROOT / "qtracker" / "resources"), "qtracker/resources"),
    (str(ROOT / "translations"), "translations"),
    (str(ROOT / "THIRD_PARTY_NOTICES.md"), "."),
    (str(ROOT / "LICENSE"), "."),
    (str(ROOT / "packaging" / "licenses"), "licenses"),
]
hiddenimports = [
    "qtracker.ui.main_window",
    "qtracker.ui.panels.results_dock",
    "qtracker.ui.panels.task_center",
    "qtracker.ui.widgets.color_list_editor",
    "qtracker.ui.widgets.speed_chart",
]
a = Analysis(
    [str(ROOT / "app.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["PySide6.QtWebEngineCore", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtSql", "PySide6.QtTest", "tkinter", "matplotlib", "IPython", "tests"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="QTracker",
    debug=False,
    strip=False,
    upx=False,
    console=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "resources" / "favicon.ico"),
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="QTracker")
app = BUNDLE(
    coll,
    name="QTracker.app",
    icon=None,
    bundle_identifier="org.qtracker.qtracker",
    info_plist={
        "NSHighResolutionCapable": True,
        "LSMinimumSystemVersion": "13.0",
        "CFBundleDocumentTypes": [
            {"CFBundleTypeName": "QTracker Project", "CFBundleTypeExtensions": ["qtrk"], "CFBundleTypeRole": "Editor", "LSHandlerRank": "Owner"}
        ],
        "UTExportedTypeDeclarations": [
            {"UTTypeIdentifier": "org.qtracker.project", "UTTypeConformsTo": ["public.data"], "UTTypeTagSpecification": {"public.filename-extension": ["qtrk"]}}
        ],
    },
) if __import__("sys").platform == "darwin" else None
