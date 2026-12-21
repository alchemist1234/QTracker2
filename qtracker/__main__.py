"""Allow ``python -m qtracker`` to launch the GUI application."""

from qtracker.app import main

if __name__ == "__main__":
    raise SystemExit(main())
