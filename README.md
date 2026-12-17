# Jarvis Smart Mirror

Jarvis Smart Mirror is a standalone conversational display system. It is not a MagicMirror fork and has no MagicMirror runtime dependency.

The system supports two deployment modes:

### Mode A — Raspberry Pi 5 (1 GB RAM) All-in-One (Recommended, no laptop required)

- **Raspberry Pi 5 (1 GB):** runs the lean FastAPI backend, local OpenWakeWord (`hey_jarvis_v0.1.onnx`), USB microphone & speaker, SQLite knowledge graph, and Chromium kiosk (`/mirror`) in cloud-only mode (`JARVIS_ENABLE_LOCAL_FALLBACK=0`). **Gemini Live** handles all STT, LLM, and TTS in the cloud—no Whisper or Ollama is loaded on the Pi.
- **Phone (optional):** opens `http://<PI-IP>:8000/face` over your home Wi-Fi for the synchronized robot face.

### Mode B — Host PC / MSI + Thin Raspberry Pi Kiosk

- **Host PC / MSI laptop:** authoritative FastAPI backend, local wake word, microphone and speaker, Gemini Live or Whisper/Ollama/Edge-TTS fallback, knowledge graph, and all HTTP/WebSocket services.
- **Raspberry Pi:** thin Chromium kiosk rendering the standalone `/mirror` web application.
- **Phone:** thin Chromium/Safari client rendering the expressive `/face` robot display.

In both modes, client browsers perform no AI inference and contain no API credentials.

## Features

- Local OpenWakeWord activation with no pre-wake cloud audio.
- Opt-in Gemini Live multilingual voice conversations with automatic local fallback.
- Standalone responsive mirror UI with ambient, conversation, music, and night scenes.
- Temporary result cards, persistent timers, media state, presence profiles, topology faults, and rolling provider latency.
- OLED robot face synchronized to voice amplitude and allowlisted timer/media expressions.
- SQLite knowledge graph and pipeline diagnostics dashboard.
- No frontend build step, Node.js server, MagicMirror module API, or Electron runtime.

## MSI setup

Python 3.11 or 3.12, FFmpeg, Ollama, a microphone, and speakers are recommended.

Windows:

```powershell
.\setup.ps1
notepad .env
.\start_jarvis.ps1
```

Linux:

```bash
chmod +x setup.sh start_jarvis.sh
./setup.sh
${EDITOR:-nano} .env
./start_jarvis.sh
```

Open these routes after startup:

- Mirror: `http://<MSI-IP>:8000/mirror`
- Phone face: `http://<MSI-IP>:8000/face`
- Diagnostics: `http://<MSI-IP>:8000/dashboard`
- Health: `http://<MSI-IP>:8000/health`

The committed [.env.sample](.env.sample) contains no credentials. Keep `.env` private.

## Raspberry Pi 5 (1 GB) All-in-One Setup (No MSI Required)

Install system dependencies (Chromium, PortAudio, and recommended `zram-tools` for 1 GB RAM headroom), then run the all-in-one installer:

```bash
sudo apt update && sudo apt install -y chromium python3-venv portaudio19-dev libasound2-dev zram-tools
chmod +x deploy/pi/install-pi.sh start_jarvis.sh
./deploy/pi/install-pi.sh
nano .env   # set GEMINI_API_KEY=<your-key>
systemctl --user restart jarvis-backend
```

This installs only the lean dependencies in [backend/requirements-pi.txt](backend/requirements-pi.txt) (skipping `faster-whisper` and `ollama`), sets `JARVIS_ENABLE_LOCAL_FALLBACK=0`, caps native thread pools (`OMP_NUM_THREADS=1`, `MALLOC_ARENA_MAX=2`), and enables both `jarvis-backend.service` (`MemoryMax=420M`) and `jarvis-mirror-kiosk.service` with single-renderer/128 MB V8 heap Chromium flags and `?lite=1` enabled by default (set `JARVIS_MIRROR_LITE=0` to keep full glass blur).

For maximum headroom on 1 GB RAM:

- Enable compressed in-RAM `zram` (`PERCENT=50`, `ALGO=zstd` in `/etc/default/zramswap`) and disable disk swap (`sudo dphys-swapfile swapoff && sudo systemctl disable dphys-swapfile`).
- On Raspberry Pi OS Lite (64-bit), you can launch Chromium inside `cage` instead of a full desktop environment to save an additional ~120–160 MB RAM.

Useful commands on the Pi:

```bash
systemctl --user status jarvis-backend jarvis-mirror-kiosk
systemctl --user restart jarvis-backend jarvis-mirror-kiosk
journalctl --user -u jarvis-backend -f
```

## Thin Raspberry Pi kiosk (remote MSI/PC backend)

If you prefer running the backend on a separate PC/MSI, install Chromium and run the kiosk-only installer:

```bash
export JARVIS_MIRROR_URL=http://<HOST-IP>:8000/mirror
chmod +x deploy/pi/install-kiosk.sh
./deploy/pi/install-kiosk.sh
```

The installer creates a user-level `jarvis-mirror-kiosk.service`. The Pi only opens the remote frontend, so UI updates arrive after restarting or refreshing Chromium.

## Using an Old Android Phone as Mic, 3.5mm Speaker & Camera with Pi 5

Because the Raspberry Pi 5 has no built-in 3.5mm audio jack, you can use an old Android phone connected over USB as Jarvis's microphone, 3.5mm speaker output, robot face, and optional camera:

```bash
sudo apt install -y android-tools-adb
chmod +x deploy/pi/connect-android.sh
./deploy/pi/connect-android.sh
```

1. Plug your 3.5mm speaker into the Android phone's headphone jack.
2. Open Chrome on the Android phone and visit `http://localhost:8000/face` (using `adb reverse` gives a secure context so Chrome unlocks the mic without HTTPS certs and keeps the phone charged).
3. Tap **`AUDIO`** at the top-left of the phone face—Jarvis immediately streams the phone mic into local OpenWakeWord + Gemini Live and plays voice + chimes out of the phone's 3.5mm jack.
4. *(Optional Camera)* Install **IP Webcam** on Android, start its server on port `8080`, and set `JARVIS_CAMERA_SNAPSHOT_URL=http://127.0.0.1:8080/shot.jpg` in `.env` to enable the `look_with_camera` Gemini Live tool.

## Phone face

Open `http://<MSI-IP>:8000/face`, enter fullscreen, and optionally add it to the home screen. The current client does not request camera permission. Camera recognition and video streaming remain a future explicit opt-in capability.

Wake Lock, installable fullscreen behavior, and future camera access generally require HTTPS. Trusted-LAN HTTP remains sufficient for basic display operation.

## Configuration

Mirror content is configured on the MSI through environment variables:

| Variable | Purpose |
| --- | --- |
| `JARVIS_WEATHER_LATITUDE`, `JARVIS_WEATHER_LONGITUDE` | Open-Meteo weather location. |
| `JARVIS_LOCATION_NAME` | Mirror location label. |
| `JARVIS_NEWS_FEED_URL` | RSS feed fetched by the backend with size/time limits. |
| `JARVIS_CALENDAR_URL` | ICS calendar fetched by the backend with size/time limits. |
| `JARVIS_NIGHT_START_HOUR`, `JARVIS_NIGHT_END_HOUR` | Minimal night-scene schedule. |
| `JARVIS_MIRROR_LOCALE` | Clock and date locale. |

Gemini Live is explicitly enabled with:

```text
JARVIS_CONVERSATION_PROVIDER=gemini-live
GEMINI_API_KEY=<server-side-key>
```

Gemini receives audio only after local wake detection. Raw session audio is not stored. Removing the key or selecting `local` keeps the entire conversation pipeline local.

## Development and testing

Install development dependencies separately:

```bash
python -m pip install -r backend/requirements-dev.txt
python -m pytest
```

Tests cover backend APIs, pipeline transitions, provider fallback, phone/mirror source contracts, and voice scenarios. Physical microphone, speaker, GPU, mirror, phone, and Gemini billing acceptance remain manual hardware checks.

See [PROJECT.md](PROJECT.md) for event contracts and architecture details.
