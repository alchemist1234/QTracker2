#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
VERSION="3.5.0"
ARCH="$(uname -m)"
uv run python scripts/build.py --output-dir dist/macos --channel release "$@"
APP="dist/macos/QTracker.app"
if [[ ! -d "$APP" ]]; then
  APP="$(find dist/macos -maxdepth 2 -name 'QTracker.app' -type d | head -1)"
fi
if [[ -z "${MACOS_SIGN_IDENTITY:-}" || -z "${MACOS_NOTARY_APPLE_ID:-}" ]]; then
  echo "WARNING: signing/notarization credentials not configured; producing unsigned bundle" >&2
else
  packaging/macos/sign_notarize.sh "$APP" "dist/macos/QTracker-${VERSION}-${ARCH}.dmg"
fi
if [[ "${SKIP_DMG:-0}" != "1" ]]; then
  STAGING="$(mktemp -d)"
  cp -R "$APP" "$STAGING/QTracker.app"
  ln -s /Applications "$STAGING/Applications"
  hdiutil create -volname "QTracker ${VERSION}" -srcfolder "$STAGING" -ov -format UDZO "dist/macos/QTracker-${VERSION}-${ARCH}.dmg"
  rm -rf "$STAGING"
  hdiutil verify "dist/macos/QTracker-${VERSION}-${ARCH}.dmg"
fi
if [[ -x "packaging/macos/verify_macos.sh" ]]; then
  packaging/macos/verify_macos.sh "$APP"
fi
