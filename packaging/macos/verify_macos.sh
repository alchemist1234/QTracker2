#!/usr/bin/env bash
set -euo pipefail
APP="${1:-dist/macos/QTracker.app}"
if [[ ! -d "$APP" ]]; then
  echo "ERROR: QTracker.app not found: $APP" >&2
  exit 1
fi
APP="$(cd "$APP" && pwd)"
EXE="$APP/Contents/MacOS/QTracker"
if [[ ! -x "$EXE" ]]; then
  echo "ERROR: executable not found: $EXE" >&2
  exit 1
fi
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
QT_QPA_PLATFORM=offscreen "$EXE" --version
QT_QPA_PLATFORM=offscreen "$EXE" --smoke-test
uv run python scripts/verify_bundle.py "$APP" --exe "$EXE" --skip-run
