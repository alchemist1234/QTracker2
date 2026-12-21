"""Small Qt-free helpers used across core."""

from __future__ import annotations

import math
import re
from typing import Iterable

COLOR_PATTERN = re.compile(r"^#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")


def is_valid_hex_color(value: str) -> bool:
    return isinstance(value, str) and bool(COLOR_PATTERN.match(value))


def normalize_hex_color(value: str) -> str:
    """Validate and normalize a ``#RRGGBB``/``#AARRGGBB`` color to uppercase."""
    if not is_valid_hex_color(value):
        raise ValueError(f"无效的颜色格式: {value!r}（应为 #RRGGBB 或 #AARRGGBB）")
    return value.upper()


def split_indexes_text(text: str) -> set[int]:
    """Parse particle index expressions like ``1-5, 10 15`` into an int set."""
    arr = re.split("[, ]", text)
    indexes: set[int] = set()
    for token in arr:
        pos = token.find("-")
        if pos > 0:
            left = token[:pos]
            right = token[pos + 1:]
            if left.isdecimal() and right.isdecimal():
                min_index = min(int(left), int(right))
                max_index = max(int(left), int(right))
                indexes.update(range(min_index, max_index + 1))
        elif token.isdecimal():
            indexes.add(int(token))
    return indexes


def suggest_next_particle_id(existing_ids: Iterable[object]) -> int:
    """Suggest the next unused (1-based) particle ID."""
    max_id = 0
    for raw in existing_ids:
        try:
            value = int(raw)
        except (TypeError, ValueError):
            continue
        if value > max_id:
            max_id = value
    return max_id + 1


def angle_to_y(x1: float, y1: float, x2: float, y2: float) -> float:
    """Angle of vector (x1,y1)->(x2,y2) relative to +y, clockwise in [0, 360)."""
    dx = x2 - x1
    dy = y2 - y1
    if dy == 0:
        return 0 if dx == 0 else 90 if dx > 0 else 270
    arc = math.atan(dx / dy)
    angle = math.degrees(arc)
    if dy < 0:
        angle += 180
    if angle < 0:
        angle += 360
    return angle


def distance(x1: float, y1: float, x2: float, y2: float) -> float:
    """Euclidean distance between two points."""
    return math.sqrt((x2 - x1) ** 2 + (y2 - y1) ** 2)
