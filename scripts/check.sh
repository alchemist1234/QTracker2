#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
uv sync --locked
uv run ruff check .
QT_QPA_PLATFORM=offscreen uv run pytest -q
