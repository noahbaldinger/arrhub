#!/bin/sh
# Build the arrhub APK inside Docker (no Android Studio or SDK needed on the host).
#
#   android/build.sh [path/to/signing-dir]
#
# Two steps, so the signing key never sits next to downloaded code:
#   1. build  - Gradle + Android SDK compile an UNSIGNED release APK (network on, no key mounted)
#   2. sign   - zipalign + apksigner in a container with NO network and the key mounted read-only
#
# The signing dir holds arrhub-release.jks and signing.env (ANDROID_KEY_ALIAS, ANDROID_KEYSTORE_PASSWORD,
# ANDROID_KEY_PASSWORD). Keep it out of git and back it up: Android only installs updates signed with the same key.
# Without a signing dir you get a debug-signed APK for testing (it cannot be updated by a later release build).
# The Android SDK and Gradle caches live in Docker volumes, so only the first build downloads them.
#
# Optional android/local.env (kept out of git) sets your own build:
#   ARRHUB_APP_ID=com.example.arrhub          # package name; keep it fixed once installed, or updates won't apply
#   ARRHUB_DEFAULT_URL=https://arr.example.com # address the app opens on first start (empty: it asks)
#   ARRHUB_AUTH_HOST=auth.example.com          # sign-in server allowed to open inside the app
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
ARRHUB_APP_ID="" ARRHUB_DEFAULT_URL="" ARRHUB_AUTH_HOST=""
# shellcheck disable=SC1091
[ -f "$HERE/local.env" ] && . "$HERE/local.env"
SIGN="${1:-}"
IMAGE="gradle:8.11.1-jdk17"
TOOLS_ZIP="commandlinetools-linux-11076708_latest.zip"
TOOLS_SHA256="2d2d50857e4eb553af5a6dc3ad507a17adf43d115264b1afc116f95c92e5e258"
# versionCode must grow with every build and stay below 2^31: 2100000000 + minutes since 2026-01-01 (good for ~90 years)
VERSION="${ARRHUB_APP_VERSION:-$((2100000000 + ($(date +%s) - 1767225600) / 60))}"
NAME="$(date +%Y.%m.%d-%H%M)"
TASK="assembleRelease"
[ -z "$SIGN" ] && TASK="assembleDebug"
mkdir -p "$HERE/dist"

# the cache volumes are created root-owned; hand them to the building user once
docker run --rm -v arrhub-android-sdk:/sdk -v arrhub-gradle-cache:/gradle-cache "$IMAGE" \
  chown "$(id -u):$(id -g)" /sdk /gradle-cache

echo "== build ($TASK, version $NAME / $VERSION)"
docker run --rm -u "$(id -u):$(id -g)" \
  -v "$HERE":/src -w /src \
  -v arrhub-android-sdk:/sdk -v arrhub-gradle-cache:/gradle-cache \
  -e ANDROID_HOME=/sdk -e GRADLE_USER_HOME=/gradle-cache -e HOME=/gradle-cache \
  -e GITHUB_RUN_NUMBER="$VERSION" -e ARRHUB_VERSION_NAME="$NAME" \
  -e ARRHUB_APP_ID="$ARRHUB_APP_ID" -e ARRHUB_DEFAULT_URL="$ARRHUB_DEFAULT_URL" -e ARRHUB_AUTH_HOST="$ARRHUB_AUTH_HOST" \
  -e TOOLS_ZIP="$TOOLS_ZIP" -e TOOLS_SHA256="$TOOLS_SHA256" -e TASK="$TASK" \
  "$IMAGE" sh -euc '
    if [ ! -x /sdk/cmdline-tools/latest/bin/sdkmanager ]; then
      echo "Downloading Android command-line tools (first build only)…"
      cd /tmp && curl -fsSLo tools.zip "https://dl.google.com/android/repository/$TOOLS_ZIP"
      echo "$TOOLS_SHA256  tools.zip" | sha256sum -c -
      mkdir -p /sdk/cmdline-tools && unzip -q tools.zip -d /sdk/cmdline-tools && mv /sdk/cmdline-tools/cmdline-tools /sdk/cmdline-tools/latest
    fi
    yes | /sdk/cmdline-tools/latest/bin/sdkmanager --licenses >/dev/null 2>&1 || true
    /sdk/cmdline-tools/latest/bin/sdkmanager --install "platforms;android-35" "build-tools;35.0.0" >/dev/null
    cd /src && gradle --no-daemon -q "$TASK"
  '

if [ -z "$SIGN" ]; then
  cp "$HERE/app/build/outputs/apk/debug/app-debug.apk" "$HERE/dist/arrhub-debug.apk"
  OUT="$HERE/dist/arrhub-debug.apk"
else
  SIGN="$(cd "$SIGN" && pwd)"
  echo "== sign (offline)"
  docker run --rm --network none -u "$(id -u):$(id -g)" \
    -v "$HERE":/src -w /src -v arrhub-android-sdk:/sdk:ro -v "$SIGN":/signing:ro \
    --env-file "$SIGN/signing.env" \
    "$IMAGE" sh -euc '
      BT=/sdk/build-tools/35.0.0
      $BT/zipalign -p -f 4 app/build/outputs/apk/release/app-release-unsigned.apk /tmp/aligned.apk
      $BT/apksigner sign --ks /signing/arrhub-release.jks --ks-key-alias "$ANDROID_KEY_ALIAS" \
        --ks-pass env:ANDROID_KEYSTORE_PASSWORD --key-pass env:ANDROID_KEY_PASSWORD --v4-signing-enabled false \
        --out /tmp/signed.apk /tmp/aligned.apk
      $BT/apksigner verify --print-certs /tmp/signed.apk | head -2
      cp /tmp/signed.apk dist/arrhub.apk.new
    '
  OUT="$HERE/dist/arrhub.apk"
  mv "$OUT.new" "$OUT"  # swap in whole, so arrhub never serves a half-written file
  # arrhub serves this build to the app as an update (only release builds: a debug build can't update a release)
  printf '{"versionCode": %s, "versionName": "%s"}\n' "$VERSION" "$NAME" > "$HERE/dist/arrhub.json.new"
  chmod 644 "$HERE/dist/arrhub.json.new" && mv "$HERE/dist/arrhub.json.new" "$HERE/dist/arrhub.json"
fi
chmod 644 "$OUT" 2>/dev/null || true
chmod 755 "$HERE/dist" 2>/dev/null || true
echo "APK: $OUT"
echo "SHA-256: $(sha256sum "$OUT" | cut -d' ' -f1)"
