"""Tests for content-fit toast heights and fade-out behavior."""

from __future__ import annotations

from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

from qtracker.ui.widgets.toast import ToastWidget


def _make_host(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(500, 400)
    host.show()
    qtbot.waitExposed(host)
    toast = ToastWidget(host)
    return host, toast


def test_toast_frames_have_consistent_content_fitted_heights(qapp, qtbot):
    host, toast = _make_host(qtbot)
    short1 = toast.show_toast("info", "短消息")
    short2 = toast.show_toast("info", "另一条同样长度的提示")
    long_text = (
        "这是一条很长的通知消息，用来确认消息框高度会随文字内容自动换行增长，"
        "而不是被外层容器的固定高度拉伸或限制。"
    )
    long_frame = toast.show_toast("warning", long_text)
    toast.show()
    qapp.processEvents()

    # Single-line frames share one compact height; long frame grows for wrapped text.
    assert short1.height() == short2.height() == 34
    assert long_frame.height() > short1.height()
    # Toast container height is the sum of its frames, not a fixed 130px block.
    expected = short1.height() + short2.height() + long_frame.height() + 6 * 2
    assert toast.height() == expected
    assert toast.height() != 130
    assert toast.width() <= 440

    toast._remove(short1)
    qapp.processEvents()
    assert short2.height() == 34
    assert long_frame.height() > short1.height()
    assert toast.height() == short2.height() + long_frame.height() + 6


def test_toast_fades_out_before_removal(qapp, qtbot):
    _host_widget, toast = _make_host(qtbot)
    frame = toast.show_toast("info", "即将消失的通知", timeout_ms=200)
    toast.show()
    qapp.processEvents()
    assert toast.active_messages() == ["即将消失的通知"]

    toast._fade_out(frame)
    assert frame in toast._fading
    assert isinstance(frame.graphicsEffect(), QGraphicsOpacityEffect)
    qtbot.waitUntil(lambda: frame not in toast._fading and toast.active_messages() == [], timeout=3000)
    assert not toast.isVisible()
