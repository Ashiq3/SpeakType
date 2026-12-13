#!/usr/bin/env bash
# Manual/emulator-only smoke test. This is NOT a CI gate: it needs a running
# emulator (or an adb reachable device/emulator) and is run by hand, never
# wired into required CI.
set -euo pipefail

package_name="com.ashiqe.voicebeam"
apk_path="app/build/outputs/apk/debug/app-debug.apk"
log_path="app/build/outputs/apk/debug/emulator-smoke-test.log"
mkdir -p "$(dirname "$log_path")"

# --- Prerequisites -----------------------------------------------------------
# adb is normally on PATH; some emulator harnesses drop it at $RUNNER_TEMP/adb.
ADB_BIN=""
if command -v adb >/dev/null 2>&1; then
  ADB_BIN="$(command -v adb)"
elif [ -n "${RUNNER_TEMP:-}" ] && [ -x "$RUNNER_TEMP/adb" ]; then
  ADB_BIN="$RUNNER_TEMP/adb"
fi
if [ -z "$ADB_BIN" ]; then
  echo "Prerequisite missing: adb not found on PATH or at \$RUNNER_TEMP/adb." >&2
  echo "Start an emulator (or point PATH at platform-tools) and retry. This script is" >&2
  echo "manual/emulator-only and is not part of required CI." >&2
  exit 1
fi
adb() { "$ADB_BIN" "$@"; }

if [ ! -f "$apk_path" ]; then
  echo "Prerequisite missing: debug APK not found at $apk_path." >&2
  echo "Build it first with: ./gradlew assembleDebug" >&2
  exit 1
fi

# Scratch files (uiautomator dumps) need a writable temp dir.
RUNNER_TEMP="${RUNNER_TEMP:-$(mktemp -d)}"
export RUNNER_TEMP

save_logcat() {
  adb logcat -d -b crash -b main -b system -v threadtime >"$log_path" 2>/dev/null || true
}
trap save_logcat EXIT

# Tap the centre of the first UI node whose text (or content description)
# equals $1. Arguments: label, human-readable description for errors.
tap_by_text() {
  local label="$1"
  local description="$2"
  adb shell uiautomator dump /sdcard/voicebeam-window.xml >/dev/null
  adb pull /sdcard/voicebeam-window.xml "$RUNNER_TEMP/voicebeam-window.xml" >/dev/null
  local coords
  coords="$(python3 - "$RUNNER_TEMP/voicebeam-window.xml" "$label" <<'PY'
import re
import sys
import xml.etree.ElementTree as ET

root = ET.parse(sys.argv[1]).getroot()
target = sys.argv[2]
for node in root.iter("node"):
    if node.attrib.get("text") == target or node.attrib.get("content-desc") == target:
        match = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.attrib["bounds"])
        if match:
            left, top, right, bottom = map(int, match.groups())
            print((left + right) // 2, (top + bottom) // 2)
            break
else:
    raise SystemExit(f"{target!r} was not visible in the app UI.")
PY
)" || { echo "$description" >&2; exit 1; }
  # shellcheck disable=SC2086 # coords is intentionally two words: x y
  adb shell input tap $coords
}

adb install -r "$apk_path"
adb shell pm grant "$package_name" android.permission.CAMERA
adb shell am force-stop "$package_name"
adb logcat -c
adb shell am start -W -n "$package_name/.MainActivity"
sleep 3

if ! adb shell pidof "$package_name" >/dev/null 2>&1; then
  echo "The app process exited after launch." >&2
  exit 1
fi

# The app opens on the Talk page; Pair with PC lives behind Settings.
tap_by_text "Settings" "The Talk/Settings switch was not visible on the Talk page."
sleep 2
tap_by_text "Pair with PC" "Pair with PC button was not visible in the Settings UI after tapping Settings."
sleep 4
if ! adb shell dumpsys activity activities | grep -Fq "com.journeyapps.barcodescanner.CaptureActivity"; then
  echo "Tapping Pair with PC did not open the QR scanner activity." >&2
  adb shell dumpsys activity activities | grep -E "mResumedActivity|topResumedActivity" >&2 || true
  exit 1
fi

adb shell input keyevent 4
sleep 2
if ! adb shell pidof "$package_name" >/dev/null 2>&1; then
  echo "The app process exited after returning from the QR scanner." >&2
  exit 1
fi

echo "PASS: app launched, Talk -> Settings -> Pair with PC opened the QR scanner, and the app survived returning from it."
