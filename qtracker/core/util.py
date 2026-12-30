"""Small Qt-free helpers used across core."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable

COLOR_PATTERN = re.compile(r"^#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\Z")


def is_valid_hex_color(value: str) -> bool:
    return isinstance(value, str) and bool(COLOR_PATTERN.match(value))


def hex_to_rgba(value: str) -> tuple[int, int, int, int]:
    """Parse #RRGGBB or #AARRGGBB into (r, g, b, a)."""
    if not is_valid_hex_color(value):
        raise ValueError(f"无效的颜色格式: {value!r}")
    text = value[1:]
    if len(text) == 6:
        return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16), 255
    return int(text[2:4], 16), int(text[4:6], 16), int(text[6:8], 16), int(text[0:2], 16)


def rgba_to_hex(r: int, g: int, b: int, a: int = 255) -> str:
    r = max(0, min(255, int(round(r))))
    g = max(0, min(255, int(round(g))))
    b = max(0, min(255, int(round(b))))
    a = max(0, min(255, int(round(a))))
    if a == 255:
        return f"#{r:02X}{g:02X}{b:02X}"
    return f"#{a:02X}{r:02X}{g:02X}{b:02X}"


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    r, g, b, _ = hex_to_rgba(value)
    return r, g, b


def rgb_to_hex(r: int, g: int, b: int) -> str:
    return rgba_to_hex(r, g, b, 255)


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
            right = token[pos + 1 :]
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
