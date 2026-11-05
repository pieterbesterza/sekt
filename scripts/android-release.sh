#!/usr/bin/env bash
# Build the Android app for Google Play. Usage:
#   scripts/android-release.sh            bump the version (code +1, name +0.1) and build everything
#   scripts/android-release.sh --no-bump  rebuild the current version
# Outputs (frontend/android/app/build/outputs): bundle/release/app-release.aab (upload this to Play),
# apk/release/app-release.apk (signed with the upload key, installable for testing), apk/debug/app-debug.apk.
set -euo pipefail
cd "$(dirname "$0")/../frontend"
V=android/app/version.properties
if [[ "${1:-}" != "--no-bump" ]]; then
  code=$(( $(grep '^code=' $V | cut -d= -f2) + 1 ))
  name=$(grep '^name=' $V | cut -d= -f2 | awk -F. '{printf "%d.%d", $1, $2 + 1}')
  printf "code=%s\nname=%s\n" "$code" "$name" > $V
fi
echo "Building SEKT $(grep '^name=' $V | cut -d= -f2) ($(grep '^code=' $V | cut -d= -f2))"
npm run build:android
export JAVA_HOME=${JAVA_HOME:-$(ls -d ~/.local/opt/jdk-21* | head -1)} ANDROID_HOME=${ANDROID_HOME:-~/Android/Sdk}
(cd android && ./gradlew assembleDebug assembleRelease bundleRelease --no-daemon -q)
ls -la android/app/build/outputs/bundle/release/app-release.aab android/app/build/outputs/apk/release/app-release.apk
