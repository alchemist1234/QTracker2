"""Canvas tool identifiers."""

from __future__ import annotations

from enum import StrEnum


class CanvasTool(StrEnum):
    SELECT = "select"
    PAN = "pan"
    ADD = "add"
    ROI = "roi"
    MEASURE = "measure"
    SAMPLE_PICK = "sample_pick"


__all__ = ["CanvasTool"]
