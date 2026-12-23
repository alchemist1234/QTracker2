"""Tests for the Help -> Check for Updates menu action and update dialog."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QDialog

from qtracker import __version__
from qtracker.core import update as update_core
from qtracker.core.config import AppSettings, load_app_settings, save_app_settings
from qtracker.core.errors import OperationCancelled, UpdateError
from qtracker.ui.controllers import DocumentController
from qtracker.ui.dialogs import PreferencesDialog
from qtracker.ui.dialogs.update_dialog import UpdateDialog
from qtracker.ui.main_window import MainWindow


def _info(latest: str = "3.6.0", current: str = "3.5.0") -> update_core.UpdateInfo:
    return update_core.UpdateInfo(
        current_version=current,
        latest_version=latest,
        tag_name=f"v{latest}",
        release_name=f"QTracker {latest}",
        notes="## Changes\n\n- Added update checker",
        html_url=f"https://github.com/alchemist1234/QTracker2/releases/tag/v{latest}",
        assets=(
            update_core.ReleaseAsset(
                name=f"QTracker-Setup-{latest}.exe",
                url=f"https://example.test/QTracker-Setup-{latest}.exe",
                size=1000,
            ),
            update_core.ReleaseAsset(
                name="SHA256SUMS.txt",
                url="https://example.test/SHA256SUMS.txt",
                size=100,
            ),
        ),
    )


def _make_window(tmp_path, qtbot):
    ctrl = DocumentController(
        app_settings=AppSettings(auto_analyze_on_open=False, auto_preview=False),
        app_settings_path=tmp_path / "settings.json",
        autosave_dir=tmp_path / "autosave",
        presets_dir=tmp_path / "presets",
    )
    window = MainWindow(ctrl)
    qtbot.addWidget(window)
    return window, ctrl


def test_help_menu_has_check_for_updates_action(qapp, qtbot, tmp_path):
    window, ctrl = _make_window(tmp_path, qtbot)
    try:
        help_actions = window.menu_help.actions()
        texts = [act.text() for act in help_actions]
        assert "检查更新…" in texts
        assert window.action_check_updates in help_actions
        assert texts.index("检查更新…") < texts.index("关于 QTracker")
        assert window.action_check_updates in window.actions.values()
    finally:
        ctrl.shutdown()
        window.close()


def test_check_updates_action_opens_dialog_with_parent(qapp, qtbot, tmp_path, monkeypatch):
    window, ctrl = _make_window(tmp_path, qtbot)
    captured = {}

    class FakeUpdateDialog:
        def __init__(self, parent=None, **kwargs):
            captured["parent"] = parent
            captured["kwargs"] = kwargs

        def exec(self):
            captured["exec"] = True
            return 0

        def pending_install_path(self):
            return None

    monkeypatch.setattr("qtracker.ui.main_window.UpdateDialog", FakeUpdateDialog)
    try:
        window.action_check_updates.trigger()
        assert captured["parent"] is window
        assert captured["kwargs"] == {}
        assert captured["exec"] is True
    finally:
        ctrl.shutdown()
        window.close()


def test_preferences_auto_update_checkbox_roundtrip(qapp, qtbot, tmp_path):
    dialog = PreferencesDialog()
    qtbot.addWidget(dialog)
    dialog.load_settings(AppSettings(), [])
    assert dialog.auto_update_check.isChecked() is False
    dialog.auto_update_check.setChecked(True)
    settings = dialog.build_settings()
    assert settings.auto_check_updates is True
    path = tmp_path / "settings.json"
    save_app_settings(path, settings)
    loaded = load_app_settings(path)
    assert loaded.auto_check_updates is True
    assert AppSettings().auto_check_updates is False

    dialog.load_settings(loaded, [])
    assert dialog.auto_update_check.isChecked() is True
    dialog.auto_update_check.setChecked(False)
    assert dialog.build_settings().auto_check_updates is False


def test_update_dialog_initial_info_skips_background_check(qapp, qtbot, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(update_core, "check_for_update", lambda *a, **k: calls.append((a, k)))
    info = _info()
    dialog = UpdateDialog(
        current_version="3.5.0",
        system="win32",
        machine="AMD64",
        packaged=True,
        updates_dir=tmp_path / "updates",
        initial_info=info,
    )
    qtbot.addWidget(dialog)
    assert dialog.state == "available"
    assert calls == []
    assert "3.6.0" in dialog.status_label.text()
    assert dialog.primary_button.text() == "下载并安装"
    dialog.close()


def test_startup_update_check_shows_dialog_only_when_update_available(qapp, qtbot, tmp_path, monkeypatch):
    ctrl = DocumentController(
        app_settings=AppSettings(
            auto_analyze_on_open=False,
            auto_preview=False,
            auto_check_updates=True,
        ),
        app_settings_path=tmp_path / "settings.json",
        autosave_dir=tmp_path / "autosave",
        presets_dir=tmp_path / "presets",
    )
    window = MainWindow(ctrl)
    qtbot.addWidget(window)
    calls = []
    info = _info()

    def fake_check(*args, **kwargs):
        calls.append(kwargs)
        return info

    monkeypatch.setattr(update_core, "check_for_update", fake_check)
    captured = {}

    class FakeUpdateDialog:
        def __init__(self, parent=None, **kwargs):
            captured["parent"] = parent
            captured["kwargs"] = kwargs

        def exec(self):
            captured["exec"] = True
            return 0

        def pending_install_path(self):
            return None

    monkeypatch.setattr("qtracker.ui.main_window.UpdateDialog", FakeUpdateDialog)
    try:
        window.start_startup_update_check()
        qtbot.waitUntil(lambda: captured.get("exec") is True, timeout=3000)
        assert captured["parent"] is window
        assert captured["kwargs"]["initial_info"] is info
        assert calls and calls[0]["current_version"] == __version__
        assert calls[0]["force"] is True
    finally:
        ctrl.shutdown()
        window.close()


def test_startup_update_check_no_update_or_disabled_no_dialog(qapp, qtbot, tmp_path, monkeypatch):
    calls = []
    opened = []

    class FakeUpdateDialog:
        def __init__(self, *args, **kwargs):
            opened.append(kwargs)

    monkeypatch.setattr("qtracker.ui.main_window.UpdateDialog", FakeUpdateDialog)

    ctrl = DocumentController(
        app_settings=AppSettings(auto_preview=False, auto_check_updates=False),
        app_settings_path=tmp_path / "settings.json",
        autosave_dir=tmp_path / "autosave",
        presets_dir=tmp_path / "presets",
    )
    window = MainWindow(ctrl)
    qtbot.addWidget(window)
    monkeypatch.setattr(update_core, "check_for_update", lambda *a, **k: calls.append(k) or _info())
    try:
        window.start_startup_update_check()
        qtbot.wait(150)
        assert calls == [] and opened == []

        ctrl.reload_app_settings(AppSettings(auto_preview=False, auto_check_updates=True))
        window.app_settings = ctrl.app_settings
        monkeypatch.setattr(
            update_core,
            "check_for_update",
            lambda *a, **k: calls.append(k) or _info("3.5.0"),
        )
        window.start_startup_update_check()
        qtbot.waitUntil(lambda: len(calls) == 1, timeout=3000)
        qtbot.wait(150)
        assert opened == []
    finally:
        ctrl.shutdown()
        window.close()


def test_update_dialog_available_download_and_install_flow(qapp, qtbot, tmp_path, monkeypatch):
    info = _info()
    monkeypatch.setattr(update_core, "check_for_update", lambda current_version=None, **kwargs: info)
    fake_archive = tmp_path / "QTracker-Setup-3.6.0.exe"
    fake_archive.write_bytes(b"installer")
    asset = info.asset_for(system="win32", machine="AMD64")
    assert asset is not None

    def fake_download(info_arg, destination_dir, *, progress=None, cancel=None, **kwargs):
        if progress is not None:
            progress(500, 1000)
            progress(1000, 1000)
        return update_core.DownloadedUpdate(path=fake_archive, asset=asset, verified=True)

    monkeypatch.setattr(update_core, "download_update", fake_download)
    dialog = UpdateDialog(
        current_version="3.5.0",
        system="win32",
        machine="AMD64",
        packaged=True,
        updates_dir=tmp_path / "updates",
        auto_start=False,
    )
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.state == "checking"
    dialog.start_check()
    qtbot.waitUntil(lambda: dialog.state == "available", timeout=3000)
    assert "3.6.0" in dialog.status_label.text()
    assert dialog.primary_button.text() == "下载并安装"
    assert dialog.primary_button.isVisible()
    assert dialog.release_button.isVisible()
    assert "Added update checker" in dialog.notes_view.toPlainText()

    dialog.primary_button.click()
    qtbot.waitUntil(lambda: dialog.state == "downloaded", timeout=3000)
    assert dialog.primary_button.text() == "安装并重启"
    assert dialog.progress_bar.value() == 100
    assert dialog.pending_install_path() is None
    dialog.primary_button.click()
    assert dialog.result() == int(QDialog.DialogCode.Accepted)
    assert dialog.pending_install_path() == fake_archive


def test_update_dialog_passes_cache_path_and_force_on_recheck(qapp, qtbot, tmp_path, monkeypatch):
    calls = []

    def fake_check(current_version=None, **kwargs):
        calls.append(kwargs)
        return _info("3.5.0")

    monkeypatch.setattr(update_core, "check_for_update", fake_check)
    dialog = UpdateDialog(
        current_version="3.5.0",
        system="win32",
        machine="AMD64",
        packaged=True,
        updates_dir=tmp_path / "updates",
        auto_start=True,
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.state == "up_to_date", timeout=3000)
    assert calls[0]["cache_path"] == tmp_path / "updates" / "update_cache.json"
    assert calls[0]["force"] is False
    dialog.primary_button.click()  # "重新检查" explicitly bypasses the cache
    qtbot.waitUntil(lambda: len(calls) >= 2, timeout=3000)
    assert calls[1]["cache_path"] == tmp_path / "updates" / "update_cache.json"
    assert calls[1]["force"] is True
    dialog.close()


def test_update_dialog_up_to_date_and_source_build_states(qapp, qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(update_core, "check_for_update", lambda current_version=None, **kwargs: _info("3.5.0"))
    dialog = UpdateDialog(
        current_version="3.5.0",
        system="win32",
        machine="AMD64",
        packaged=True,
        auto_start=True,
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.state == "up_to_date", timeout=3000)
    assert "3.5.0" in dialog.status_label.text()
    assert dialog.primary_button.text() == "重新检查"
    assert not dialog.notes_view.isVisible()
    dialog.close()

    monkeypatch.setattr(update_core, "check_for_update", lambda current_version=None, **kwargs: _info("3.6.0"))
    source_dialog = UpdateDialog(
        current_version="3.5.0",
        system="win32",
        machine="AMD64",
        packaged=False,
        auto_start=True,
    )
    qtbot.addWidget(source_dialog)
    source_dialog.show()
    qtbot.waitUntil(lambda: source_dialog.state == "available", timeout=3000)
    assert not source_dialog.primary_button.isVisible()
    assert "源码" in source_dialog.detail_label.text()
    assert source_dialog.release_button.isVisible()
    source_dialog.close()


def test_update_dialog_no_release_is_shown_as_up_to_date(qapp, qtbot, monkeypatch):
    def no_release(current_version=None, **kwargs):
        raise UpdateError("尚未发布可用版本", code="update_no_release")

    monkeypatch.setattr(update_core, "check_for_update", no_release)
    dialog = UpdateDialog(current_version="3.5.0", system="win32", machine="AMD64", packaged=True)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog.state == "up_to_date", timeout=3000)
    assert dialog.status_label.text() == "当前已是最新版本（v3.5.0）"
    assert dialog.detail_label.text() == "未发现新版本。"
    assert dialog.primary_button.text() == "重新检查"
    dialog.close()


def test_update_dialog_error_and_cancel_download_states(qapp, qtbot, tmp_path, monkeypatch):
    def fail_check(current_version=None, **kwargs):
        raise UpdateError(
            "GitHub API 访问受限或已超出频率限制（Atom 回退失败：boom）",
            code="update_rate_limited",
        )

    monkeypatch.setattr(update_core, "check_for_update", fail_check)
    dialog = UpdateDialog(current_version="3.5.0", system="win32", machine="AMD64", packaged=True)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog.state == "check_error", timeout=3000)
    detail = dialog.detail_label.text()
    assert detail == "请检查网络连接后重试。"
    assert "GitHub" not in detail and "Atom" not in detail and "API" not in detail
    assert dialog.primary_button.text() == "重试"
    dialog.close()

    info = _info()
    monkeypatch.setattr(update_core, "check_for_update", lambda current_version=None, **kwargs: info)

    def cancelled_download(*args, **kwargs):
        raise OperationCancelled("cancelled")

    monkeypatch.setattr(update_core, "download_update", cancelled_download)
    dialog2 = UpdateDialog(
        current_version="3.5.0",
        system="win32",
        machine="AMD64",
        packaged=True,
        updates_dir=tmp_path / "updates",
    )
    qtbot.addWidget(dialog2)
    qtbot.waitUntil(lambda: dialog2.state == "available", timeout=3000)
    dialog2.primary_button.click()
    qtbot.waitUntil(lambda: dialog2.state == "available", timeout=3000)
    assert dialog2.primary_button.text() == "下载并安装"
    dialog2.close()

    def failing_download(*args, **kwargs):
        raise UpdateError("download broken", code="update_download_error")

    monkeypatch.setattr(update_core, "download_update", failing_download)
    dialog3 = UpdateDialog(
        current_version="3.5.0",
        system="win32",
        machine="AMD64",
        packaged=True,
        updates_dir=tmp_path / "updates",
    )
    qtbot.addWidget(dialog3)
    qtbot.waitUntil(lambda: dialog3.state == "available", timeout=3000)
    dialog3.primary_button.click()
    qtbot.waitUntil(lambda: dialog3.state == "download_error", timeout=3000)
    assert dialog3.primary_button.text() == "重试下载"
    assert dialog3.detail_label.text() == "请检查网络连接后重试。"
    assert "download broken" not in dialog3.status_label.text() + dialog3.detail_label.text()
    dialog3.close()


def test_update_dialog_download_progress_and_unknown_size(qapp, qtbot, tmp_path, monkeypatch):
    info = _info()
    monkeypatch.setattr(update_core, "check_for_update", lambda current_version=None, **kwargs: info)
    asset = info.asset_for(system="win32", machine="AMD64")
    release = __import__("threading").Event()
    started = []

    def slow_download(info_arg, destination_dir, *, progress=None, cancel=None, **kwargs):
        started.append(True)
        if progress is not None:
            progress(1024 * 1024, 2 * 1024 * 1024)
        release.wait(2.0)
        raise OperationCancelled("cancelled")

    monkeypatch.setattr(update_core, "download_update", slow_download)
    dialog = UpdateDialog(
        current_version="3.5.0",
        system="win32",
        machine="AMD64",
        packaged=True,
        updates_dir=tmp_path / "updates",
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.state == "available", timeout=3000)
    dialog.primary_button.click()
    qtbot.waitUntil(lambda: dialog.state == "downloading", timeout=3000)
    qtbot.waitUntil(lambda: started and dialog.progress_label.isVisible(), timeout=3000)
    assert dialog.progress_bar.value() == 50
    assert "50%" in dialog.progress_label.text()
    assert dialog.close_button.text() == "取消下载"
    dialog.close_button.click()
    assert dialog.close_button.isEnabled() is False
    release.set()
    qtbot.waitUntil(lambda: dialog.state == "available", timeout=3000)
    assert dialog.close_button.isEnabled() is True
    dialog.close()
