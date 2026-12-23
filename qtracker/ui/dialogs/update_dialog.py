"""Check-for-updates dialog with background download, verification and auto-install."""

from __future__ import annotations

import logging
import platform
import queue
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSpacerItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from qtracker import __version__, app_paths
from qtracker.core import update as update_core
from qtracker.core.errors import OperationCancelled
from qtracker.update_install import can_auto_install, is_packaged_build

logger = logging.getLogger(__name__)


def _format_bytes(value: int) -> str:
    size = max(0.0, float(value))
    if size < 1024:
        return f"{int(size)} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    if size < 1024 * 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    return f"{size / (1024 * 1024 * 1024):.2f} GB"


class UpdateDialog(QDialog):
    """Checks GitHub Releases and can download, verify, install and relaunch."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        current_version: str | None = None,
        system: str | None = None,
        machine: str | None = None,
        packaged: bool | None = None,
        updates_dir: str | Path | None = None,
        auto_start: bool = True,
        initial_info: update_core.UpdateInfo | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(self.tr("检查更新"))
        self.setModal(True)
        self.setMinimumWidth(480)
        self.resize(580, 420)

        self._current_version = str(current_version or __version__)
        self._system = (system or sys.platform).lower()
        self._machine = str(machine or platform.machine())
        self._packaged = is_packaged_build() if packaged is None else bool(packaged)
        self._updates_dir = Path(updates_dir) if updates_dir is not None else None
        self._cache_path = (self._updates_dir or app_paths.updates_dir()) / "update_cache.json"

        self.state = "idle"
        self.error_message = ""
        self.error_code = ""
        self._info: update_core.UpdateInfo | None = None
        self._downloaded_path: Path | None = None
        self._pending_install_path: Path | None = None
        self._primary_action: str | None = None

        self._queue: queue.Queue = queue.Queue()
        self._op_seq = 0
        self._cancel_event = threading.Event()
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._poll_queue)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        self.title_label = QLabel(self.tr("检查更新"), self)
        self.title_label.setStyleSheet("font-weight: bold; font-size: 14px;")
        layout.addWidget(self.title_label)

        self.status_label = QLabel(self.tr("正在检查更新…"), self)
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.detail_label = QLabel("", self)
        self.detail_label.setWordWrap(True)
        self.detail_label.setVisible(False)
        layout.addWidget(self.detail_label)

        self.notes_view = QTextBrowser(self)
        self.notes_view.setOpenExternalLinks(True)
        self.notes_view.setVisible(False)
        self.notes_view.setMinimumHeight(120)
        layout.addWidget(self.notes_view, 1)

        self._stretch = QSpacerItem(0, 0, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)
        layout.addItem(self._stretch)

        self.progress_bar = QProgressBar(self)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setVisible(False)
        layout.addWidget(self.progress_bar)

        self.progress_label = QLabel("", self)
        self.progress_label.setWordWrap(True)
        self.progress_label.setVisible(False)
        layout.addWidget(self.progress_label)

        button_row = QHBoxLayout()
        button_row.setSpacing(8)
        button_row.addStretch(1)
        self.release_button = QPushButton(self.tr("前往发布页"), self)
        self.primary_button = QPushButton("", self)
        self.primary_button.setDefault(True)
        self.close_button = QPushButton(self.tr("关闭"), self)
        for button in (self.release_button, self.primary_button, self.close_button):
            button.setMinimumWidth(88)
        button_row.addWidget(self.release_button)
        button_row.addWidget(self.primary_button)
        button_row.addWidget(self.close_button)
        layout.addLayout(button_row)

        self.release_button.clicked.connect(self._open_release_page)
        self.primary_button.clicked.connect(self._on_primary_clicked)
        self.close_button.clicked.connect(self._on_close_clicked)

        self._set_notes("")
        if initial_info is not None:
            self._info = initial_info
            if initial_info.has_update:
                self._show_available()
            else:
                self._show_up_to_date()
        elif auto_start:
            self.start_check()
        else:
            self._show_checking()

    # ----- public API ----------------------------------------------------
    def pending_install_path(self) -> Path | None:
        return self._pending_install_path

    def start_check(self, *, force: bool = False) -> None:
        self._op_seq += 1
        seq = self._op_seq
        self._cancel_event = threading.Event()
        self._info = None
        self._downloaded_path = None
        self.error_message = ""
        self.error_code = ""
        self._show_checking()
        self._timer.start()
        threading.Thread(
            target=self._run_check,
            args=(seq, bool(force)),
            daemon=True,
            name="qtracker-update-check",
        ).start()

    def start_download(self) -> None:
        if self._info is None:
            return
        self._op_seq += 1
        seq = self._op_seq
        cancel_event = threading.Event()
        self._cancel_event = cancel_event
        self._downloaded_path = None
        self.error_message = ""
        info = self._info
        self._show_downloading(info)
        self._timer.start()
        threading.Thread(
            target=self._run_download,
            args=(seq, info, cancel_event),
            daemon=True,
            name="qtracker-update-download",
        ).start()

    # ----- worker threads ------------------------------------------------
    def _run_check(self, seq: int, force: bool = False) -> None:
        try:
            info = update_core.check_for_update(
                current_version=self._current_version,
                cache_path=self._cache_path,
                force=force,
            )
        except Exception as exc:  # noqa: BLE001 - delivered to UI thread
            logger.warning("检查更新失败: %s", exc)
            self._queue.put((seq, "check_error", str(getattr(exc, "code", "") or "")))
            return
        self._queue.put((seq, "checked", info))

    def _run_download(self, seq: int, info: update_core.UpdateInfo, cancel_event: threading.Event) -> None:
        destination_dir = self._updates_dir or app_paths.updates_dir()

        def progress(downloaded: int, total: int | None) -> None:
            self._queue.put((seq, "progress", int(downloaded), int(total) if total else 0))

        try:
            result = update_core.download_update(
                info,
                destination_dir,
                system=self._system,
                machine=self._machine,
                progress=progress,
                cancel=cancel_event,
            )
        except OperationCancelled:
            self._queue.put((seq, "download_cancelled", None))
            return
        except Exception as exc:  # noqa: BLE001 - delivered to UI thread
            logger.warning("下载更新失败: %s", exc)
            self._queue.put((seq, "download_error", str(getattr(exc, "code", "") or "")))
            return
        self._queue.put((seq, "downloaded", result))

    def _poll_queue(self) -> None:
        while True:
            try:
                event = self._queue.get_nowait()
            except queue.Empty:
                break
            if not event or event[0] != self._op_seq:
                continue
            self._handle_event(event)
        if self.state not in ("checking", "downloading"):
            self._timer.stop()

    def _handle_event(self, event: tuple) -> None:
        kind = event[1]
        payload = event[2] if len(event) > 2 else None
        if kind == "checked":
            self._info = payload
            if payload.has_update:
                self._show_available()
            else:
                self._show_up_to_date()
        elif kind == "check_error":
            self.error_code = str(payload or "")
            if self.error_code == "update_no_release":
                self._info = None
                self._show_up_to_date()
            else:
                self._show_check_error()
        elif kind == "progress":
            total = int(event[3]) if len(event) > 3 else 0
            self._update_progress(int(payload or 0), total)
        elif kind == "downloaded":
            self._downloaded_path = Path(payload.path)
            self._show_downloaded(payload)
        elif kind == "download_error":
            self.error_code = str(payload or "")
            self._show_download_error()
        elif kind == "download_cancelled":
            self._show_available()

    # ----- state rendering ----------------------------------------------
    def _set_notes(self, text: str) -> None:
        text = str(text or "").strip()
        if text:
            self.notes_view.setMarkdown(text)
            self.notes_view.setVisible(True)
            self._stretch.changeSize(0, 0, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Minimum)
        else:
            self.notes_view.clear()
            self.notes_view.setVisible(False)
            self._stretch.changeSize(0, 0, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)
        self.layout().invalidate()

    def _set_detail(self, text: str) -> None:
        text = str(text or "").strip()
        self.detail_label.setText(text)
        self.detail_label.setVisible(bool(text))

    def _set_progress_visible(self, visible: bool, *, busy: bool = False) -> None:
        self.progress_bar.setVisible(bool(visible))
        self.progress_label.setVisible(False)
        if visible:
            if busy:
                self.progress_bar.setRange(0, 0)
            else:
                self.progress_bar.setRange(0, 100)
                self.progress_bar.setValue(0)

    def _set_primary(self, text: str = "", action: str | None = None) -> None:
        self._primary_action = action if text else None
        self.primary_button.setText(text)
        self.primary_button.setVisible(bool(text))

    def _set_release_visible(self, visible: bool) -> None:
        self.release_button.setVisible(bool(visible))

    def _set_close_button(self, text: str) -> None:
        self.close_button.setText(text)
        self.close_button.setEnabled(True)

    def _release_url(self) -> str:
        if self._info is not None and self._info.html_url:
            return self._info.html_url
        return update_core.GITHUB_RELEASES_PAGE

    def _show_checking(self) -> None:
        self.state = "checking"
        self.status_label.setText(self.tr("正在检查更新…"))
        self._set_detail("")
        self._set_notes("")
        self._set_progress_visible(True, busy=True)
        self._set_release_visible(False)
        self._set_primary()
        self._set_close_button(self.tr("取消"))

    def _show_up_to_date(self) -> None:
        self.state = "up_to_date"
        self.status_label.setText(
            self.tr("当前已是最新版本（v{version}）").format(version=self._current_version)
        )
        self._set_detail(self.tr("未发现新版本。"))
        self._set_notes("")
        self._set_progress_visible(False)
        self._set_release_visible(True)
        self._set_primary(self.tr("重新检查"), "retry_check")
        self._set_close_button(self.tr("关闭"))

    def _show_check_error(self) -> None:
        self.state = "check_error"
        self.status_label.setText(self.tr("检查更新失败"))
        self._set_detail(self.tr("请检查网络连接后重试。"))
        self._set_notes("")
        self._set_progress_visible(False)
        self._set_release_visible(False)
        self._set_primary(self.tr("重试"), "retry_check")
        self._set_close_button(self.tr("关闭"))

    def _show_available(self) -> None:
        info = self._info
        if info is None:
            self._show_check_error()
            return
        self.state = "available"
        self.status_label.setText(
            self.tr("发现新版本 v{latest}（当前版本 v{current}）").format(
                latest=info.latest_version, current=self._current_version
            )
        )
        can_install = can_auto_install(system=self._system, packaged=self._packaged)
        asset = info.asset_for(system=self._system, machine=self._machine)
        if can_install and asset is not None:
            detail = self.tr("点击“下载并安装”，软件会自动下载、校验、安装更新并重新启动。")
        elif not self._packaged:
            detail = self.tr("当前为源码运行环境，无法自动安装更新，请前往 GitHub Releases 下载安装包。")
        else:
            detail = self.tr("当前平台暂没有可直接下载的安装包，请前往发布页手动下载。")
        self._set_detail(detail)
        self._set_notes(info.notes or self.tr("此版本未提供更新说明。"))
        self._set_progress_visible(False)
        self._set_release_visible(True)
        if can_install and asset is not None:
            self._set_primary(self.tr("下载并安装"), "download")
            self._set_close_button(self.tr("稍后"))
        else:
            self._set_primary()
            self._set_close_button(self.tr("关闭"))

    def _show_downloading(self, info: update_core.UpdateInfo) -> None:
        self.state = "downloading"
        self.status_label.setText(self.tr("正在下载 v{version}…").format(version=info.latest_version))
        asset = info.asset_for(system=self._system, machine=self._machine)
        self._set_detail(
            self.tr("安装包：{name}").format(name=asset.name) if asset is not None else ""
        )
        self._set_notes(info.notes or "")
        self._set_progress_visible(True, busy=True)
        self._set_release_visible(False)
        self._set_primary()
        self._set_close_button(self.tr("取消下载"))

    def _update_progress(self, downloaded: int, total: int) -> None:
        if self.state != "downloading":
            return
        if total > 0:
            self.progress_bar.setRange(0, 100)
            percent = min(100, int(downloaded * 100 / total))
            self.progress_bar.setValue(percent)
            self.progress_label.setText(
                self.tr("已下载 {done} / {total}（{percent}%）").format(
                    done=_format_bytes(downloaded),
                    total=_format_bytes(total),
                    percent=percent,
                )
            )
        else:
            self.progress_bar.setRange(0, 0)
            self.progress_label.setText(
                self.tr("已下载 {done}").format(done=_format_bytes(downloaded))
            )
        self.progress_label.setVisible(True)

    def _show_downloaded(self, result: update_core.DownloadedUpdate) -> None:
        info = self._info
        self.state = "downloaded"
        version = info.latest_version if info is not None else ""
        self.status_label.setText(self.tr("下载完成，可以安装更新"))
        if result.verified:
            detail = self.tr(
                "新版本 v{version} 已下载并通过 SHA-256 校验。点击“安装并重启”后，"
                "QTracker 会自动关闭、安装更新并重新启动。"
            ).format(version=version)
        else:
            detail = self.tr(
                "新版本 v{version} 已下载（发布页未提供校验信息）。点击“安装并重启”后，"
                "QTracker 会自动关闭、安装更新并重新启动。"
            ).format(version=version)
        self._set_detail(detail)
        self._set_notes(info.notes if info is not None else "")
        self._set_progress_visible(True, busy=False)
        self.progress_bar.setValue(100)
        self._set_release_visible(False)
        self._set_primary(self.tr("安装并重启"), "install")
        self._set_close_button(self.tr("稍后"))

    def _show_download_error(self) -> None:
        self.state = "download_error"
        self.status_label.setText(self.tr("下载更新失败"))
        self._set_detail(self.tr("请检查网络连接后重试。"))
        self._set_progress_visible(False)
        self._set_release_visible(True)
        self._set_primary(self.tr("重试下载"), "retry_download")
        self._set_close_button(self.tr("关闭"))

    # ----- actions -------------------------------------------------------
    def _on_primary_clicked(self) -> None:
        action = self._primary_action
        if action == "retry_check":
            self.start_check(force=True)
        elif action in ("download", "retry_download"):
            self.start_download()
        elif action == "install" and self._downloaded_path is not None:
            self._pending_install_path = self._downloaded_path
            self._timer.stop()
            super().accept()

    def _open_release_page(self) -> None:
        QDesktopServices.openUrl(QUrl(self._release_url()))

    def _on_close_clicked(self) -> None:
        if self.state == "downloading":
            self._cancel_event.set()
            self.status_label.setText(self.tr("正在取消下载…"))
            self._set_primary()
            self.close_button.setEnabled(False)
            return
        self.reject()

    def reject(self) -> None:  # noqa: N802
        self._cancel_event.set()
        self._timer.stop()
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._cancel_event.set()
        self._timer.stop()
        super().closeEvent(event)
