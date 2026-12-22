"""Tests for compact preview duration formatting."""

from __future__ import annotations

import pytest

from qtracker.ui.main_window import format_duration_compact


@pytest.mark.parametrize(
    ("ms", "expected"),
    [
        (0, "0ms"),
        (850, "850ms"),
        (999, "999ms"),
        (999.6, "1s"),
        (1000, "1s"),
        (1200, "1.2s"),
        (9940, "9.9s"),
        (9960, "10s"),
        (12340, "12s"),
        (59600, "1m"),
        (60000, "1m"),
        (119000, "2m"),
        (599700, "10m"),
        (600000, "10m"),
        (3599000, "1h"),
        (3600000, "1h"),
        (43140000, "12h"),
        (-5, "0ms"),
    ],
)
def test_format_duration_compact(ms, expected):
    assert format_duration_compact(ms) == expected
