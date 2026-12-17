"""Unit tests for Jarvis tools, backend timers, diagnostics, earcons, persona, and mute."""

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "backend"))

import bridge_api
from gemini_live import GeminiLiveProvider, GeminiSettings
from jarvis_tools import (
    JarvisToolDispatcher,
    TimerManager,
    build_jarvis_persona_instruction,
    collect_system_status,
    generate_earcon_pcm,
    get_gemini_tool_declarations,
)


def test_earcon_pcm_synthesizes_valid_16bit_audio():
    for kind in ("wake", "confirm", "timer", "error"):
        pcm = generate_earcon_pcm(kind)
        assert len(pcm) > 1000
        assert len(pcm) % 2 == 0
    assert generate_earcon_pcm("nonexistent") == b""


def test_jarvis_persona_respects_user_name_and_custom_override():
    prompt = build_jarvis_persona_instruction([], user_name="Tony")
    assert "J.A.R.V.I.S." in prompt
    assert "Tony" in prompt
    assert "get_briefing_context" in prompt
    assert "set_timer" in prompt

    custom = build_jarvis_persona_instruction([], persona_override="You are FRIDAY.")
    assert custom.startswith("You are FRIDAY.")


@pytest.mark.asyncio
async def test_timer_manager_starts_fires_and_cancels():
    events = []
    earcons = []

    async def broadcast(event):
        events.append(event)

    async def play(kind):
        earcons.append(kind)

    manager = TimerManager(broadcast=broadcast, play_earcon=play)
    started = await manager.set_timer(1.0, label="Tea")
    assert started["ok"] is True
    assert manager.active_count == 1
    assert any(e.get("type") == "timer" and e.get("action") == "start" for e in events)

    cancelled = await manager.cancel_timer("tea")
    assert cancelled == {"ok": True, "cancelled": 1}
    assert manager.active_count == 0
    assert any(e.get("type") == "timer" and e.get("action") == "cancel" for e in events)

    # Verify completion flow directly
    await manager._wait_and_fire("tmr-test", 0.01, "Espresso")
    # Re-test with an active registered timer entry
    manager._timers["tmr-live"] = {"id": "tmr-live", "label": "Espresso", "endsAt": 0}
    await manager._wait_and_fire("tmr-live", 0.01, "Espresso")
    assert any(e.get("type") == "card" and e.get("title") == "Espresso" for e in events)
    assert any(e.get("type") == "face_cue" and e.get("expression") == "excited" for e in events)
    assert earcons == ["timer"]


@pytest.mark.asyncio
async def test_jarvis_tool_dispatcher_executes_all_tools():
    broadcasts = []
    saved = []
    earcons = []

    async def broadcast(event):
        broadcasts.append(event)

    async def play(kind):
        earcons.append(kind)

    async def search(query, limit):
        return [{"id": 1, "title": f"Match {query}"}]

    async def save(title, content, tags):
        saved.append((title, content, tags))
        return 42

    async def briefing():
        return {
            "config": {"location": "Bangkok"},
            "weather": {"temperature": 31, "weatherCode": 0},
            "calendar": [{"title": "Standup", "when": "09:30", "location": "Lab"}],
            "news": [{"title": "Pi 5 Launch", "source": "Tech"}],
        }

    timers = TimerManager(broadcast=broadcast, play_earcon=play)
    dispatcher = JarvisToolDispatcher(
        search_memory=search,
        save_memory=save,
        get_briefing=briefing,
        timer_manager=timers,
        get_system_status=lambda: collect_system_status(
            started_at=0.0,
            active_connections=2,
            mirror_connected=True,
            phone_connected=True,
            provider="gemini-live",
            mic_muted=False,
            active_timers=timers.active_count,
        ),
        broadcast=broadcast,
        play_earcon=play,
    )

    try:
        res_search = await dispatcher.execute("search_memory", {"query": "coffee", "limit": 2})
        assert res_search["ok"] is True and res_search["results"][0]["title"] == "Match coffee"

        res_save = await dispatcher.execute(
            "save_memory",
            {"title": "Coffee", "content": "Black espresso", "tags": ["pref"]},
        )
        assert res_save["ok"] is True and res_save["node_id"] == 42
        assert saved == [("Coffee", "Black espresso", ["pref"])]

        res_brief = await dispatcher.execute("get_briefing_context", {})
        assert res_brief["ok"] is True
        assert res_brief["weather"]["temperature_c"] == 31
        assert res_brief["weather"]["condition"] == "clear"
        assert res_brief["calendar"][0]["title"] == "Standup"

        res_timer = await dispatcher.execute("set_timer", {"seconds": 60, "label": "Pasta"})
        assert res_timer["ok"] is True
        assert timers.active_count == 1

        res_card = await dispatcher.execute(
            "show_card",
            {"title": "USD/THB", "subtitle": "34.50", "kind": "finance", "lifetime_seconds": 15},
        )
        assert res_card["ok"] is True
        assert any(e.get("type") == "card" and e.get("title") == "USD/THB" for e in broadcasts)

        res_status = await dispatcher.execute("get_system_status", {})
        assert res_status["ok"] is True
        assert res_status["active_connections"] == 2
        assert any(e.get("type") == "card" and e.get("kind") == "diagnostics" for e in broadcasts)

        res_cancel = await dispatcher.execute("cancel_timer", {"query": "Pasta"})
        assert res_cancel == {"ok": True, "cancelled": 1}

        res_bad = await dispatcher.execute("unknown_tool", {})
        assert res_bad == {"ok": False, "error": "unsupported_tool"}
        assert "confirm" in earcons
    finally:
        await timers.cancel_all()


@pytest.mark.asyncio
async def test_gemini_live_provider_registers_and_dispatches_full_jarvis_toolset():
    called = []

    async def tool_executor(name, args):
        called.append((name, args))
        return {"ok": True, "handled": name}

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
        function_calls=[
            SimpleNamespace(id="c1", name="show_card", args={"title": "Hello", "subtitle": "HUD"})
        ]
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

        async def send_realtime_input(self, **_kwargs):
            return None

        async def send_tool_response(self, function_responses):
            self.tool_responses.extend(function_responses)

        async def receive(self):
            yield msg
            await asyncio.sleep(10)

    session = FakeSession()
    captured_configs = []

    class FakeConnect:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *_args):
            return False

    def connect(**kwargs):
        captured_configs.append(kwargs["config"])
        return FakeConnect()

    client = SimpleNamespace(aio=SimpleNamespace(live=SimpleNamespace(connect=connect)))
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
        tool_executor=tool_executor,
        history=[],
        audio=FakeAudio(),
        client_factory=lambda _key: client,
    )

    await provider.run()

    declared_names = [fn.name for fn in captured_configs[0].tools[0].function_declarations]
    assert set(declared_names) == {d["name"] for d in get_gemini_tool_declarations()}
    assert called == [("show_card", {"title": "Hello", "subtitle": "HUD"})]
    assert session.tool_responses[0].response == {"ok": True, "handled": "show_card"}


@pytest.mark.asyncio
async def test_privacy_mute_controls_mic_free_event(monkeypatch):
    broadcasts = []

    async def broadcast(event):
        broadcasts.append(event)

    monkeypatch.setattr(bridge_api.manager, "broadcast", broadcast)
    bridge_api.mic_free_event.set()

    try:
        assert await bridge_api.set_mic_muted(True) is True
        assert not bridge_api.mic_free_event.is_set()
        assert broadcasts[-1]["type"] == "privacy" and broadcasts[-1]["muted"] is True

        assert await bridge_api.set_mic_muted(False) is False
        assert bridge_api.mic_free_event.is_set()
        assert broadcasts[-1]["type"] == "privacy" and broadcasts[-1]["muted"] is False
    finally:
        bridge_api.mic_muted = False
        bridge_api.mic_free_event.set()
