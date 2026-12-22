#!/usr/bin/env bash
# Installs the APK that CI built on a running emulator and drives it against a local backend.
# usage: android-e2e.sh <app.apk> <test.apk> [previous-release.apk]
set -uo pipefail
APP=$1 TESTS=$2 PREVIOUS=${3:-}
PACKAGE=com.stockyari.v4
note() { echo "::notice title=$1::$2"; }
fail() { echo "::error title=$1::$2"; exit 1; }

if [ -n "$PREVIOUS" ] && [ -f "$PREVIOUS" ]; then
  adb install "$PREVIOUS" > /dev/null || fail "Upgrade check" "The previous release does not install on this emulator"
  result=$(adb install -r "$APP" 2>&1 | tr '\n' ' ')
  note "Installing V5 over V4" "$result"
  adb uninstall $PACKAGE > /dev/null 2>&1
fi

adb install "$APP" > /dev/null || fail "Install" "The V5 APK does not install"
adb install -r "$APP" > /dev/null || fail "Install" "The V5 APK does not install over itself"
adb install "$TESTS" > /dev/null || fail "Install" "The test APK does not install"
adb reverse tcp:8000 tcp:8000
curl -sf http://127.0.0.1:8000/api/health > /dev/null || fail "Backend" "The test backend is not running"

adb logcat -c
output=$(adb shell am instrument -w -e backendUrl http://localhost:8000 -e apiKey "$API_KEY" \
  $PACKAGE.test/androidx.test.runner.AndroidJUnitRunner 2>&1)
echo "$output"
adb shell am start -W -n $PACKAGE/.MainActivity > /dev/null; sleep 12
mkdir -p screenshots && adb exec-out screencap -p > screenshots/app-on-emulator.png
adb logcat -d > screenshots/logcat.txt
if adb logcat -d | grep -q "FATAL EXCEPTION.*$PACKAGE\|Process: $PACKAGE"; then fail "App crash" "See logcat.txt in the artifact"; fi

if echo "$output" | grep -q "^OK ("; then
  note "Android emulator tests" "$(echo "$output" | grep '^OK (')"
else
  echo "$output" | grep -E "Timed out|AssertionError|Exception|Error in|Tests run" | cut -c1-900 | head -8 | while read -r line; do
    echo "::error title=Android emulator tests::$line"
  done
  exit 1
fi
