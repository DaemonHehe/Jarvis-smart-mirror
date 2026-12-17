(() => {
  "use strict";

  const audioButton = document.getElementById("audioBridgeButton");
  if (!audioButton) return;

  const TARGET_INPUT_RATE = 16000;
  const CHUNK_SAMPLES = 640; // 40 ms @ 16 kHz

  let enabled = false;
  let audioWs = null;
  let reconnectTimer = null;
  let pingTimer = null;
  let audioCtx = null;
  let micStream = null;
  let micSource = null;
  let micProcessor = null;
  let silentGain = null;
  let outputRate = 24000;
  let nextPlayTime = 0;
  let pendingPcm = [];
  const activeSources = new Set();

  function audioWebsocketUrl () {
    const configured = new URLSearchParams(window.location.search).get("ws");
    if (configured && /^wss?:\/\//i.test(configured)) {
      const url = new URL(configured);
      url.pathname = "/ws/audio";
      url.search = "";
      return url.toString();
    }
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    return `${protocol}//${window.location.host}/ws/audio`;
  }

  function setButtonState (label, active, error = false) {
    audioButton.textContent = label;
    audioButton.classList.toggle("is-active", active);
    audioButton.classList.toggle("is-error", error);
  }

  function downsampleToInt16 (float32, inRate, outRate) {
    if (inRate === outRate) {
      const out = new Int16Array(float32.length);
      for (let i = 0; i < float32.length; i += 1) {
        const s = Math.max(-1, Math.min(1, float32[i]));
        out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
      }
      return out;
    }
    const ratio = inRate / outRate;
    const outLength = Math.floor(float32.length / ratio);
    const out = new Int16Array(outLength);
    for (let i = 0; i < outLength; i += 1) {
      const pos = i * ratio;
      const idx = Math.floor(pos);
      const frac = pos - idx;
      const a = float32[idx] || 0;
      const b = float32[Math.min(idx + 1, float32.length - 1)] || a;
      const sample = Math.max(-1, Math.min(1, a + (b - a) * frac));
      out[i] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
    }
    return out;
  }

  function flushInputChunks (samples) {
    for (let i = 0; i < samples.length; i += 1) pendingPcm.push(samples[i]);
    while (pendingPcm.length >= CHUNK_SAMPLES) {
      const chunk = new Int16Array(pendingPcm.splice(0, CHUNK_SAMPLES));
      if (audioWs && audioWs.readyState === WebSocket.OPEN) {
        audioWs.send(chunk.buffer);
      }
    }
  }

  function clearPlayback () {
    for (const node of activeSources) {
      try {
        node.stop();
      } catch {
        // Ignore already-stopped nodes.
      }
    }
    activeSources.clear();
    nextPlayTime = 0;
  }

  function playOutputPcm (arrayBuffer) {
    if (!audioCtx || !arrayBuffer || arrayBuffer.byteLength < 2) return;
    if (audioCtx.state === "suspended") audioCtx.resume().catch(() => {});

    const view = new DataView(arrayBuffer);
    const sampleCount = Math.floor(arrayBuffer.byteLength / 2);
    const floatSamples = new Float32Array(sampleCount);
    for (let i = 0; i < sampleCount; i += 1) {
      floatSamples[i] = view.getInt16(i * 2, true) / 32768;
    }

    const buffer = audioCtx.createBuffer(1, sampleCount, outputRate);
    buffer.copyToChannel(floatSamples, 0);

    const source = audioCtx.createBufferSource();
    source.buffer = buffer;
    source.connect(audioCtx.destination);

    const now = audioCtx.currentTime;
    if (nextPlayTime < now + 0.015) nextPlayTime = now + 0.025;
    source.start(nextPlayTime);
    nextPlayTime += buffer.duration;

    activeSources.add(source);
    source.onended = () => activeSources.delete(source);
  }

  function connectAudioSocket () {
    if (!enabled) return;
    if (audioWs && (audioWs.readyState === WebSocket.OPEN || audioWs.readyState === WebSocket.CONNECTING)) return;

    try {
      audioWs = new WebSocket(audioWebsocketUrl());
      audioWs.binaryType = "arraybuffer";
    } catch {
      scheduleReconnect();
      return;
    }

    audioWs.addEventListener("open", () => {
      setButtonState("AUDIO ON", true, false);
      if (pingTimer) window.clearInterval(pingTimer);
      pingTimer = window.setInterval(() => {
        if (audioWs?.readyState === WebSocket.OPEN) {
          audioWs.send(JSON.stringify({ action: "ping" }));
        }
      }, 20000);
    });

    audioWs.addEventListener("message", (event) => {
      if (event.data instanceof ArrayBuffer) {
        playOutputPcm(event.data);
        return;
      }
      if (typeof event.data === "string") {
        try {
          const msg = JSON.parse(event.data);
          if (msg.type === "audio_config" && Number.isFinite(Number(msg.output_rate))) {
            outputRate = Number(msg.output_rate);
          } else if (msg.type === "clear_audio") {
            clearPlayback();
          }
        } catch {
          // Ignore malformed text frames.
        }
      }
    });

    audioWs.addEventListener("close", () => {
      if (pingTimer) window.clearInterval(pingTimer);
      pingTimer = null;
      audioWs = null;
      if (enabled) {
        setButtonState("AUDIO...", false, false);
        scheduleReconnect();
      }
    });

    audioWs.addEventListener("error", () => audioWs?.close());
  }

  function scheduleReconnect () {
    if (!enabled || reconnectTimer) return;
    reconnectTimer = window.setTimeout(() => {
      reconnectTimer = null;
      connectAudioSocket();
    }, 2000);
  }

  async function startAudioBridge () {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      setButtonState("USE USB/HTTPS", false, true);
      audioButton.title = "Open via USB adb reverse (http://localhost:8000/face) or HTTPS to enable microphone";
      return;
    }

    try {
      const AudioContextCtor = window.AudioContext || window.webkitAudioContext;
      audioCtx = new AudioContextCtor();
      await audioCtx.resume();

      micStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true
        },
        video: false
      });

      micSource = audioCtx.createMediaStreamSource(micStream);
      micProcessor = audioCtx.createScriptProcessor(2048, 1, 1);
      silentGain = audioCtx.createGain();
      silentGain.gain.value = 0;

      micProcessor.onaudioprocess = (event) => {
        if (!enabled || !audioWs || audioWs.readyState !== WebSocket.OPEN) return;
        const input = event.inputBuffer.getChannelData(0);
        const pcm16 = downsampleToInt16(input, audioCtx.sampleRate, TARGET_INPUT_RATE);
        flushInputChunks(pcm16);
      };

      micSource.connect(micProcessor);
      micProcessor.connect(silentGain);
      silentGain.connect(audioCtx.destination);

      enabled = true;
      setButtonState("AUDIO...", false, false);
      connectAudioSocket();
    } catch {
      stopAudioBridge();
      setButtonState("MIC DENIED", false, true);
    }
  }

  function stopAudioBridge () {
    enabled = false;
    if (reconnectTimer) window.clearTimeout(reconnectTimer);
    reconnectTimer = null;
    if (pingTimer) window.clearInterval(pingTimer);
    pingTimer = null;
    pendingPcm = [];
    clearPlayback();

    if (audioWs) {
      audioWs.close(1000, "audio disabled");
      audioWs = null;
    }
    if (micProcessor) {
      micProcessor.disconnect();
      micProcessor.onaudioprocess = null;
      micProcessor = null;
    }
    if (micSource) {
      micSource.disconnect();
      micSource = null;
    }
    if (silentGain) {
      silentGain.disconnect();
      silentGain = null;
    }
    if (micStream) {
      micStream.getTracks().forEach((track) => track.stop());
      micStream = null;
    }
    if (audioCtx) {
      audioCtx.close().catch(() => {});
      audioCtx = null;
    }
    setButtonState("AUDIO", false, false);
  }

  audioButton.addEventListener("click", () => {
    if (enabled) stopAudioBridge();
    else startAudioBridge();
  });

  window.addEventListener("pagehide", stopAudioBridge);
})();
