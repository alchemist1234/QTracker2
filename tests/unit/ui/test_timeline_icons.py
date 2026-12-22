"""Tests for compact icon-only timeline playback controls."""

from __future__ import annotations

import resources_rc  # noqa: F401
from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QToolButton

from qtracker.ui.timeline.timeline_bar import TimelineBar


def test_timeline_playback_controls_are_compact_icon_buttons(qapp, qtbot):
    bar = TimelineBar()
    qtbot.addWidget(bar)
    for button in (bar.play_button, bar.prev_button, bar.next_button, bar.loop_button):
        assert isinstance(button, QToolButton)
        assert button.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly
        assert button.iconSize() == QSize(18, 18)
        assert button.width() == 26 and button.height() == 26
        assert not button.icon().isNull()
        assert button.toolTip()

    # Icon buttons keep accessible/text labels and swap play/pause icons.
    assert bar.play_button.text() == "播放"
    assert bar.prev_button.text() == "上一帧"
    assert bar.next_button.text() == "下一帧"
    assert bar.loop_button.text() == "循环"
    bar.set_playing(True)
    assert bar.play_button.text() == "暂停"
    assert bar.play_button.accessibleName() == "暂停"
    bar.set_playing(False)
    assert bar.play_button.text() == "播放"

    # Frame step buttons still emit the expected frame requests.
    bar.set_frame_count(5)
    bar.set_current_frame(2)
    frames = []
    bar.sig_frame_requested.connect(frames.append)
    bar.prev_button.click()
    assert frames[-1] == 1
    bar.next_button.click()
    assert frames[-1] == 2

    # Loop button remains checkable and emits toggle signal.
    loop_states = []
    bar.sig_loop_changed.connect(loop_states.append)
    bar.loop_button.click()
    assert bar.loop_button.isChecked() is True
    assert loop_states[-1] is True
    bar.loop_button.click()
    assert loop_states[-1] is False
