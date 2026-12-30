"""QTracker microscale particle tracking."""

__version__ = "3.0.1"


def build_info() -> dict:
    """Return build metadata (version, git SHA, channel and GUI/runtime versions)."""
    from qtracker.build_info import get_build_info

    return get_build_info()
