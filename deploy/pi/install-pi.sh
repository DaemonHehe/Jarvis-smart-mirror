#!/usr/bin/env bash
# All-in-One installer for Raspberry Pi 5 (1 GB RAM) running Gemini Live + local OpenWakeWord.
# Installs a lean Python venv, jarvis-backend.service, and jarvis-mirror-kiosk.service.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SERVICE_DIR="${HOME}/.config/systemd/user"
BACKEND_SERVICE="${SERVICE_DIR}/jarvis-backend.service"
KIOSK_SERVICE="${SERVICE_DIR}/jarvis-mirror-kiosk.service"
MIRROR_URL="${JARVIS_MIRROR_URL:-http://127.0.0.1:8000/mirror}"
if [[ "${JARVIS_MIRROR_LITE:-0}" == "1" ]]; then
  MIRROR_URL="${MIRROR_URL}?lite=1"
fi

echo "==> Checking Chromium..."
if ! command -v chromium >/dev/null 2>&1 && ! command -v chromium-browser >/dev/null 2>&1; then
  echo "Chromium is required. Install system packages first:"
  echo "  sudo apt update && sudo apt install -y chromium python3-venv portaudio19-dev libasound2-dev"
  exit 1
fi
CHROMIUM="$(command -v chromium || command -v chromium-browser)"

echo "==> Setting up lean Python environment (requirements-pi.txt)..."
if [[ ! -x "${ROOT}/.venv/bin/python" ]]; then
  python3 -m venv "${ROOT}/.venv"
fi
"${ROOT}/.venv/bin/python" -m pip install --upgrade pip
"${ROOT}/.venv/bin/python" -m pip install -r "${ROOT}/backend/requirements-pi.txt"

if [[ ! -f "${ROOT}/.env" ]]; then
  cp "${ROOT}/.env.pi.sample" "${ROOT}/.env"
  chmod 600 "${ROOT}/.env"
  echo "==> Created ${ROOT}/.env from .env.pi.sample (add your GEMINI_API_KEY before use)."
fi

mkdir -p "${SERVICE_DIR}"

cat > "${BACKEND_SERVICE}" <<EOF
[Unit]
Description=Jarvis Smart Mirror Backend (Pi 5 Cloud-AI Mode)
After=network-online.target sound.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=${ROOT}
ExecStart=${ROOT}/start_jarvis.sh
Restart=always
RestartSec=3
MemoryHigh=380M
MemoryMax=450M

[Install]
WantedBy=default.target
EOF

cat > "${KIOSK_SERVICE}" <<EOF
[Unit]
Description=Jarvis Smart Mirror Chromium Kiosk
After=graphical-session.target network-online.target jarvis-backend.service
Wants=network-online.target jarvis-backend.service

[Service]
ExecStart=${CHROMIUM} --kiosk --noerrdialogs --disable-infobars --disable-session-crashed-bubble --disable-extensions --disable-background-networking --disable-sync --disable-translate --disk-cache-size=33554432 --media-cache-size=16777216 --autoplay-policy=no-user-gesture-required ${MIRROR_URL}
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now jarvis-backend.service jarvis-mirror-kiosk.service

echo ""
echo "Jarvis Pi 5 all-in-one services installed!"
echo "  1. Set GEMINI_API_KEY in ${ROOT}/.env"
echo "  2. Restart backend: systemctl --user restart jarvis-backend"
echo "  3. Recommended on 1 GB Pi 5: ensure zram swap is enabled (sudo apt install -y zram-tools)"
echo "  4. Phone face URL: http://$(hostname -I | awk '{print $1}'):8000/face"
