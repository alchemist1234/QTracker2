#!/usr/bin/env bash
# Sign, notarize and staple a QTracker .app (or build dmg around it).
set -euo pipefail
APP="${1:?usage: sign_notarize.sh QTracker.app [output.dmg]}"
DMG="${2:-}"
IDENTITY="${MACOS_SIGN_IDENTITY:-}"
ENTITLEMENTS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/entitlements.plist"

if [[ -z "$IDENTITY" ]]; then
  echo "ERROR: MACOS_SIGN_IDENTITY is not set" >&2
  exit 1
fi

MAIN_EXE="$APP/Contents/MacOS/QTracker"
echo "Signing nested Mach-O binaries ..."
find "$APP" -type f \( -name '*.dylib' -o -name '*.so' -o -perm -111 \) ! -path "$MAIN_EXE" | while read -r bin; do
  if file "$bin" | grep -q "Mach-O"; then
    codesign --force --timestamp --options runtime --sign "$IDENTITY" --entitlements "$ENTITLEMENTS" "$bin"
  fi
done
echo "Signing app bundle ..."
codesign --force --timestamp --options runtime --sign "$IDENTITY" --entitlements "$ENTITLEMENTS" "$APP"
codesign --verify --strict --deep --verbose=2 "$APP"

if [[ -n "$DMG" ]]; then
  STAGING="$(mktemp -d)"
  cp -R "$APP" "$STAGING/QTracker.app"
  ln -s /Applications "$STAGING/Applications"
  hdiutil create -volname "QTracker" -srcfolder "$STAGING" -ov -format UDZO "$DMG"
  rm -rf "$STAGING"
  codesign --force --timestamp --sign "$IDENTITY" "$DMG"
  TARGET="$DMG"
else
  TARGET="$APP"
fi

if [[ -n "${MACOS_NOTARY_PROFILE:-}" ]] || [[ -n "${MACOS_NOTARY_APPLE_ID:-}" && -n "${MACOS_NOTARY_TEAM_ID:-}" && -n "${MACOS_NOTARY_PASSWORD:-}" ]]; then
  echo "Submitting for notarization ..."
  if [[ -n "${MACOS_NOTARY_PROFILE:-}" ]]; then
    xcrun notarytool submit "$TARGET" --keychain-profile "$MACOS_NOTARY_PROFILE" --wait
  else
    xcrun notarytool submit "$TARGET" \
      --apple-id "$MACOS_NOTARY_APPLE_ID" \
      --team-id "$MACOS_NOTARY_TEAM_ID" \
      --password "$MACOS_NOTARY_PASSWORD" --wait
  fi
  xcrun stapler staple "$TARGET"
  if [[ "$TARGET" == *.dmg ]]; then
    xcrun stapler validate "$TARGET"
    spctl -a -t open --context context:primary-signature -v "$TARGET" || true
  else
    xcrun stapler validate "$APP"
    spctl -a -vvv -t install "$APP" || true
  fi
else
  echo "WARNING: notarization credentials not set; skipped notarization (unsigned/adhoc artifact for internal testing)" >&2
fi
