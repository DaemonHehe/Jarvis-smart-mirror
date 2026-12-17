#!/usr/bin/env bash
# All-in-One installer for Raspberry Pi 5 (1 GB RAM) running Gemini Live + local OpenWakeWord.
# Installs a lean Python venv, jarvis-backend.service, and jarvis-mirror-kiosk.service.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SERVICE_DIR="${HOME}/.config/systemd/user"
BACKEND_SERVICE="${SERVICE_DIR}/jarvis-backend.service"
KIOSK_SERVICE="${SERVICE_DIR}/jarvis-mirror-kiosk.service"
MIRROR_URL="${JARVIS_MIRROR_URL:-http://127.0.0.1:8000/mirror}"
# Default to ?lite=1 on 1 GB Raspberry Pi 5 to disable blur layers and idle animations.
# Run with JARVIS_MIRROR_LITE=0 ./deploy/pi/install-pi.sh to keep full glass effects.
if [[ "${JARVIS_MIRROR_LITE:-1}" == "1" ]]; then
  MIRROR_URL="${MIRROR_URL}?lite=1"
fi

echo "==> Checking Chromium..."
if ! command -v chromium >/dev/null 2>&1 && ! command -v chromium-browser >/dev/null 2>&1; then
  echo "Chromium is required. Install system packages first:"
  echo "  sudo apt update && sudo apt install -y chromium python3-venv portaudio19-dev libasound2-dev zram-tools"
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
Environment=OMP_NUM_THREADS=1
Environment=OPENBLAS_NUM_THREADS=1
Environment=ORT_INTRA_OP_NUM_THREADS=1
Environment=MALLOC_ARENA_MAX=2
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=PYTHONOPTIMIZE=1
ExecStart=${ROOT}/start_jarvis.sh
Restart=always
RestartSec=3
MemoryHigh=320M
MemoryMax=420M

[Install]
WantedBy=default.target
EOF

cat > "${KIOSK_SERVICE}" <<EOF
[Unit]
Description=Jarvis Smart Mirror Chromium Kiosk
After=graphical-session.target network-online.target jarvis-backend.service
Wants=network-online.target jarvis-backend.service

[Service]
ExecStart=${CHROMIUM} --kiosk --noerrdialogs --disable-infobars --disable-session-crashed-bubble --disable-extensions --disable-background-networking --disable-sync --disable-translate --disable-dev-shm-usage --renderer-process-limit=1 --js-flags=--max-old-space-size=128 --disable-features=Translate,BackForwardCache,MediaRouter,OptimizationHints --disk-cache-size=33554432 --media-cache-size=16777216 --autoplay-policy=no-user-gesture-required ${MIRROR_URL}
Restart=always
RestartSec=5
MemoryHigh=420M

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now jarvis-backend.service jarvis-mirror-kiosk.service

echo ""
echo "Jarvis Pi 5 all-in-one services installed!"
echo "  1. Set GEMINI_API_KEY in ${ROOT}/.env"
echo "  2. Restart backend: systemctl --user restart jarvis-backend"
echo "  3. Recommended on 1 GB Pi 5: enable zram (PERCENT=50, ALGO=zstd in /etc/default/zramswap)"
echo "     and disable SD swap (sudo dphys-swapfile swapoff && sudo systemctl disable dphys-swapfile)"
echo "  4. Phone face URL: http://$(hostname -I | awk '{print $1}'):8000/face"
