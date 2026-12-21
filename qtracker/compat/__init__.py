"""Compatibility helpers (allowed to depend on PySide6)."""

from qtracker.compat.legacy_config import (
    LegacyImportResult,
    LegacyStartupResult,
    first_run_migration,
    import_legacy_config,
)

__all__ = [
    "LegacyImportResult",
    "LegacyStartupResult",
    "first_run_migration",
    "import_legacy_config",
]
