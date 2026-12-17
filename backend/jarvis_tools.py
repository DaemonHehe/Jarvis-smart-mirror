"""Jarvis capabilities: Gemini Live tool dispatch, backend timers, diagnostics, and earcons."""

from __future__ import annotations

import asyncio
from datetime import datetime
import logging
import math
import os
from pathlib import Path
import time
import uuid
from typing import Any, Awaitable, Callable, Iterable

try:
    import numpy as np
except ImportError:
    np = None

logger = logging.getLogger("JarvisTools")

EARCON_RATE = 16000
MAX_TIMER_SECONDS = 86400
MAX_ACTIVE_TIMERS = 12


def _weather_description(code: int | None) -> str:
    if code is None:
        return "unknown"
    if code == 0:
        return "clear"
    if code < 4:
        return "partly cloudy"
    if code < 50:
        return "foggy or low visibility"
    if code < 70:
        return "rain"
    if code < 80:
        return "snow"
    if code < 96:
        return "showers"
    return "thunderstorm"


def generate_earcon_pcm(kind: str, *, rate: int = EARCON_RATE) -> bytes:
    """Synthesize lightweight sci-fi harmonic chimes (16-bit mono PCM) with zero asset files."""
    specs: dict[str, list[tuple[float, float, float, float]]] = {
        # (start_s, duration_s, freq_hz, gain)
        "wake": [
            (0.00, 0.09, 587.33, 0.16),
            (0.06, 0.14, 880.00, 0.18),
            (0.06, 0.14, 1318.51, 0.06),
        ],
        "confirm": [
            (0.00, 0.10, 739.99, 0.14),
            (0.04, 0.10, 1108.73, 0.08),
        ],
        "timer": [
            (0.00, 0.12, 659.25, 0.18),
            (0.14, 0.12, 880.00, 0.20),
            (0.28, 0.20, 1174.66, 0.22),
        ],
        "error": [
            (0.00, 0.10, 329.63, 0.15),
            (0.10, 0.14, 246.94, 0.15),
        ],
    }
    notes = specs.get(kind)
    if not notes:
        return b""

    total_seconds = max(start + dur for start, dur, _, _ in notes)
    total_samples = max(1, int(total_seconds * rate))

    if np is not None:
        buf = np.zeros(total_samples, dtype=np.float32)
        for start_s, dur_s, freq, gain in notes:
            start_idx = int(start_s * rate)
            count = min(int(dur_s * rate), total_samples - start_idx)
            if count <= 0:
                continue
            t = np.arange(count, dtype=np.float32) / float(rate)
            env = np.hanning(count).astype(np.float32)
            buf[start_idx : start_idx + count] += gain * env * np.sin(2.0 * np.pi * freq * t)
        clipped = np.clip(buf, -0.95, 0.95)
        return (clipped * 32767.0).astype("<i2").tobytes()

    # Dependency-free fallback
    samples = [0.0] * total_samples
    for start_s, dur_s, freq, gain in notes:
        start_idx = int(start_s * rate)
        count = min(int(dur_s * rate), total_samples - start_idx)
        if count <= 1:
            continue
        for i in range(count):
            env = 0.5 * (1.0 - math.cos(2.0 * math.pi * i / (count - 1)))
            samples[start_idx + i] += gain * env * math.sin(2.0 * math.pi * freq * (i / rate))
    out = bytearray(total_samples * 2)
    for i, val in enumerate(samples):
        clamped = max(-0.95, min(0.95, val))
        int_val = int(clamped * 32767.0)
        out[2 * i : 2 * i + 2] = int_val.to_bytes(2, "little", signed=True)
    return bytes(out)


def collect_system_status(
    *,
    started_at: float,
    active_connections: int,
    mirror_connected: bool,
    phone_connected: bool,
    provider: str,
    mic_muted: bool,
    active_timers: int,
) -> dict[str, Any]:
    """Read Pi 5 / Linux thermal and memory telemetry with zero external dependencies."""
    cpu_temp_c: float | None = None
    thermal_path = Path("/sys/class/thermal/thermal_zone0/temp")
    if thermal_path.exists():
        try:
            cpu_temp_c = round(int(thermal_path.read_text(encoding="utf-8").strip()) / 1000.0, 1)
        except (OSError, ValueError):
            cpu_temp_c = None

    memory_used_mb: int | None = None
    memory_total_mb: int | None = None
    memory_percent: float | None = None
    meminfo_path = Path("/proc/meminfo")
    if meminfo_path.exists():
        try:
            values: dict[str, int] = {}
            for line in meminfo_path.read_text(encoding="utf-8").splitlines():
                if ":" not in line:
                    continue
                key, rest = line.split(":", 1)
                parts = rest.strip().split()
                if parts and parts[0].isdigit():
                    values[key] = int(parts[0])
            total_kb = values.get("MemTotal", 0)
            avail_kb = values.get("MemAvailable", values.get("MemFree", 0))
            if total_kb > 0:
                used_kb = max(0, total_kb - avail_kb)
                memory_total_mb = round(total_kb / 1024)
                memory_used_mb = round(used_kb / 1024)
                memory_percent = round((used_kb / total_kb) * 100.0, 1)
        except OSError:
            pass

    return {
        "uptime_seconds": max(0, int(time.monotonic() - started_at)),
        "cpu_temp_c": cpu_temp_c,
        "memory_used_mb": memory_used_mb,
        "memory_total_mb": memory_total_mb,
        "memory_percent": memory_percent,
        "provider": provider,
        "mic_muted": mic_muted,
        "active_connections": active_connections,
        "mirror_connected": mirror_connected,
        "phone_connected": phone_connected,
        "active_timers": active_timers,
    }


class TimerManager:
    """Backend countdown timers synchronized to mirror HUD and speaker chimes."""

    def __init__(
        self,
        *,
        broadcast: Callable[[dict[str, Any]], Awaitable[None]],
        play_earcon: Callable[[str], Awaitable[None]] | None = None,
    ):
        self._broadcast = broadcast
        self._play_earcon = play_earcon
        self._timers: dict[str, dict[str, Any]] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}

    def list_timers(self) -> list[dict[str, Any]]:
        now_ms = int(time.time() * 1000)
        return [
            {
                "id": t["id"],
                "label": t["label"],
                "remaining_seconds": max(0, int((t["endsAt"] - now_ms) / 1000)),
                "endsAt": t["endsAt"],
            }
            for t in self._timers.values()
        ]

    @property
    def active_count(self) -> int:
        return len(self._timers)

    async def set_timer(self, seconds: float, label: str = "Timer") -> dict[str, Any]:
        bounded_seconds = max(1.0, min(float(MAX_TIMER_SECONDS), float(seconds)))
        clean_label = (str(label or "Timer").strip() or "Timer")[:60]
        if len(self._timers) >= MAX_ACTIVE_TIMERS:
            return {"ok": False, "error": "maximum_active_timers_reached"}

        timer_id = f"tmr-{uuid.uuid4().hex[:8]}"
        duration_ms = int(bounded_seconds * 1000)
        ends_at_ms = int(time.time() * 1000) + duration_ms
        record = {
            "id": timer_id,
            "label": clean_label,
            "durationMs": duration_ms,
            "endsAt": ends_at_ms,
        }
        self._timers[timer_id] = record
        self._tasks[timer_id] = asyncio.create_task(self._wait_and_fire(timer_id, bounded_seconds, clean_label))

        await self._broadcast({
            "type": "timer",
            "action": "start",
            "id": timer_id,
            "label": clean_label,
            "durationMs": duration_ms,
            "endsAt": ends_at_ms,
        })
        return {"ok": True, "id": timer_id, "label": clean_label, "seconds": round(bounded_seconds, 1)}

    async def cancel_timer(self, query: str = "") -> dict[str, Any]:
        needle = str(query or "").strip().lower()
        targets: list[str] = []
        if not needle or needle == "all":
            targets = list(self._timers.keys())
        else:
            for timer_id, record in self._timers.items():
                if timer_id.lower() == needle or needle in record["label"].lower():
                    targets.append(timer_id)

        if not targets:
            return {"ok": False, "cancelled": 0, "message": "no matching timer found"}

        for timer_id in targets:
            self._timers.pop(timer_id, None)
            task = self._tasks.pop(timer_id, None)
            if task is not None and not task.done():
                task.cancel()
            await self._broadcast({"type": "timer", "action": "cancel", "id": timer_id})

        return {"ok": True, "cancelled": len(targets)}

    async def cancel_all(self) -> None:
        for task in list(self._tasks.values()):
            if not task.done():
                task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)
        self._tasks.clear()
        self._timers.clear()

    async def _wait_and_fire(self, timer_id: str, seconds: float, label: str) -> None:
        try:
            await asyncio.sleep(seconds)
            if timer_id not in self._timers:
                return
            self._timers.pop(timer_id, None)
            self._tasks.pop(timer_id, None)
            await self._broadcast({"type": "timer", "action": "complete", "id": timer_id, "label": label})
            await self._broadcast({
                "type": "card",
                "id": f"done-{timer_id}",
                "kind": "timer",
                "title": label,
                "subtitle": "Timer complete",
                "lifetime": 30000,
            })
            await self._broadcast({
                "type": "face_cue",
                "expression": "excited",
                "source": "timer",
                "timestamp": time.time(),
            })
            if self._play_earcon is not None:
                await self._play_earcon("timer")
        except asyncio.CancelledError:
            return
        except Exception:
            logger.exception("Timer completion handler failed for %s", timer_id)


def get_gemini_tool_declarations(*, include_camera: bool = False) -> list[dict[str, Any]]:
    """Return provider-neutral JSON schema tool declarations for Gemini Live."""
    declarations = [
        {
            "name": "search_memory",
            "description": "Search the user's private Jarvis knowledge graph for saved facts or prior conversations.",
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "maxLength": 500},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 5},
                },
                "required": ["query"],
            },
        },
        {
            "name": "save_memory",
            "description": "Save a new personal preference, reminder, or fact into the user's Jarvis knowledge graph.",
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "maxLength": 120},
                    "content": {"type": "string", "maxLength": 2000},
                    "tags": {
                        "type": "array",
                        "items": {"type": "string", "maxLength": 40},
                        "maxItems": 10,
                    },
                },
                "required": ["title", "content"],
            },
        },
        {
            "name": "get_briefing_context",
            "description": (
                "Fetch the current local time, weather, upcoming calendar events, top news headlines, "
                "and active timers displayed on the smart mirror."
            ),
            "parameters_json_schema": {
                "type": "object",
                "properties": {},
            },
        },
        {
            "name": "set_timer",
            "description": "Start a countdown timer displayed on the smart mirror HUD with a chime when finished.",
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "seconds": {"type": "number", "minimum": 1, "maximum": MAX_TIMER_SECONDS},
                    "label": {"type": "string", "maxLength": 60},
                },
                "required": ["seconds"],
            },
        },
        {
            "name": "cancel_timer",
            "description": "Cancel an active countdown timer by label/id, or 'all' to clear every timer.",
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "maxLength": 60},
                },
            },
        },
        {
            "name": "show_card",
            "description": "Pin a concise temporary HUD card onto the smart mirror display (e.g. calculation, checklist, weather, reminder).",
            "parameters_json_schema": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "maxLength": 80},
                    "subtitle": {"type": "string", "maxLength": 160},
                    "kind": {"type": "string", "maxLength": 24},
                    "lifetime_seconds": {"type": "integer", "minimum": 3, "maximum": 60},
                },
                "required": ["title"],
            },
        },
        {
            "name": "get_system_status",
            "description": "Run Jarvis diagnostics: Raspberry Pi CPU temperature, RAM usage, uptime, active timers, and connected displays.",
            "parameters_json_schema": {
                "type": "object",
                "properties": {},
            },
        },
    ]
    if include_camera:
        declarations.append({
            "name": "look_with_camera",
            "description": "Capture a single fresh photo from the companion Android camera so you can see what the user is showing or asking about.",
            "parameters_json_schema": {
                "type": "object",
                "properties": {},
            },
        })
    return declarations


class JarvisToolDispatcher:
    """Executes validated Gemini Live tool calls against backend services."""

    def __init__(
        self,
        *,
        search_memory: Callable[[str, int], Awaitable[list[dict[str, Any]]]],
        save_memory: Callable[[str, str, list[str]], Awaitable[int]],
        get_briefing: Callable[[], Awaitable[dict[str, Any]]],
        timer_manager: TimerManager,
        get_system_status: Callable[[], dict[str, Any]],
        broadcast: Callable[[dict[str, Any]], Awaitable[None]],
        play_earcon: Callable[[str], Awaitable[None]] | None = None,
        capture_camera: Callable[[], Awaitable[bytes | None]] | None = None,
    ):
        self._search_memory = search_memory
        self._save_memory = save_memory
        self._get_briefing = get_briefing
        self._timers = timer_manager
        self._get_system_status = get_system_status
        self._broadcast = broadcast
        self._play_earcon = play_earcon
        self._capture_camera = capture_camera

    async def execute(self, name: str, args: dict[str, Any] | None) -> dict[str, Any]:
        payload = args if isinstance(args, dict) else {}

        if name == "search_memory":
            query = str(payload.get("query", ""))[:500]
            try:
                limit = max(1, min(5, int(payload.get("limit", 3))))
            except (TypeError, ValueError):
                limit = 3
            results = await self._search_memory(query, limit)
            return {"ok": True, "results": results[:limit]}

        if name == "save_memory":
            title = str(payload.get("title", "")).strip()[:120]
            content = str(payload.get("content", "")).strip()[:2000]
            if not title or not content:
                return {"ok": False, "error": "title_and_content_required"}
            raw_tags = payload.get("tags") or []
            tags = [str(t).strip()[:40] for t in raw_tags if str(t).strip()][:10] if isinstance(raw_tags, list) else []
            node_id = await self._save_memory(title, content, tags)
            await self._broadcast({"type": "knowledge_update", "node_id": node_id})
            await self._broadcast({
                "type": "card",
                "kind": "memory",
                "title": f"Saved: {title[:40]}",
                "subtitle": content[:80],
                "lifetime": 10000,
            })
            if self._play_earcon is not None:
                await self._play_earcon("confirm")
            return {"ok": True, "node_id": node_id, "title": title}

        if name == "get_briefing_context":
            data = await self._get_briefing()
            now_local = datetime.now()
            weather = data.get("weather") or {}
            weather_summary = None
            if weather and weather.get("temperature") is not None:
                weather_summary = {
                    "temperature_c": weather["temperature"],
                    "condition": _weather_description(weather.get("weatherCode")),
                    "location": (data.get("config") or {}).get("location", ""),
                }
            return {
                "ok": True,
                "local_time": now_local.strftime("%H:%M"),
                "local_date": now_local.strftime("%A, %d %B %Y"),
                "weather": weather_summary,
                "calendar": (data.get("calendar") or [])[:5],
                "news": (data.get("news") or [])[:5],
                "active_timers": self._timers.list_timers(),
            }

        if name == "set_timer":
            try:
                seconds = float(payload.get("seconds", 0))
            except (TypeError, ValueError):
                return {"ok": False, "error": "invalid_seconds"}
            if seconds < 1:
                return {"ok": False, "error": "seconds_must_be_positive"}
            label = str(payload.get("label") or "Timer")[:60]
            result = await self._timers.set_timer(seconds, label=label)
            if result.get("ok") and self._play_earcon is not None:
                await self._play_earcon("confirm")
            return result

        if name == "cancel_timer":
            query = str(payload.get("query", ""))[:60]
            result = await self._timers.cancel_timer(query)
            if result.get("ok") and self._play_earcon is not None:
                await self._play_earcon("confirm")
            return result

        if name == "show_card":
            title = str(payload.get("title", "")).strip()[:80]
            if not title:
                return {"ok": False, "error": "title_required"}
            subtitle = str(payload.get("subtitle", "")).strip()[:160]
            kind = str(payload.get("kind", "info")).strip()[:24] or "info"
            try:
                lifetime_s = max(3, min(60, int(payload.get("lifetime_seconds", 20))))
            except (TypeError, ValueError):
                lifetime_s = 20
            await self._broadcast({
                "type": "card",
                "kind": kind,
                "title": title,
                "subtitle": subtitle,
                "lifetime": lifetime_s * 1000,
            })
            return {"ok": True, "title": title, "lifetime_seconds": lifetime_s}

        if name == "get_system_status":
            status = self._get_system_status()
            parts: list[str] = []
            if status.get("cpu_temp_c") is not None:
                parts.append(f"CPU {status['cpu_temp_c']}°C")
            if status.get("memory_used_mb") is not None and status.get("memory_total_mb"):
                parts.append(f"RAM {status['memory_used_mb']}/{status['memory_total_mb']}MB")
            parts.append(f"{status.get('active_connections', 0)} displays")
            await self._broadcast({
                "type": "card",
                "kind": "diagnostics",
                "title": "SYSTEM NOMINAL" if not status.get("mic_muted") else "MIC MUTED",
                "subtitle": " · ".join(parts),
                "lifetime": 15000,
            })
            return {"ok": True, **status}

        if name == "look_with_camera":
            if self._capture_camera is None:
                return {"ok": False, "error": "camera_not_configured"}
            jpeg_bytes = await self._capture_camera()
            if not jpeg_bytes:
                return {"ok": False, "error": "camera_unreachable"}
            await self._broadcast({
                "type": "card",
                "kind": "vision",
                "title": "CAMERA SNAPSHOT",
                "subtitle": f"Captured ({len(jpeg_bytes) // 1024} KB)",
                "lifetime": 8000,
            })
            if self._play_earcon is not None:
                await self._play_earcon("confirm")
            return {"ok": True, "_image_jpeg": jpeg_bytes, "bytes": len(jpeg_bytes)}

        return {"ok": False, "error": "unsupported_tool"}


def build_jarvis_persona_instruction(
    history: Iterable[dict[str, str]],
    *,
    user_name: str | None = None,
    persona_override: str | None = None,
) -> str:
    """Build concise Jarvis butler persona, multilingual rules, and tool guidance."""
    recent = list(history)[-10:]
    history_text = "\n".join(
        f"{item.get('role', 'user')}: {str(item.get('content', ''))[:500]}"
        for item in recent
    )
    resolved_user = (user_name if user_name is not None else os.environ.get("JARVIS_USER_NAME", "")).strip()
    custom_persona = (
        persona_override if persona_override is not None else os.environ.get("JARVIS_PERSONA", "")
    ).strip()

    if custom_persona:
        identity = custom_persona
    else:
        address = f" Address the user as {resolved_user} when natural." if resolved_user else ""
        identity = (
            "You are J.A.R.V.I.S., a calm, composed, subtly witty smart-mirror AI butler."
            f"{address} Keep spoken replies crisp, practical, and natural for voice (usually 1-3 sentences)."
        )

    instruction = (
        f"{identity} Detect the user's spoken language and answer naturally in the same language, "
        "including code-switching. Never claim a tool succeeded unless its response confirms success. "
        "Use search_memory for prior personal context, save_memory when asked to remember something, "
        "get_briefing_context for weather/agenda/news/morning briefings, set_timer or cancel_timer for "
        "timers, show_card to display concise facts on the mirror glass, and get_system_status for diagnostics."
    )
    if history_text:
        instruction += f"\n\nRecent conversation context:\n{history_text}"
    return instruction
