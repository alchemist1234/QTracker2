"""Canvas tool identifiers."""

from __future__ import annotations

from enum import Enum


class CanvasTool(str, Enum):
    SELECT = "select"
    PAN = "pan"
    ADD = "add"
    ROI = "roi"
    MEASURE = "measure"
    SAMPLE_PICK = "sample_pick"


__all__ = ["CanvasTool"]
