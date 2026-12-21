"""Legacy utilities retained as thin wrappers over core helpers."""

from qtracker.core.util import (
    angle_to_y,
    distance,
    split_indexes_text,
    suggest_next_particle_id,
)
from PySide6.QtGui import QColor
from PySide6.QtCore import QRandomGenerator


def random_color() -> QColor:
    """随机颜色"""
    return QColor.fromHsl(int(QRandomGenerator.global_().bounded(360) % 360),
                          int(QRandomGenerator.global_().bounded(256) % 256),
                          int(QRandomGenerator.global_().bounded(256) % 256))


__all__ = ["angle_to_y", "distance", "random_color", "split_indexes_text", "suggest_next_particle_id"]
