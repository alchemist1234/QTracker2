$ErrorActionPreference = "Stop"
uv sync
uv run ruff check .
$env:QT_QPA_PLATFORM = "offscreen"
uv run pytest -q
