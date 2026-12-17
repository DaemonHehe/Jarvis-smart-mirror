"""Remote WebSocket audio bridge for using an Android phone as mic + 3.5mm speaker."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from fastapi import WebSocket

try:
    from gemini_live import GeminiLiveError, INPUT_RATE, OUTPUT_RATE
except ImportError:
    from backend.gemini_live import GeminiLiveError, INPUT_RATE, OUTPUT_RATE

logger = logging.getLogger("JarvisRemoteAudio")

MAX_AUDIO_FRAME_BYTES = 32768
MAX_INPUT_QUEUE_FRAMES = 64
MAX_WAKE_QUEUE_FRAMES = 32
MAX_OUTPUT_QUEUE_FRAMES = 100


class RemoteAudioHub:
    """Tracks a single active remote audio client (e.g. Android Chrome over USB/LAN)."""

    def __init__(self):
        self._ws: WebSocket | None = None
        self._capture_active = False
        self._input_queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=MAX_INPUT_QUEUE_FRAMES)
        self._wake_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=MAX_WAKE_QUEUE_FRAMES)
        self._output_queue: asyncio.Queue[bytes | str] = asyncio.Queue(maxsize=MAX_OUTPUT_QUEUE_FRAMES)
        self._sender_task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()

    @property
    def is_connected(self) -> bool:
        return self._ws is not None

    async def attach(self, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            previous = self._ws
            if previous is not None and previous is not websocket:
                try:
                    await previous.close(code=1001)
                except Exception:
                    pass
            await self._stop_sender_locked()
            self._drain_queue(self._input_queue)
            self._drain_queue(self._wake_queue)
            self._drain_queue(self._output_queue)
            self._ws = websocket
            self._sender_task = asyncio.create_task(self._sender_loop(websocket))

        await websocket.send_text(json.dumps({
            "type": "audio_config",
            "input_rate": INPUT_RATE,
            "output_rate": OUTPUT_RATE,
        }))
        logger.info("Remote audio client attached (16kHz in / 24kHz out).")

    async def detach(self, websocket: WebSocket) -> None:
        async with self._lock:
            if self._ws is not websocket:
                return
            self._ws = None
            await self._stop_sender_locked()
            self._drain_queue(self._output_queue)
            # Wake any blocked Gemini Live reader immediately on disconnect.
            self._enqueue_drop_oldest(self._input_queue, None)
        logger.info("Remote audio client detached.")

    def set_capture_active(self, active: bool) -> None:
        self._capture_active = bool(active)
        if active:
            self._drain_queue(self._input_queue)
            self._drain_queue(self._wake_queue)

    def push_input_pcm(self, chunk: bytes) -> None:
        """Route incoming 16 kHz PCM from the phone to active session or wake-word listener."""
        if not chunk or len(chunk) > MAX_AUDIO_FRAME_BYTES:
            return
        if self._capture_active:
            self._enqueue_drop_oldest(self._input_queue, chunk)
        else:
            self._enqueue_drop_oldest(self._wake_queue, chunk)

    async def read_wake_pcm(self, timeout: float = 0.25) -> bytes | None:
        try:
            return await asyncio.wait_for(self._wake_queue.get(), timeout=timeout)
        except asyncio.TimeoutError:
            return None

    async def read_session_pcm(self) -> bytes:
        chunk = await self._input_queue.get()
        if chunk is None:
            raise ConnectionError("Remote phone audio disconnected")
        return chunk

    async def send_output_pcm(self, chunk: bytes) -> bool:
        if not chunk or self._ws is None:
            return False
        self._enqueue_drop_oldest(self._output_queue, bytes(chunk))
        return True

    async def clear_output(self) -> None:
        self._drain_queue(self._output_queue)
        if self._ws is not None:
            self._enqueue_drop_oldest(self._output_queue, json.dumps({"type": "clear_audio"}))

    async def _sender_loop(self, websocket: WebSocket) -> None:
        try:
            while self._ws is websocket:
                item = await self._output_queue.get()
                try:
                    if isinstance(item, bytes):
                        await websocket.send_bytes(item)
                    else:
                        await websocket.send_text(item)
                finally:
                    self._output_queue.task_done()
        except asyncio.CancelledError:
            return
        except Exception as exc:
            logger.debug("Remote audio sender stopped: %s", exc)

    async def _stop_sender_locked(self) -> None:
        if self._sender_task is not None:
            self._sender_task.cancel()
            await asyncio.gather(self._sender_task, return_exceptions=True)
            self._sender_task = None

    @staticmethod
    def _drain_queue(queue: asyncio.Queue[Any]) -> None:
        while True:
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                break

    @staticmethod
    def _enqueue_drop_oldest(queue: asyncio.Queue[Any], item: Any) -> None:
        try:
            queue.put_nowait(item)
        except asyncio.QueueFull:
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                queue.put_nowait(item)
            except asyncio.QueueFull:
                pass


class RemoteWebSocketAudioDuplex:
    """Adapter exposing RemoteAudioHub through the same async duplex API as PyAudioDuplex."""

    def __init__(self, hub: RemoteAudioHub):
        self._hub = hub
        self._opened = False

    async def open(self) -> None:
        if not self._hub.is_connected:
            raise GeminiLiveError("configuration")
        self._hub.set_capture_active(True)
        self._opened = True

    async def read(self) -> bytes:
        return await self._hub.read_session_pcm()

    async def write(self, chunk: bytes) -> None:
        await self._hub.send_output_pcm(chunk)

    async def clear_output(self) -> None:
        await self._hub.clear_output()

    async def close(self) -> None:
        if self._opened:
            self._hub.set_capture_active(False)
            self._opened = False
