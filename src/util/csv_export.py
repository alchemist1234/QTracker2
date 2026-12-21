"""CSV export helper with Excel-friendly UTF-8 BOM."""

from __future__ import annotations

import csv
from typing import Iterable, Sequence


def write_csv_rows(
    file_name: str, rows: Iterable[Sequence[object]], encoding: str = "utf-8-sig"
) -> None:
    """Write CSV rows using UTF-8 with BOM so Excel displays Chinese correctly."""
    with open(file_name, "w", newline="", encoding=encoding) as file:
        writer = csv.writer(file)
        for row in rows:
            writer.writerow(row)
