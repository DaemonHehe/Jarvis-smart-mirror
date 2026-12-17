"""Unit tests for the Android remote WebSocket audio bridge and on-demand camera vision tool."""

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "backend"))

from gemini_live import GeminiLiveError, GeminiLiveProvider, GeminiSettings
from jarvis_tools import JarvisToolDispatcher, TimerManager
from remote_audio import RemoteAudioHub, RemoteWebSocketAudioDuplex


class FakeAudioWebSocket:
    def __init__(self):
        self.accepted = False
        self.closed = False
        self.sent_text: list[str] = []
        self.sent_bytes: list[bytes] = []

    async def accept(self):
        self.accepted = True

    async def send_text(self, text: str):
        self.sent_text.append(text)

    async def send_bytes(self, data: bytes):
        self.sent_bytes.append(data)

    async def close(self, code: int = 1000):
        self.closed = True


@pytest.mark.asyncio
async def test_remote_audio_hub_routes_wake_session_output_and_clear():
    hub = RemoteAudioHub()
    ws = FakeAudioWebSocket()

    await hub.attach(ws)
    assert hub.is_connected
    assert ws.accepted
    config = json.loads(ws.sent_text[0])
    assert config == {"type": "audio_config", "input_rate": 16000, "output_rate": 24000}

    # Idle frames route to wake-word queue
    hub.push_input_pcm(b"\x01\x02" * 64)
    assert await hub.read_wake_pcm(timeout=0.1) == b"\x01\x02" * 64

    # Active session routes through duplex adapter
    duplex = RemoteWebSocketAudioDuplex(hub)
    await duplex.open()
    hub.push_input_pcm(b"\x03\x04" * 64)
    assert await duplex.read() == b"\x03\x04" * 64

    await duplex.write(b"\x05\x06" * 32)
    await asyncio.sleep(0.02)
    assert ws.sent_bytes == [b"\x05\x06" * 32]

    await duplex.clear_output()
    await asyncio.sleep(0.02)
    assert any(json.loads(msg).get("type") == "clear_audio" for msg in ws.sent_text)

    # Detach unblocks any pending session read with ConnectionError
    read_task = asyncio.create_task(duplex.read())
    await asyncio.sleep(0.01)
    await hub.detach(ws)
    with pytest.raises(ConnectionError):
        await asyncio.wait_for(read_task, timeout=0.2)

    await duplex.close()
    assert not hub.is_connected


@pytest.mark.asyncio
async def test_remote_duplex_fails_cleanly_when_phone_not_connected():
    duplex = RemoteWebSocketAudioDuplex(RemoteAudioHub())
    with pytest.raises(GeminiLiveError) as exc:
        await duplex.open()
    assert exc.value.reason == "configuration"


@pytest.mark.asyncio
async def test_look_with_camera_sends_jpeg_to_gemini_live_session():
    broadcasts = []
    fake_jpeg = b"\xff\xd8\xff\xe0" + (b"\x00" * 2048)

    async def broadcast(event):
        broadcasts.append(event)

    timers = TimerManager(broadcast=broadcast)
    dispatcher = JarvisToolDispatcher(
        search_memory=lambda _q, _l: asyncio.sleep(0, result=[]),
        save_memory=lambda _t, _c, _tags: asyncio.sleep(0, result=1),
        get_briefing=lambda: asyncio.sleep(0, result={}),
        timer_manager=timers,
        get_system_status=lambda: {},
        broadcast=broadcast,
        capture_camera=lambda: asyncio.sleep(0, result=fake_jpeg),
    )

    class FakeAudio:
        async def open(self):
            return None

        async def read(self):
            await asyncio.sleep(0.002)
            return b"\x00\x00" * 64

        async def write(self, _chunk):
            return None

        async def clear_output(self):
            return None

        async def close(self):
            return None

    tool_call = SimpleNamespace(
        function_calls=[SimpleNamespace(id="cam-1", name="look_with_camera", args={})]
    )
    msg = SimpleNamespace(
        server_content=None,
        tool_call=tool_call,
        session_resumption_update=None,
        go_away=None,
        voice_activity=None,
        voice_activity_detection_signal=None,
    )

    class FakeSession:
        def __init__(self):
            self.tool_responses = []
            self.media_inputs = []

        async def send_realtime_input(self, audio=None, media=None, **_kwargs):
            if media is not None:
                self.media_inputs.append(media)

        async def send_tool_response(self, function_responses):
            self.tool_responses.extend(function_responses)

        async def receive(self):
            yield msg
            await asyncio.sleep(10)

    session = FakeSession()

    class FakeConnect:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *_args):
            return False

    client = SimpleNamespace(aio=SimpleNamespace(live=SimpleNamespace(connect=lambda **_kw: FakeConnect())))
    provider = GeminiLiveProvider(
        GeminiSettings(
            requested=True,
            api_key="test-key",
            model="test-model",
            voice=None,
            idle_seconds=0.04,
            fallback_cooldown_seconds=60,
        ),
        emit=lambda _event: asyncio.sleep(0),
        knowledge_search=lambda _q, _l: asyncio.sleep(0, result=[]),
        tool_executor=dispatcher.execute,
        include_camera_tool=True,
        history=[],
        audio=FakeAudio(),
        client_factory=lambda _key: client,
    )

    await provider.run()

    assert len(session.tool_responses) == 1
    assert session.tool_responses[0].name == "look_with_camera"
    assert "_image_jpeg" not in session.tool_responses[0].response
    assert session.tool_responses[0].response["ok"] is True
    assert len(session.media_inputs) == 1
    assert session.media_inputs[0].mime_type == "image/jpeg"
    assert session.media_inputs[0].data == fake_jpeg
    assert any(e.get("type") == "card" and e.get("kind") == "vision" for e in broadcasts)


def test_phone_audio_bridge_is_opt_in_audio_only():
    bridge_js = (ROOT / "phone-face" / "audio_bridge.js").read_text(encoding="utf-8")
    assert "/ws/audio" in bridge_js
    assert "video: false" in bridge_js
    assert "clear_audio" in bridge_js
    assert "echoCancellation: true" in bridge_js
