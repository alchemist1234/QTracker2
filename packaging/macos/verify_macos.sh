#!/usr/bin/env bash
set -euo pipefail
APP="${1:-dist/macos/QTracker.app}"
EXE="$APP/Contents/MacOS/QTracker"
QT_QPA_PLATFORM=offscreen "$EXE" --version
QT_QPA_PLATFORM=offscreen "$EXE" --smoke-test
uv run python scripts/verify_bundle.py "$APP" --exe "$EXE" --skip-run
