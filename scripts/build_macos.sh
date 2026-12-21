#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
VERSION="$(uv run python -c 'import qtracker; print(qtracker.__version__)')"
ARCH="$(uname -m)"
uv run python scripts/build.py --output-dir dist/macos --channel release "$@"
APP="dist/macos/QTracker.app"
if [[ ! -d "$APP" ]]; then
  APP="$(find dist/macos -maxdepth 2 -name 'QTracker.app' -type d | head -1)"
fi
if [[ -z "${APP:-}" || ! -d "$APP" ]]; then
  echo "ERROR: QTracker.app not found under dist/macos" >&2
  exit 1
fi
DMG="dist/macos/QTracker-${VERSION}-${ARCH}.dmg"
SIGNED_DMG=0
if [[ -z "${MACOS_SIGN_IDENTITY:-}" ]]; then
  echo "WARNING: signing credentials not configured; producing unsigned bundle" >&2
else
  packaging/macos/sign_notarize.sh "$APP" "$DMG"
  SIGNED_DMG=1
fi
if [[ "${SKIP_DMG:-0}" != "1" && "$SIGNED_DMG" != "1" ]]; then
  STAGING="$(mktemp -d)"
  trap 'rm -rf "$STAGING"' EXIT
  cp -R "$APP" "$STAGING/QTracker.app"
  ln -s /Applications "$STAGING/Applications"
  hdiutil create -volname "QTracker ${VERSION}" -srcfolder "$STAGING" -ov -format UDZO "$DMG"
  rm -rf "$STAGING"
  trap - EXIT
  hdiutil verify "$DMG"
fi
bash packaging/macos/verify_macos.sh "$APP"
