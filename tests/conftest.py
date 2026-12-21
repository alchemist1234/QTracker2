import os

# Must be set before any PySide6 import in tests (headless CI / local runs).
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
