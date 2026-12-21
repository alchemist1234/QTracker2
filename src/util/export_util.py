"""Export extension / codec helpers."""

from __future__ import annotations

import os

EXPORT_CODECS = {
    ".avi": "XVID",
    ".flv": "FLV1",
    ".mp4": "X264",
    ".ogv": "THEO",
}


def resolve_export_format(file_path: str) -> tuple[str, str]:
    """Return ``(lowercase_extension, fourcc)`` or raise ValueError."""
    _, ext = os.path.splitext(file_path)
    ext_lower = ext.lower()
    if ext_lower not in EXPORT_CODECS:
        supported = "、".join(sorted(EXPORT_CODECS))
        raise ValueError(f"不支持的导出格式：{ext or '(无扩展名)'}，支持 {supported}")
    return ext_lower, EXPORT_CODECS[ext_lower]
