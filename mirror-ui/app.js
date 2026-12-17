(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const BOOTSTRAP_REFRESH_MS = 10 * 60 * 1000;
  const HEALTH_POLL_ONLINE_MS = 60 * 1000;
  const HEALTH_POLL_OFFLINE_MS = 15 * 1000;
  const HEARTBEAT_MS = 25 * 1000;
  const STALE_SOCKET_MS = 65 * 1000;

  const state = {
    config: {},
    socket: null,
    reconnectTimer: null,
    heartbeatTimer: null,
    healthTimer: null,
    lastSocketActivity: 0,
    reconnect: 1000,
    provider: "local",
    scene: "ambient",
    jarvisState: "sleeping",
    muted: false,
    presenceLabel: "PRIVATE MODE",
    media: null,
    cards: [],
    timers: [],
    metrics: { local: [], "gemini-live": [] },
    health: {},
    lastHealth: 0,
    frontendFaults: new Set(),
    shuttingDown: false,
    lastClockKey: "",
    lastDateKey: "",
    lastTopologyKey: "",
    lastTimersKey: "",
    pendingAmp: 0,
    ampRafId: 0,
    bootstrapPending: false
  };

  const els = Object.fromEntries(
    [
      "clock",
      "date",
      "temperature",
      "weatherSummary",
      "weatherLocation",
      "calendar",
      "calendarCount",
      "news",
      "provider",
      "status",
      "statusEyebrow",
      "transcript",
      "userText",
      "assistantText",
      "cards",
      "timersPanel",
      "timers",
      "timerCount",
      "media",
      "mediaArt",
      "mediaSource",
      "mediaTitle",
      "mediaArtist",
      "mediaProgress",
      "topology",
      "topologyLabel",
      "components",
      "metrics",
      "metricRows",
      "connection",
      "sceneLabel",
      "presence",
      "announcer"
    ].map((id) => [id, $(id)])
  );

  const escape = (value) => {
    const span = document.createElement("span");
    span.textContent = String(value ?? "");
    return span.innerHTML;
  };

  async function fetchJson(url, options = {}, timeoutMs = 6000) {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const response = await fetch(url, { ...options, signal: controller.signal });
      if (!response.ok) throw new Error("request_failed");
      const data = await response.json();
      if (!data || typeof data !== "object") throw new Error("invalid_response");
      return data;
    } finally {
      clearTimeout(timeout);
    }
  }

  function reportFrontendError(category, { fatal = false } = {}) {
    state.frontendFaults.add(String(category || "unknown"));
    applyHealth(state.health);
    if (fatal) {
      setJarvisState("error", "Display unavailable");
    } else {
      els.announcer.textContent = "Some mirror information is temporarily unavailable";
    }
  }

  function clearFrontendError(category) {
    if (category) state.frontendFaults.delete(category);
    else state.frontendFaults.clear();
    applyHealth(state.health);
    if (!state.frontendFaults.size && state.jarvisState === "error") {
      setJarvisState("sleeping", "Ready");
    }
  }

  function setProviderLabel(provider) {
    state.provider = provider === "gemini-live" ? "gemini-live" : "local";
    els.provider.textContent = state.provider === "gemini-live" ? "GEMINI LIVE" : "LOCAL INTELLIGENCE";
  }

  function scheduleAmplitude(value) {
    state.pendingAmp = Math.max(0, Math.min(1, Number(value) || 0));
    if (state.ampRafId) return;
    state.ampRafId = requestAnimationFrame(() => {
      state.ampRafId = 0;
      document.documentElement.style.setProperty("--amp", state.pendingAmp.toFixed(3));
    });
  }

  function tickClock() {
    const now = new Date();
    const locale = state.config.locale || undefined;
    const dateKey = `${locale || ""}|${now.getFullYear()}-${now.getMonth()}-${now.getDate()}`;
    const clockKey = `${dateKey}-${now.getHours()}:${now.getMinutes()}`;

    if (clockKey !== state.lastClockKey) {
      state.lastClockKey = clockKey;
      els.clock.textContent = now.toLocaleTimeString(locale, {
        hour: "2-digit",
        minute: "2-digit",
        hour12: false
      });
      els.clock.dateTime = now.toISOString();
      resolveScene();
    }

    if (dateKey !== state.lastDateKey) {
      state.lastDateKey = dateKey;
      els.date.textContent = now
        .toLocaleDateString(locale, {
          weekday: "long",
          day: "numeric",
          month: "long"
        })
        .toUpperCase();
    }

    if (state.timers.length) tickTimers();
    if (state.media?.isPlaying) tickMedia();
    if (state.cards.length) expireCards();
  }

  function renderWeather(temperature, weatherCode, location) {
    els.temperature.textContent = `${Math.round(Number(temperature))}°`;
    els.weatherSummary.textContent = weatherLabel(Number(weatherCode));
    els.weatherLocation.textContent = location || "";
  }

  async function loadBootstrap({ force = false } = {}) {
    if (!force && state.scene === "night") {
      state.bootstrapPending = true;
      return;
    }
    state.bootstrapPending = false;
    try {
      const data = await fetchJson("/api/mirror/bootstrap", { cache: "no-store" });
      state.config = data.config && typeof data.config === "object" ? data.config : {};
      state.lastClockKey = "";
      state.lastDateKey = "";
      tickClock();
      renderCalendar(Array.isArray(data.calendar) ? data.calendar : []);
      renderNews(Array.isArray(data.news) ? data.news : []);
      clearFrontendError("bootstrap");
      if (data.weather && Number.isFinite(Number(data.weather.temperature))) {
        renderWeather(data.weather.temperature, data.weather.weatherCode, state.config.location);
      } else {
        await loadWeather();
      }
    } catch {
      renderCalendar([]);
      renderNews([]);
      reportFrontendError("bootstrap");
    }
  }

  async function loadWeather() {
    const { latitude, longitude, location } = state.config;
    if (!Number.isFinite(latitude) || !Number.isFinite(longitude)) return;
    try {
      const url = new URL("https://api.open-meteo.com/v1/forecast");
      url.search = new URLSearchParams({
        latitude,
        longitude,
        current: "temperature_2m,weather_code",
        timezone: "auto"
      });
      const data = await fetchJson(url, {}, 5000);
      if (!data.current || !Number.isFinite(Number(data.current.temperature_2m))) {
        throw new Error("invalid_weather");
      }
      renderWeather(data.current.temperature_2m, data.current.weather_code, location);
    } catch {
      els.temperature.textContent = "--°";
      els.weatherSummary.textContent = "Weather unavailable";
    }
  }

  const weatherLabel = (code) => {
    if (code === 0) return "Clear";
    if (code < 4) return "Partly cloudy";
    if (code < 50) return "Low visibility";
    if (code < 70) return "Rain";
    if (code < 80) return "Snow";
    if (code < 96) return "Showers";
    return "Thunderstorm";
  };

  function renderCalendar(items) {
    els.calendarCount.textContent = `${items.length} EVENTS`;
    els.calendar.classList.toggle("muted", !items.length);
    els.calendar.innerHTML = items.length
      ? items
          .slice(0, 5)
          .map(
            (item) =>
              `<div class="list-item"><time>${escape(item.when)}</time><div><strong>${escape(item.title)}</strong><small>${escape(item.location || "")}</small></div></div>`
          )
          .join("")
      : "No upcoming events";
  }

  function renderNews(items) {
    els.news.classList.toggle("muted", !items.length);
    els.news.innerHTML = items.length
      ? items
          .slice(0, 5)
          .map(
            (item) =>
              `<div class="list-item"><time>${escape(item.source || "NEWS")}</time><div><strong>${escape(item.title)}</strong></div></div>`
          )
          .join("")
      : "No headlines";
  }

  function stopHeartbeat() {
    if (state.heartbeatTimer) clearInterval(state.heartbeatTimer);
    state.heartbeatTimer = null;
  }

  function connect() {
    if (
      state.shuttingDown ||
      (state.socket &&
        (state.socket.readyState === WebSocket.OPEN || state.socket.readyState === WebSocket.CONNECTING))
    ) {
      return;
    }

    try {
      const protocol = location.protocol === "https:" ? "wss:" : "ws:";
      const url = new URL(state.config.websocketUrl || `${protocol}//${location.host}/ws`);
      if (!/^wss?:$/.test(url.protocol)) throw new Error("invalid_websocket_url");
      url.searchParams.set("client", "mirror");
      state.socket = new WebSocket(url);
    } catch {
      reportFrontendError("connection");
      scheduleReconnect();
      return;
    }

    state.socket.addEventListener("open", () => {
      state.reconnect = 1000;
      state.lastSocketActivity = Date.now();
      if (state.reconnectTimer) clearTimeout(state.reconnectTimer);
      state.reconnectTimer = null;
      els.connection.classList.add("online");
      els.connection.innerHTML = "<i></i>JARVIS ONLINE";
      clearFrontendError("connection");
      stopHeartbeat();
      state.heartbeatTimer = setInterval(() => {
        if (state.socket?.readyState !== WebSocket.OPEN) return;
        if (Date.now() - state.lastSocketActivity > STALE_SOCKET_MS) {
          state.socket.close();
          return;
        }
        try {
          state.socket.send(JSON.stringify({ action: "ping" }));
        } catch {
          state.socket.close();
        }
      }, HEARTBEAT_MS);
    });

    state.socket.addEventListener("message", (event) => {
      state.lastSocketActivity = Date.now();
      if (typeof event.data !== "string" || event.data.length > 131072) {
        reportFrontendError("protocol");
        return;
      }
      try {
        handleEvent(JSON.parse(event.data));
        clearFrontendError("protocol");
      } catch {
        reportFrontendError("protocol");
      }
    });

    state.socket.addEventListener("close", () => {
      stopHeartbeat();
      state.socket = null;
      els.connection.classList.remove("online");
      els.connection.innerHTML = "<i></i>JARVIS OFFLINE";
      if (!state.shuttingDown) {
        setJarvisState("disconnected");
        scheduleReconnect();
      }
    });

    state.socket.addEventListener("error", () => {
      reportFrontendError("connection");
      state.socket?.close();
    });
  }

  function scheduleReconnect() {
    if (state.reconnectTimer || state.shuttingDown) return;
    state.reconnectTimer = setTimeout(() => {
      state.reconnectTimer = null;
      connect();
    }, state.reconnect);
    state.reconnect = Math.min(10000, state.reconnect * 2);
  }

  function handleEvent(event) {
    if (!event || typeof event !== "object" || Array.isArray(event) || typeof event.type !== "string") return;
    if (event.type === "pong") return;
    if (event.type === "state") setJarvisState(event.state);
    if (event.type === "status") setJarvisState(statusState(event.data), event.data);
    if (event.type === "amplitude") scheduleAmplitude(event.value);
    if (event.type === "provider") setProviderLabel(event.provider);
    if (event.type === "transcript") {
      setTranscript(event.role, event.text);
      if (event.role === "user" && event.is_final !== false && state.provider !== "gemini-live") {
        parseTimer(event.text);
      }
    }
    if (event.type === "token") setTranscript("assistant", els.assistantText.textContent + String(event.token || ""));
    if (event.type === "response") {
      setTranscript("user", event.user);
      setTranscript("assistant", event.assistant);
      deriveCard(event);
    }
    if (event.type === "latency") recordMetrics(event.metrics || {});
    if (event.type === "health") applyHealth(event.components || event);
    if (event.type === "card") addCard(event.card || event);
    if (event.type === "timer") consumeTimerEvent(event);
    if (event.type === "media") applyMedia(event);
    if (event.type === "presence") applyPresence(event);
    if (event.type === "privacy") applyPrivacy(Boolean(event.muted));
    if (event.type === "face_cue") document.body.dataset.expression = event.expression || "neutral";
  }

  const statusState = (value) => {
    const text = String(value || "").toLowerCase();
    if (text.includes("listen")) return "listening";
    if (text.includes("transcrib") || text.includes("think")) return "thinking";
    if (text.includes("speak")) return "speaking";
    if (text.includes("error")) return "error";
    if (text.includes("disconnect")) return "disconnected";
    return "sleeping";
  };

  function setJarvisState(value, label) {
    state.jarvisState = value === "listening-followup" ? "listening" : String(value || "sleeping");
    document.body.dataset.state = state.jarvisState;
    els.status.textContent = label ? String(label).replace(/\.+$/, "") : state.jarvisState;
    els.statusEyebrow.textContent = state.jarvisState === "sleeping" ? "SYSTEM READY" : "VOICE CHANNEL ACTIVE";
    els.announcer.textContent = `Jarvis ${els.status.textContent}`;
    if (state.jarvisState === "listening") {
      els.userText.textContent = "";
      els.assistantText.textContent = "";
    }
    resolveScene();
  }

  function setTranscript(role, text) {
    if (role === "user") els.userText.textContent = String(text || "");
    else els.assistantText.textContent = String(text || "");
    els.transcript.hidden = !(els.userText.textContent || els.assistantText.textContent);
  }

  function resolveScene() {
    const hour = new Date().getHours();
    const startHour = Number(state.config.nightStartHour ?? 23);
    const endHour = Number(state.config.nightEndHour ?? 6);
    const night = startHour > endHour ? hour >= startHour || hour < endHour : hour >= startHour && hour < endHour;
    const scene = state.media?.isPlaying
      ? "music"
      : ["listening", "thinking", "speaking"].includes(state.jarvisState)
        ? "conversation"
        : night
          ? "night"
          : "ambient";
    if (scene !== state.scene) {
      const wasNight = state.scene === "night";
      state.scene = scene;
      document.body.dataset.scene = scene;
      els.sceneLabel.textContent = `${scene.toUpperCase()} SCENE`;
      if (wasNight && state.bootstrapPending) loadBootstrap({ force: true });
    }
  }

  function addCard(card) {
    const safe = {
      id: String(card.id || Date.now()),
      kind: String(card.kind || "info"),
      title: String(card.title || "Jarvis"),
      subtitle: String(card.subtitle || card.value || ""),
      expires: Date.now() + Math.max(1000, Number(card.lifetime || 15000))
    };
    state.cards = [safe, ...state.cards.filter((item) => item.id !== safe.id)].slice(0, 3);
    renderCards();
  }

  function deriveCard(event) {
    const query = String(event.user || "").toLowerCase();
    if (/weather|forecast|temperature|rain/.test(query)) {
      addCard({
        kind: "weather",
        title: els.temperature.textContent,
        subtitle: els.weatherSummary.textContent
      });
    }
  }

  function expireCards() {
    const now = Date.now();
    const active = state.cards.filter((card) => card.expires > now);
    if (active.length !== state.cards.length) {
      state.cards = active;
      renderCards();
    }
  }

  function renderCards() {
    const now = Date.now();
    state.cards = state.cards.filter((card) => card.expires > now);
    els.cards.innerHTML = state.cards
      .map(
        (card) =>
          `<article class="card"><small>${escape(card.kind)}</small><strong>${escape(card.title)}</strong><span>${escape(card.subtitle)}</span></article>`
      )
      .join("");
  }

  function loadTimers() {
    try {
      state.timers = JSON.parse(localStorage.getItem("jarvis-standalone-timers-v1") || "[]").filter(
        (timer) => timer.endsAt > Date.now()
      );
    } catch {
      state.timers = [];
    }
  }

  function saveTimers() {
    try {
      localStorage.setItem("jarvis-standalone-timers-v1", JSON.stringify(state.timers));
    } catch {
      // Ignore storage quota / private mode failures.
    }
  }

  function consumeTimerEvent(event) {
    if (event.action === "cancel" || event.action === "complete") {
      state.timers = state.timers.filter((timer) => timer.id !== String(event.id));
      saveTimers();
      return renderTimers();
    }
    const duration = Number(event.durationMs || event.duration_ms || Number(event.seconds) * 1000);
    const endsAt = Number(event.endsAt || event.ends_at) || Date.now() + duration;
    const id = String(event.id || Date.now());
    if (endsAt > Date.now()) {
      state.timers = [
        ...state.timers.filter((timer) => timer.id !== id),
        {
          id,
          label: String(event.label || "Timer"),
          endsAt,
          repeatMs: Number(event.repeatMs || 0)
        }
      ];
      saveTimers();
      renderTimers();
    }
  }

  function parseTimer(text) {
    const normalized = String(text || "").toLowerCase();
    if (!/(timer|countdown|จับเวลา)/.test(normalized)) return;
    const units = {
      second: 1000,
      seconds: 1000,
      minute: 60000,
      minutes: 60000,
      hour: 3600000,
      hours: 3600000,
      "วินาที": 1000,
      "นาที": 60000,
      "ชั่วโมง": 3600000
    };
    let duration = 0;
    for (const match of normalized.matchAll(/(\d+(?:\.\d+)?)\s*(seconds?|minutes?|hours?|วินาที|นาที|ชั่วโมง)/g)) {
      duration += Number(match[1]) * units[match[2]];
    }
    if (duration) consumeTimerEvent({ durationMs: duration, label: "Voice timer" });
  }

  function tickTimers() {
    let changed = false;
    for (const timer of state.timers) {
      if (timer.endsAt <= Date.now()) {
        els.announcer.textContent = `${timer.label} complete`;
        addCard({ kind: "timer", title: timer.label, subtitle: "Complete", lifetime: 30000 });
        sendFaceCue("excited", "timer");
        if (timer.repeatMs) {
          timer.endsAt = Date.now() + timer.repeatMs;
        } else {
          timer.done = true;
        }
        changed = true;
      }
    }
    if (changed) {
      state.timers = state.timers.filter((timer) => !timer.done);
      saveTimers();
    }
    renderTimers();
  }

  function remaining(ms) {
    const total = Math.max(0, Math.ceil(ms / 1000));
    const m = Math.floor(total / 60);
    const s = total % 60;
    return `${m}:${String(s).padStart(2, "0")}`;
  }

  function renderTimers() {
    const now = Date.now();
    const rows = state.timers.map((timer) => [timer.label, remaining(timer.endsAt - now)]);
    const key = rows.map(([label, text]) => `${label}:${text}`).join("|");
    if (key === state.lastTimersKey) return;
    state.lastTimersKey = key;
    els.timersPanel.hidden = !rows.length;
    els.timerCount.textContent = `${rows.length} ACTIVE`;
    els.timers.innerHTML = rows
      .map(([label, text]) => `<div class="timer-row"><span>${escape(label)}</span><strong>${text}</strong></div>`)
      .join("");
  }

  function applyMedia(event) {
    const item = event.item || event.track || event;
    state.media = {
      title: String(item.title || item.name || "Unknown track"),
      artist: String(
        item.artist ||
          event.artist ||
          (Array.isArray(item.artists) ? item.artists.map((a) => a.name || a).join(", ") : "")
      ),
      image: String(event.image || item.image || item.album?.images?.[0]?.url || ""),
      source: String(event.source || "media"),
      isPlaying: Boolean(event.isPlaying ?? event.is_playing ?? event.playing),
      progress: Number(event.progressMs || event.progress_ms || 0),
      duration: Number(item.durationMs || item.duration_ms || event.durationMs || 0)
    };
    sendFaceCue(state.media.isPlaying ? "music" : "neutral", "media");
    renderMedia();
    resolveScene();
  }

  function tickMedia() {
    if (state.media?.isPlaying) {
      state.media.progress = Math.min(state.media.duration || Infinity, state.media.progress + 1000);
    }
    renderMedia();
  }

  function renderMedia() {
    if (!state.media) {
      els.media.hidden = true;
      return;
    }
    els.media.hidden = !state.media.isPlaying;
    els.mediaArt.hidden = !/^https?:/.test(state.media.image);
    els.mediaArt.src = els.mediaArt.hidden ? "" : state.media.image;
    els.mediaSource.textContent = state.media.source.toUpperCase();
    els.mediaTitle.textContent = state.media.title;
    els.mediaArtist.textContent = state.media.artist;
    els.mediaProgress.max = state.media.duration || 100;
    els.mediaProgress.value = Math.max(0, Math.min(els.mediaProgress.max, state.media.progress));
  }

  function applyPresence(event) {
    state.presenceLabel = event.present
      ? `${String(event.profile || event.user || "OWNER").toUpperCase()} PRESENT`
      : "PRIVATE MODE";
    if (!state.muted) els.presence.textContent = state.presenceLabel;
  }

  function applyPrivacy(muted) {
    state.muted = Boolean(muted);
    document.body.dataset.muted = state.muted ? "true" : "false";
    els.presence.textContent = state.muted ? "MIC MUTED" : state.presenceLabel;
  }

  function recordMetrics(metrics) {
    const clean = {};
    for (const [key, value] of Object.entries(metrics)) {
      if (value !== null && value !== "" && Number.isFinite(Number(value))) {
        clean[key] = Number(value);
      }
    }
    state.metrics[state.provider].push(clean);
    state.metrics[state.provider] = state.metrics[state.provider].slice(-60);
    renderMetrics();
  }

  const percentile = (values, p) => {
    if (!values.length) return null;
    const sorted = [...values].sort((a, b) => a - b);
    return sorted[Math.min(sorted.length - 1, Math.ceil(values.length * p) - 1)];
  };

  function renderMetrics() {
    const rows = [];
    for (const provider of ["gemini-live", "local"]) {
      const values = state.metrics[provider].map((item) => item.total_roundtrip_ms).filter(Number.isFinite);
      if (values.length) {
        rows.push(
          `<div class="metric-row"><strong>${provider === "gemini-live" ? "CLOUD" : "LOCAL"}</strong><span>p50 ${Math.round(percentile(values, 0.5))}ms</span><span>p95 ${Math.round(percentile(values, 0.95))}ms</span></div>`
        );
      }
    }
    els.metrics.hidden = !rows.length;
    els.metricRows.innerHTML = rows.join("");
  }

  function scheduleHealthPoll() {
    if (state.healthTimer) clearTimeout(state.healthTimer);
    if (state.shuttingDown) return;
    const wsOpen = state.socket?.readyState === WebSocket.OPEN;
    const delay = wsOpen ? HEALTH_POLL_ONLINE_MS : HEALTH_POLL_OFFLINE_MS;
    state.healthTimer = setTimeout(() => {
      state.healthTimer = null;
      pollHealth();
    }, delay);
  }

  async function pollHealth() {
    try {
      const started = performance.now();
      const health = await fetchJson("/health", { cache: "no-store" }, 5000);
      if (health.conversation_provider) setProviderLabel(health.conversation_provider);
      if (typeof health.mic_muted === "boolean") applyPrivacy(health.mic_muted);
      if (Array.isArray(health.active_timers)) {
        for (const timer of health.active_timers) {
          consumeTimerEvent({ id: timer.id, label: timer.label, endsAt: timer.endsAt });
        }
      }
      applyHealth({
        backend: health.status === "ok",
        pi: true,
        phone: health.phone_connected !== false,
        microphone: Boolean(health.audio_available),
        speaker: Boolean(health.audio_available),
        gemini: Boolean(health.gemini_configured),
        ollama: Boolean(health.ollama_available),
        localFallbackEnabled: health.local_fallback_enabled !== false
      });
      state.health.networkMs = Math.round(performance.now() - started);
    } catch {
      applyHealth({ ...state.health, backend: false });
    } finally {
      scheduleHealthPoll();
    }
  }

  function applyHealth(health) {
    if (!health || typeof health !== "object") return;
    state.health = { ...state.health, ...health };
    state.lastHealth = Date.now();
    const backendOk = state.health.backend !== false && state.health.msi !== false;
    const localRequired = state.provider === "local" && state.health.localFallbackEnabled !== false;
    const relevant = [
      { name: "backend", ok: backendOk },
      { name: "pi", ok: true },
      { name: "phone", ok: state.health.phone !== false },
      { name: "gemini", ok: state.provider !== "gemini-live" || state.health.gemini !== false },
      { name: "ollama", ok: !localRequired || state.health.ollama !== false },
      { name: "microphone", ok: state.health.microphone !== false },
      { name: "speaker", ok: state.health.speaker !== false },
      { name: "display", ok: !state.frontendFaults.size }
    ];
    const fault = relevant.some((item) => !item.ok) || (state.health.networkMs || 0) > 2500;
    const topologyKey = `${fault ? "1" : "0"}|${relevant.map((item) => (item.ok ? "1" : "0")).join("")}`;
    if (topologyKey === state.lastTopologyKey) return;
    state.lastTopologyKey = topologyKey;
    els.topology.hidden = !fault;
    els.topologyLabel.textContent = fault ? "ATTENTION" : "NOMINAL";
    els.components.innerHTML = relevant
      .map((item) => `<span class="component ${item.ok ? "" : "offline"}">${escape(item.name)}</span>`)
      .join("");
  }

  function sendFaceCue(expression, source) {
    if (state.socket?.readyState !== WebSocket.OPEN) return;
    try {
      state.socket.send(
        JSON.stringify({
          action: "client_event",
          event: { type: "face_cue", expression, source }
        })
      );
    } catch {
      reportFrontendError("connection");
      state.socket?.close();
    }
  }

  if (new URLSearchParams(window.location.search).get("lite") === "1") {
    document.body.dataset.lite = "true";
  }

  els.mediaArt.addEventListener("error", () => {
    els.mediaArt.hidden = true;
    els.mediaArt.removeAttribute("src");
  });

  window.addEventListener("error", () => reportFrontendError("runtime", { fatal: true }));
  window.addEventListener("unhandledrejection", (event) => {
    event.preventDefault();
    reportFrontendError("runtime", { fatal: true });
  });

  window.addEventListener("pagehide", () => {
    state.shuttingDown = true;
    stopHeartbeat();
    if (state.healthTimer) clearTimeout(state.healthTimer);
    state.healthTimer = null;
    if (state.reconnectTimer) clearTimeout(state.reconnectTimer);
    state.reconnectTimer = null;
    state.socket?.close(1000, "page hidden");
  });

  window.addEventListener("pageshow", () => {
    state.shuttingDown = false;
    connect();
    pollHealth();
  });

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      state.shuttingDown = false;
      pollHealth();
      if (!state.socket || state.socket.readyState === WebSocket.CLOSED) connect();
    }
  });

  loadTimers();
  renderTimers();
  tickClock();
  setInterval(tickClock, 1000);
  setInterval(() => loadBootstrap(), BOOTSTRAP_REFRESH_MS);
  connect();
  pollHealth();
  loadBootstrap({ force: true });

  window.JarvisMirror = { handleEvent, parseTimer, addCard };
})();
