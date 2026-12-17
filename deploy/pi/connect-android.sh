#!/usr/bin/env bash
# Bridges an old Android phone over USB to the Raspberry Pi 5 backend so the phone can act as:
#   1. Jarvis Robot Face + Microphone + 3.5mm Speaker (via Chrome at http://localhost:8000/face -> tap AUDIO)
#   2. Optional Camera snapshot source (via Android "IP Webcam" app at http://127.0.0.1:8080/shot.jpg)
set -euo pipefail

JARVIS_PORT="${JARVIS_PORT:-8000}"
CAMERA_PORT="${JARVIS_CAMERA_PORT:-8080}"

if ! command -v adb >/dev/null 2>&1; then
  echo "adb is required. Install it on the Raspberry Pi with:"
  echo "  sudo apt update && sudo apt install -y android-tools-adb"
  exit 1
fi

echo "==> Waiting for USB Android device (enable USB Debugging on the phone)..."
adb wait-for-device

echo "==> Forwarding Pi :${JARVIS_PORT} -> Android localhost:${JARVIS_PORT}..."
adb reverse "tcp:${JARVIS_PORT}" "tcp:${JARVIS_PORT}"

echo "==> Forwarding Android IP Webcam :${CAMERA_PORT} -> Pi localhost:${CAMERA_PORT}..."
adb forward "tcp:${CAMERA_PORT}" "tcp:${CAMERA_PORT}" || true

echo ""
echo "Android USB bridge active!"
echo "  1. Plug your 3.5mm speaker into the Android phone's headphone jack."
echo "  2. Open Chrome on the Android phone and go to:  http://localhost:${JARVIS_PORT}/face"
echo "  3. Tap 'AUDIO' at the top-left of the robot face to enable the phone mic & 3.5mm speaker."
echo "  4. (Optional Camera) Install 'IP Webcam' on Android, start server on port ${CAMERA_PORT},"
echo "     and set JARVIS_CAMERA_SNAPSHOT_URL=http://127.0.0.1:${CAMERA_PORT}/shot.jpg in .env."
