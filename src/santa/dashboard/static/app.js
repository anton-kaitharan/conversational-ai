"use strict";

const $ = (id) => document.getElementById(id);
const viewNames = {live: "LIVE CONVERSATION", audio: "AUDIO SETUP", ai: "AI CONFIGURATION", diagnostics: "DIAGNOSTICS"};
const stateMessages = {
  STOPPED: "Santa is ready when you are.", INITIALIZING: "Checking resources and preparing local workers.",
  LISTENING: "Listening for a visitor.", SPEECH_DETECTED: "Speech detected · finishing the utterance.",
  TRANSCRIBING: "Understanding the finalized speech.", THINKING: "Santa is considering a safe, natural response.",
  SYNTHESIZING: "Preparing Santa’s voice.", SPEAKING: "Santa’s audio output is active.",
  RECOVERING: "Recovering the conversation pipeline.", STOPPING: "Stopping audio and releasing model resources.",
  ERROR: "The session needs attention before it can continue.",
};
const settingIds = ["input-device", "output-device", "tts-provider", "execution-mode", "acknowledgements", "welcome-message", "mock-tts",
  "input-gain", "minimum-audio-rms", "vad-threshold", "vad-silence-ms", "vad-min-speech-ms", "vad-max-utterance-ms",
  "playback-tail-seconds", "inactivity-timeout-seconds"];
let config = {};
let busy = false;
let toastTimer;
let hasResourceSnapshot = false;
let seenEventIds = new Set();
let historyIds = new Set();
let lastHistoryTurns = 0;
let lastStatus = {state: "STOPPED", active: false, turns: 0};
let microphoneRecommendation = null;

function toast(message) {
  const node = $("toast"); node.textContent = message; node.classList.add("show");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => node.classList.remove("show"), 3600);
}
async function api(path, options = {}) {
  const response = await fetch(path, {cache: "no-store", ...options,
    headers: {"Content-Type": "application/json", ...(options.headers || {})}});
  const value = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(value.error || `Request failed (${response.status})`);
  return value;
}
const post = (path, body = {}) => api(path, {method: "POST", body: JSON.stringify(body)});
function safeNumber(value, digits = 2) {
  return typeof value === "number" && Number.isFinite(value) ? `${value.toFixed(digits)} s` : "—";
}
function setBusy(value) {
  busy = value;
  $("activate").disabled = value || lastStatus.active;
  $("stop").disabled = value || !lastStatus.active;
  $("reset").disabled = value || !lastStatus.active;
  if (value || lastStatus.active) for (const id of settingIds) $(id).disabled = true;
  else for (const id of settingIds) $(id).disabled = false;
}
function setView(name, {updateHash = false} = {}) {
  if (!viewNames[name]) name = "live";
  document.querySelectorAll(".screen[data-view]").forEach((section) => {
    const active = section.dataset.view === name;
    section.hidden = !active;
    section.classList.toggle("active", active);
  });
  document.querySelectorAll("[data-view-link]").forEach((link) => {
    const active = link.dataset.viewLink === name;
    link.classList.toggle("active", active);
    if (active) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
  });
  $("view-label").textContent = viewNames[name];
  if (updateHash && location.hash !== `#${name}`) history.replaceState(null, "", `#${name}`);
}
function routeFromHash() {
  const legacy = {overview: "live", intelligence: "ai", resources: "diagnostics"};
  const name = (location.hash || "#live").slice(1);
  setView(legacy[name] || name);
}
function setCurrentText(id, value, placeholder) {
  const node = $(id);
  node.textContent = value || placeholder;
  node.classList.toggle("empty-copy", !value);
}
function updateState(status) {
  lastStatus = status;
  const state = stateMessages[status.state] ? status.state : "ERROR";
  $("state-text").textContent = state;
  const startupElapsed = status.initialization_seconds == null ? ""
    : ` · ${Number(status.initialization_seconds).toFixed(1)} s`;
  $("state-message").textContent = status.error ||
    (state === "INITIALIZING" ? `${status.startup_message || stateMessages.INITIALIZING}${startupElapsed}`
      : stateMessages[state]);
  $("state-visual").dataset.state = state;
  $("session-duration").textContent = `${String(Math.floor((status.session_seconds || 0) / 60)).padStart(2, "0")}:${String(Math.floor((status.session_seconds || 0) % 60)).padStart(2, "0")}`;
  $("turn-count").textContent = String(status.turns || 0);
  $("activate").disabled = busy || status.active || ["INITIALIZING", "STOPPING"].includes(state);
  $("stop").disabled = busy || !status.active;
  $("reset").disabled = busy || !status.active;
  for (const id of settingIds) $(id).disabled = busy || status.active;
  for (const id of ["test-mic", "test-speaker", "calibrate-noise", "calibrate-speech", "apply-calibration"])
    $(id).disabled = busy || status.active || (id === "apply-calibration" && !microphoneRecommendation?.apply_allowed);
  setCurrentText("visitor-text", status.visitor_transcript, "The recognized utterance appears here after speech is finalized.");
  setCurrentText("santa-text", status.santa_response, "Santa’s validated response will appear here.");
  $("conversation-provider").textContent = status.provider ? `LAST TTS · ${status.provider.toUpperCase()}` : `TTS · ${(config.tts_provider || "elevenlabs").toUpperCase()}`;
  $("mode-pill").textContent = `${(config.execution_mode || "auto")} · ${(config.tts_provider || "elevenlabs")}`;
  $("mock-pill").classList.toggle("hidden", !config.mock_tts);
  $("session-error").textContent = status.error || "";
  $("diagnostic-error").textContent = status.error || "No reported session error.";
  $("topbar-status").textContent = status.active ? stateMessages[state] : "Offline-first conversational assistant";
  $("config-lock-note").textContent = status.active ? "Stop Santa before changing configuration" : "Changes apply after saving and the next activation";
  const speaking = state === "SPEAKING";
  const mockSpeaking = speaking && config.mock_tts;
  $("output-label").textContent = mockSpeaking ? "MOCK · SILENT" : speaking ? "AUDIO API ACTIVE" : status.santa_response ? "VALIDATED RESPONSE" : "READY";
  $("output-label").dataset.kind = mockSpeaking ? "mock" : speaking ? "speaking" : "ready";
  $("audio-truth").dataset.kind = mockSpeaking ? "mock" : speaking ? "speaking" : "";
  $("audio-truth-text").textContent = mockSpeaking
    ? "Silent mock audio submitted · no generated voice"
    : speaking ? "Audio API active · audible onset is not measured"
      : state === "SYNTHESIZING" ? "Validated text · preparing audio"
        : status.santa_response ? "Validated text · playback complete or unavailable" : "No speech output yet";
  $("activity-audio-state").textContent = state === "LISTENING" ? "Microphone listening"
    : state === "SPEECH_DETECTED" ? "Speech detected"
      : ["TRANSCRIBING", "THINKING", "SYNTHESIZING", "SPEAKING"].includes(state) ? "Microphone suppressed"
        : status.active ? "Session active" : "Microphone idle";
  if (status.turns !== lastHistoryTurns && status.turns > 0) refreshHistory();
  if ((status.latency_metrics || {}).total_seconds != null) renderLatency(status.latency_metrics);
  if (status.mic_level) updateMicLevel(status.mic_level.rms, status.mic_level.peak, status.mic_level.age_seconds);
  else if (status.active) updateMicLevel(0, 0, 99);
  const audio = status.utterance_diagnostics;
  $("utterance-diagnostics").textContent = audio
    ? `Finalized utterance · raw RMS ${Number(audio.raw_rms).toFixed(5)} → after gain ${Number(audio.rms_after_gain).toFixed(5)} · peak ${Number(audio.peak_after_gain).toFixed(4)} · clipping ${Number(audio.clipping_percent).toFixed(3)}% · speech ${Number(audio.speech_duration_seconds).toFixed(2)} s · audio ${Number(audio.finalized_audio_seconds).toFixed(2)} s / ${Number(audio.sample_count).toLocaleString()} samples · ${audio.source_rate} Hz/${audio.source_channels} ch → mono 16 kHz · VAD confidence ${audio.vad_confidence == null ? "—" : Number(audio.vad_confidence).toFixed(3)} · endpoint ${Number(audio.endpoint_seconds).toFixed(3)} s${audio.truncated ? " · MAX DURATION REACHED" : ""}.`
    : "Finalized utterance diagnostics appear here during a session.";
  const asr = status.transcription_diagnostics;
  $("transcription-diagnostics").textContent = asr
    ? `Faster Whisper · ${Number(asr.inference_seconds).toFixed(3)} s inference on ${Number(asr.audio_seconds).toFixed(2)} s audio · ${asr.rejection_category.replaceAll("_", " ")}${asr.language_probability == null ? "" : ` · language confidence ${Number(asr.language_probability).toFixed(3)}`}.`
    : "Whisper timing and rejection category appear here after recognition.";
}
function clampPercent(value) { return Math.max(0, Math.min(100, value)); }
function percent(value, total) { return total > 0 ? clampPercent(value / total * 100) : 0; }
function updateMicLevel(rms, peak, ageSeconds = 0) {
  const fresh = Number.isFinite(rms) && ageSeconds < 2.5;
  const width = fresh ? clampPercent(Math.max(rms * 1800, rms > 0 ? 1.5 : 0)) : 0;
  for (const [barId, valueId] of [["mic-level", "mic-level-text"], ["mic-level-setup", "mic-level-text-setup"]]) {
    const bar = $(barId);
    bar.style.width = `${width}%`;
    const track = bar.parentElement;
    if (track.getAttribute("role") === "meter") track.setAttribute("aria-valuenow", String(Math.round(width)));
    $(valueId).textContent = fresh ? `RMS ${rms.toFixed(4)} · peak ${Number(peak || 0).toFixed(3)}` : "No live sample";
  }
  $("mic-signal-status").textContent = fresh ? "Live input after configured gain" : "Waiting for an active mic sample";
}
function formatTime(timestamp) {
  const date = new Date(Number(timestamp) * 1000);
  return Number.isNaN(date.getTime()) ? "—" : new Intl.DateTimeFormat(undefined, {hour: "numeric", minute: "2-digit", second: "2-digit"}).format(date);
}
function makeMessage(label, content, extraClass = "") {
  const block = document.createElement("div"); block.className = `history-message ${extraClass}`;
  const heading = document.createElement("span"); heading.className = "history-message-label"; heading.textContent = label;
  const text = document.createElement("p"); text.textContent = content;
  block.append(heading, text);
  return block;
}
function nearHistoryBottom() {
  const node = $("history-list");
  return node.scrollHeight - node.scrollTop - node.clientHeight < 54;
}
function clearHistory() {
  historyIds.clear(); lastHistoryTurns = 0;
  const list = $("history-list"); list.replaceChildren($("history-empty")); $("history-empty").hidden = false;
}
function renderHistory(turns) {
  const list = $("history-list");
  const stick = nearHistoryBottom();
  const scroll = list.scrollTop;
  const rows = Array.isArray(turns) ? turns.slice(-30) : [];
  historyIds = new Set();
  const fragment = document.createDocumentFragment();
  for (let index = 0; index < rows.length; index += 1) {
    const turn = rows[index];
    if (turn.id != null) historyIds.add(String(turn.id));
    const card = document.createElement("article"); card.className = "history-turn";
    const header = document.createElement("div"); header.className = "history-turn-head";
    const title = document.createElement("strong"); title.textContent = `TURN ${turn.turn || (rows.length - rows.length + index + 1)}`;
    const meta = document.createElement("span"); meta.className = "history-turn-meta";
    const time = document.createElement("span"); time.textContent = formatTime(turn.at);
    const latency = document.createElement("span"); latency.textContent = turn.latency_seconds == null ? "Latency —" : `${Number(turn.latency_seconds).toFixed(2)} s`;
    meta.append(time, latency); header.append(title, meta);
    const pair = document.createElement("div"); pair.className = "history-pair";
    pair.append(makeMessage("VISITOR", String(turn.visitor || "")), makeMessage("SANTA · VALIDATED", String(turn.response || ""), "santa-message"));
    card.append(header, pair); fragment.append(card);
  }
  list.replaceChildren(fragment);
  $("history-empty").hidden = rows.length > 0;
  if (!rows.length) list.append($("history-empty"));
  lastHistoryTurns = rows.length;
  if (stick) list.scrollTop = list.scrollHeight; else list.scrollTop = scroll;
}
async function refreshHistory() {
  try { renderHistory(await api("/api/history")); } catch (_) { /* The current turn remains visible through status. */ }
}
function appendTurn(turn) {
  const id = turn.id == null ? `${turn.at}:${turn.turn || "turn"}` : String(turn.id);
  if (historyIds.has(id)) return;
  historyIds.add(id);
  const list = $("history-list"); const stick = nearHistoryBottom(); const oldScroll = list.scrollTop;
  const card = document.createElement("article"); card.className = "history-turn"; card.dataset.eventId = id;
  const header = document.createElement("div"); header.className = "history-turn-head";
  const title = document.createElement("strong"); title.textContent = `TURN ${turn.turn || historyIds.size}`;
  const meta = document.createElement("span"); meta.className = "history-turn-meta";
  const time = document.createElement("span"); time.textContent = formatTime(turn.at);
  const latency = document.createElement("span"); latency.textContent = turn.latency_seconds == null ? "Latency —" : `${Number(turn.latency_seconds).toFixed(2)} s`;
  meta.append(time, latency); header.append(title, meta);
  const pair = document.createElement("div"); pair.className = "history-pair";
  pair.append(makeMessage("VISITOR", String(turn.visitor || "")), makeMessage("SANTA · VALIDATED", String(turn.response || ""), "santa-message"));
  card.append(header, pair); $("history-empty").hidden = true; list.append(card);
  while (list.querySelectorAll(".history-turn").length > 30) list.querySelector(".history-turn").remove();
  lastHistoryTurns = list.querySelectorAll(".history-turn").length;
  if (stick) list.scrollTop = list.scrollHeight; else list.scrollTop = oldScroll;
}
function clearSessionContent() {
  clearHistory();
  setCurrentText("visitor-text", "", "The recognized utterance appears here after speech is finalized.");
  setCurrentText("santa-text", "", "Santa’s validated response will appear here.");
  $("turn-latency").textContent = "—";
  renderLatency(null);
}
function applyEvent(event) {
  const eventId = event.id == null ? `${event.at}:${event.type}` : String(event.id);
  if (seenEventIds.has(eventId)) return;
  seenEventIds.add(eventId);
  if (event.type === "activation_started") { clearSessionContent(); updateMicLevel(0, 0, 99); }
  if (event.type === "conversation_reset" || event.type === "reset") clearSessionContent();
  if (event.type === "transcript") {
    setCurrentText("visitor-text", String(event.text || ""), "The recognized utterance appears here after speech is finalized.");
    $("transcript-label").textContent = "FINAL TRANSCRIPT";
  } else if (event.type === "response") {
    setCurrentText("santa-text", String(event.text || ""), "Santa’s validated response will appear here.");
    $("output-label").textContent = "VALIDATED RESPONSE";
    $("audio-truth-text").textContent = "Validated text · preparing audio";
  } else if (event.type === "turn") {
    setCurrentText("visitor-text", String(event.visitor || ""), "The recognized utterance appears here after speech is finalized.");
    setCurrentText("santa-text", String(event.response || ""), "Santa’s validated response will appear here.");
    $("turn-latency").textContent = event.latency_seconds == null ? "—" : `${Number(event.latency_seconds).toFixed(2)} s`;
    renderLatency(event.metrics || null);
    appendTurn({id: event.id, at: event.at, turn: event.turn, visitor: event.visitor, response: event.response, latency_seconds: event.latency_seconds});
  } else if (event.type === "error" || event.type === "worker_error" || event.type === "activation_rejected") {
    const message = String(event.message || event.reason || "Session needs attention.");
    $("session-error").textContent = message; $("diagnostic-error").textContent = message;
  }
}
async function refreshEvents() {
  try {
    const events = await api("/api/events");
    if (!Array.isArray(events)) return;
    for (const event of events) applyEvent(event);
    if (seenEventIds.size > 600) seenEventIds = new Set([...seenEventIds].slice(-300));
  } catch (_) { /* Status polling shows connection failures without duplicating errors. */ }
}
function renderLatency(metrics) {
  const rows = [
    ["Speech endpoint delay", metrics?.endpoint_seconds], ["VAD initialization", metrics?.vad_load_seconds],
    ["Whisper load", metrics?.asr_load_seconds], ["Whisper inference", metrics?.transcription_seconds],
    ["Qwen time to first token", metrics?.llm_first_token_seconds], ["Qwen response generation", metrics?.llm_seconds],
    ["TTS time to first audio", metrics?.tts_first_audio_seconds], ["TTS synthesis", metrics?.synthesis_seconds],
    ["Audio API handoff", metrics?.audio_api_submit_seconds], ["Playback completion", metrics?.playback_seconds],
    ["End-to-end · speech end to audio handoff", metrics?.end_to_end_to_audio_api_submit_seconds],
    ["Total turn", metrics?.total_seconds],
  ];
  const container = $("latency-list"); container.replaceChildren();
  const available = rows.filter(([, value]) => typeof value === "number" && Number.isFinite(value));
  if (!available.length) { const empty = document.createElement("p"); empty.className = "empty-inline"; empty.textContent = "No completed-turn measurements yet."; container.append(empty); return; }
  for (const [label, value] of available) {
    const row = document.createElement("div"); row.className = "latency-row";
    const name = document.createElement("span"); name.textContent = label;
    const measured = document.createElement("strong"); measured.textContent = `${Number(value).toFixed(3)} s`;
    row.append(name, measured); container.append(row);
  }
}
async function refreshResources() {
  try {
    const r = await api("/api/resources");
    if (r.ram) {
      $("ram-value").textContent = `${r.ram.available_gib.toFixed(2)} GiB`;
      $("ram-detail").textContent = `Available of ${r.ram.total_gib.toFixed(2)} GiB`;
      $("ram-bar").style.width = `${percent(r.ram.total_gib - r.ram.available_gib, r.ram.total_gib)}%`;
    }
    $("cpu-value").textContent = r.cpu_percent == null ? "Unavailable" : `${r.cpu_percent.toFixed(1)}%`;
    $("cpu-bar").style.width = `${clampPercent(r.cpu_percent || 0)}%`;
    if (r.gpu?.available) {
      $("vram-value").textContent = `${r.gpu.used_mib} / ${r.gpu.total_mib} MiB`;
      $("gpu-name").textContent = r.gpu.name;
      $("vram-bar").style.width = `${percent(r.gpu.used_mib, r.gpu.total_mib)}%`;
    } else { $("vram-value").textContent = "Unavailable"; $("gpu-name").textContent = "NVIDIA telemetry unavailable"; }
    if (r.storage?.free_gib != null) {
      $("storage-value").textContent = `${r.storage.free_gib.toFixed(1)} GiB free`;
      $("storage-detail").textContent = `${r.storage.path} · ${r.storage.total_gib.toFixed(1)} GiB total`;
      $("storage-bar").style.width = `${percent(r.storage.total_gib - r.storage.free_gib, r.storage.total_gib)}%`;
    }
    const pre = r.preflight || {};
    const resourceOkay = config.execution_mode === "performance" ? pre.performance_ok : pre.sequential_ok;
    const qwenReady = Boolean(r.qwen_model_available);
    const selectedOkay = resourceOkay && qwenReady;
    const reason = !resourceOkay
      ? (config.execution_mode === "performance" ? pre.performance_reason : pre.sequential_reason)
      : !qwenReady ? "Local Ollama does not list the configured Qwen model; start Ollama or verify the local model."
        : "Resource and local model preflight passed.";
    $("preflight-banner").className = `preflight-banner ${selectedOkay ? "" : "fail"}`;
    $("preflight-title").textContent = selectedOkay ? "Activation preflight available" : "Activation preflight blocked";
    $("preflight-text").textContent = selectedOkay
      ? "RAM/VRAM gates and local Qwen metadata pass. Selected audio endpoints are checked again at activation."
      : (reason || "Resource readiness is unavailable; activation remains guarded.");
    $("preflight-mark").textContent = selectedOkay ? "✓" : "!";
    $("ollama-residency").textContent = r.ollama_residency || "No residency data";
    $("qwen-readiness").textContent = qwenReady ? (r.qwen_model || "Qwen model available") : "Configured Qwen model not listed";
    $("llm-readiness").textContent = qwenReady ? "Ollama model metadata available" : "Model readiness not confirmed";
    const cache = r.model_cache || {};
    $("whisper-cache").textContent = cache.ready ? `${cache.model || "Faster Whisper Base"} · ready` : cache.error || "Not available";
    $("backend-memory").textContent = r.dashboard_process_working_set_mib == null ? "Unavailable" : `${r.dashboard_process_working_set_mib.toFixed(1)} MiB`;
    $("resource-updated").textContent = `Updated ${new Date().toLocaleTimeString()}`;
    hasResourceSnapshot = true;
  } catch (error) {
    $("resource-updated").textContent = hasResourceSnapshot ? "Refresh failed · last sample shown" : "Resource check unavailable";
    $("preflight-banner").classList.add("warn");
    $("preflight-title").textContent = "Resource status could not be refreshed";
    $("preflight-text").textContent = hasResourceSnapshot ? "Activation repeats all checks before loading models." : error.message;
  }
}
async function refreshBudget() {
  try {
    const b = await api("/api/budget");
    if (b.error) throw new Error(b.error);
    const current = b.current || {}; const historical = b.historical || {};
    const label = current.status === "active" ? "Additional application allowance active"
      : current.status === "exhausted" ? "Latest additional allowance exhausted"
        : "Historical allowance exhausted · no additional allowance authorized";
    $("budget-state").textContent = b.exhausted ? label : "Application test allowance available";
    $("budget-note").textContent = "Application allowance only · separate from account quota · no automatic renewal";
    $("budget-requests").textContent = `${b.requests_consumed} / ${b.authorized_requests}`;
    $("budget-characters").textContent = `${b.characters_consumed} / ${b.authorized_characters}`;
    $("request-bar").style.width = `${percent(b.requests_consumed, b.authorized_requests)}%`;
    $("character-bar").style.width = `${percent(b.characters_consumed, b.authorized_characters)}%`;
    $("budget-remaining").textContent = b.exhausted ? "None" : `${b.remaining_requests} requests · ${b.remaining_characters} characters`;
    $("budget-current").textContent = `Historical ${historical.consumed_requests ?? "?"}/${historical.authorized_requests ?? "?"} requests · ${historical.consumed_characters ?? "?"}/${historical.authorized_characters ?? "?"} chars. Current ${current.status || "unknown"}: ${current.consumed_requests ?? 0}/${current.authorized_requests ?? 0} requests · ${current.consumed_characters ?? 0}/${current.authorized_characters ?? 0} chars.`;
  } catch (error) { $("budget-state").textContent = "Remote TTS blocked"; $("budget-note").textContent = error.message; }
}
function populate(select, devices, selected, placeholder) {
  select.replaceChildren();
  const option = document.createElement("option"); option.value = ""; option.textContent = placeholder; select.append(option);
  for (const device of devices || []) {
    const item = document.createElement("option"); item.value = String(device.id);
    const rates = Array.isArray(device.supported_sample_rates) && device.supported_sample_rates.length
      ? ` · ${device.supported_sample_rates.map((rate) => `${rate / 1000} kHz`).join(" / ")}` : "";
    item.textContent = `${device.name} · ${device.host_api || "audio"}${rates}`;
    select.append(item);
  }
  select.value = selected == null ? "" : String(selected);
}
async function refreshDevices({saveRecommendation = true} = {}) {
  const result = await api("/api/devices");
  const input = config.input_device ?? result.recommended_input ?? null;
  const output = config.output_device ?? result.recommended_output ?? null;
  populate($("input-device"), result.inputs, input, "Recommended microphone");
  populate($("output-device"), result.outputs, output, "Recommended speaker");
  if (saveRecommendation && config.input_device == null && config.output_device == null && (input != null || output != null))
    config = await post("/api/config", {input_device: input, output_device: output});
}
async function saveConfig() {
  if (busy || lastStatus.active) { toast("Stop Santa before changing settings."); return; }
  const parseDevice = (id) => $(id).value === "" ? null : Number.parseInt($(id).value, 10);
  try {
    config = await post("/api/config", {
      input_device: parseDevice("input-device"), output_device: parseDevice("output-device"), language: "en",
      tts_provider: $("tts-provider").value, execution_mode: $("execution-mode").value,
      acknowledgements: $("acknowledgements").checked, welcome_message: $("welcome-message").checked, mock_tts: $("mock-tts").checked,
      input_gain: Number($("input-gain").value), minimum_audio_rms: Number($("minimum-audio-rms").value),
      vad_threshold: Number($("vad-threshold").value), vad_silence_ms: Number($("vad-silence-ms").value),
      vad_min_speech_ms: Number($("vad-min-speech-ms").value), vad_max_utterance_ms: Number($("vad-max-utterance-ms").value),
      playback_tail_seconds: Number($("playback-tail-seconds").value), inactivity_timeout_seconds: Number($("inactivity-timeout-seconds").value),
    });
    $("config-feedback").textContent = "Saved · applies to the next activation.";
    $("mode-pill").textContent = `${config.execution_mode} · ${config.tts_provider}`;
    $("mock-pill").classList.toggle("hidden", !config.mock_tts);
    await refreshResources();
    return true;
  } catch (error) { $("config-feedback").textContent = error.message; toast(error.message); return false; }
}
async function refreshStatus() {
  try {
    const status = await api("/api/status"); updateState(status);
  } catch (error) {
    $("topbar-status").textContent = "Dashboard connection lost";
    $("session-error").textContent = error.message;
  }
}
function enterFocusMode() {
  document.body.classList.add("focus-mode");
  const target = $("main-content"); target.classList.add("focus-target");
  if (target.requestFullscreen) target.requestFullscreen().catch(() => {});
  $("focus-toggle").setAttribute("aria-label", "Exit conversation focus mode");
  $("focus-toggle").title = "Exit focus mode";
}
function exitFocusMode() {
  document.body.classList.remove("focus-mode"); $("main-content").classList.remove("focus-target");
  $("focus-toggle").setAttribute("aria-label", "Enter conversation focus mode"); $("focus-toggle").title = "Focus mode";
  if (document.fullscreenElement && document.exitFullscreen) document.exitFullscreen().catch(() => {});
}

document.querySelectorAll("[data-view-link]").forEach((link) => link.addEventListener("click", () => setView(link.dataset.viewLink)));
document.querySelectorAll("[data-go-view]").forEach((link) => link.addEventListener("click", () => { location.hash = `#${link.dataset.goView}`; }));
window.addEventListener("hashchange", routeFromHash);
window.addEventListener("keydown", (event) => { if (event.key === "Escape" && document.body.classList.contains("focus-mode")) exitFocusMode(); });
document.addEventListener("fullscreenchange", () => { if (!document.fullscreenElement) exitFocusMode(); });

$("activate").addEventListener("click", async () => {
  setBusy(true); $("state-text").textContent = "INITIALIZING"; $("state-message").textContent = stateMessages.INITIALIZING;
  try { await post("/api/start"); toast("Starting Santa · ready appears after backend confirmation."); }
  catch (error) { $("session-error").textContent = error.message; $("diagnostic-error").textContent = error.message; toast(error.message); }
  finally { setBusy(false); await refreshStatus(); }
});
$("stop").addEventListener("click", async () => {
  setBusy(true);
  try { await post("/api/stop"); toast("Stop requested · Santa will confirm cleanup."); }
  catch (error) { $("session-error").textContent = error.message; toast(error.message); }
  finally { setBusy(false); await refreshStatus(); }
});
$("reset").addEventListener("click", async () => {
  if (!window.confirm("Reset this visitor conversation? The in-memory transcript and conversation history will be cleared.")) return;
  try { await post("/api/reset"); clearSessionContent(); toast("Conversation reset. No visitor history carries into the next turn."); }
  catch (error) { toast(error.message); }
});
$("focus-toggle").addEventListener("click", () => document.body.classList.contains("focus-mode") ? exitFocusMode() : enterFocusMode());
$("refresh-devices").addEventListener("click", async () => {
  try { await refreshDevices({saveRecommendation: false}); $("audio-feedback").textContent = "Device list refreshed from the current Windows audio catalog."; }
  catch (error) { $("audio-feedback").textContent = `Could not refresh devices: ${error.message}`; }
});
$("test-mic").addEventListener("click", async () => {
  $("audio-feedback").textContent = "Speak now · a short level sample is processed in memory and discarded.";
  updateMicLevel(0, 0, 99);
  try {
    const device = $("input-device").value === "" ? null : Number($("input-device").value);
    const result = await post("/api/test/microphone", {device});
    updateMicLevel(result.rms, result.peak, 0);
    $("audio-feedback").textContent = `Captured ${result.duration_seconds} s · raw RMS ${Number(result.raw_rms).toFixed(5)} → after gain ${Number(result.rms).toFixed(5)} · peak ${Number(result.peak).toFixed(4)} · clipping ${Number(result.clipping_percent).toFixed(3)}% · per-channel RMS ${(result.channel_rms || []).map((level) => Number(level).toFixed(5)).join(" / ") || "mono"} · mono retention ${Number(result.mono_retention).toFixed(2)} · ${Number(result.samples).toLocaleString()} samples · ${result.source_rate} Hz/${result.source_channels} ch → mono float32 16 kHz, gain ${Number(result.gain).toFixed(2)}×, no normalization · not saved. Confirm audible/environmental pickup yourself.`;
  } catch (error) { $("audio-feedback").textContent = `Microphone test failed: ${error.message}`; }
});
$("test-speaker").addEventListener("click", async () => {
  $("audio-feedback").textContent = "Playing the cached WAV through the selected output · no TTS request.";
  try {
    const device = $("output-device").value === "" ? null : Number($("output-device").value);
    const result = await post("/api/test/speaker", {device});
    $("audio-feedback").textContent = result.played ? `Submitted cached ${result.file} (${result.duration_seconds} s). Confirm sound physically.` : result.message;
  } catch (error) { $("audio-feedback").textContent = `Speaker test failed: ${error.message}`; }
});
for (const id of settingIds) $(id).addEventListener("change", saveConfig);

async function runMicrophoneCalibration(stage) {
  const selected = $("input-device").value === "" ? null : Number($("input-device").value);
  const target = stage === "noise" ? "calibration-noise-result" : "calibration-speech-result";
  $(target).textContent = stage === "noise"
    ? "Measuring background · please remain silent for four seconds…"
    : "Measuring speech · speak normally for four seconds…";
  $("apply-calibration").disabled = true;
  $("calibrate-noise").disabled = true;
  $("calibrate-speech").disabled = true;
  microphoneRecommendation = null;
  try {
    if (config.input_device !== selected && !(await saveConfig()))
      throw new Error("Save the selected microphone before calibration and try again.");
    const result = await post("/api/calibrate/microphone", {stage, device: selected});
    const m = result.measurement;
    const channels = (m.channel_rms || []).map((level, index) => `ch${index + 1} RMS ${Number(level).toFixed(5)}`).join(" / ");
    $(target).textContent = `${stage === "noise" ? "Background" : "Speech"} · ${m.device_name}: raw RMS ${Number(m.raw_rms).toFixed(5)}, after gain ${Number(m.rms_after_gain).toFixed(5)}, peak ${Number(m.peak_after_gain).toFixed(4)}, clipping ${Number(m.clipping_percent).toFixed(3)}%, ${channels ? `${channels} · mono retention ${Number(m.mono_retention).toFixed(2)} · ` : ""}${Number(m.sample_count).toLocaleString()} samples · ${m.source_rate} Hz source/${m.source_channels} channel(s) → mono float32 at 16 kHz · not saved.`;
    const recommendation = result.recommendation;
    if (recommendation) {
      const warnings = recommendation.warnings.length ? ` Warnings: ${recommendation.warnings.join(" ")}` : " No calibration warnings.";
      $("calibration-recommendation").textContent = `Speech/noise separation ${recommendation.speech_to_noise_db.toFixed(1)} dB. Suggested gain ${recommendation.input_gain.toFixed(2)}× and minimum RMS ${recommendation.minimum_audio_rms.toFixed(5)}.${warnings}`;
      if (recommendation.apply_allowed) {
        microphoneRecommendation = recommendation;
        $("apply-calibration").disabled = false;
      }
    } else {
      $("calibration-recommendation").textContent = "Now complete the other measurement using the same microphone and position.";
    }
  } catch (error) { $(target).textContent = `Calibration failed: ${error.message}`; }
  finally {
    $("calibrate-noise").disabled = lastStatus.active;
    $("calibrate-speech").disabled = lastStatus.active;
    if (!microphoneRecommendation?.apply_allowed) $("apply-calibration").disabled = true;
  }
}
$("calibrate-noise").addEventListener("click", () => runMicrophoneCalibration("noise"));
$("calibrate-speech").addEventListener("click", () => runMicrophoneCalibration("speech"));
$("apply-calibration").addEventListener("click", async () => {
  if (!microphoneRecommendation?.apply_allowed) return;
  const values = {input_gain: microphoneRecommendation.input_gain,
    minimum_audio_rms: microphoneRecommendation.minimum_audio_rms};
  if (!window.confirm(`Apply measured microphone settings? Gain ${values.input_gain.toFixed(2)}×, minimum RMS ${values.minimum_audio_rms.toFixed(5)}. Santa must be stopped; settings are not saved until you confirm.`)) return;
  try {
    config = await post("/api/calibrate/apply", values);
    $("input-gain").value = String(config.input_gain);
    $("minimum-audio-rms").value = String(config.minimum_audio_rms);
    $("config-feedback").textContent = "Measured microphone settings applied · they take effect after Santa is restarted.";
    $("apply-calibration").disabled = true;
    microphoneRecommendation = null;
  } catch (error) { $("calibration-recommendation").textContent = error.message; }
});

async function boot() {
  routeFromHash();
  try {
    config = await api("/api/config");
    $("tts-provider").value = config.tts_provider; $("execution-mode").value = config.execution_mode;
    $("acknowledgements").checked = config.acknowledgements; $("welcome-message").checked = config.welcome_message; $("mock-tts").checked = config.mock_tts;
    for (const [id, key] of [["input-gain", "input_gain"], ["minimum-audio-rms", "minimum_audio_rms"], ["vad-threshold", "vad_threshold"],
      ["vad-silence-ms", "vad_silence_ms"], ["vad-min-speech-ms", "vad_min_speech_ms"], ["vad-max-utterance-ms", "vad_max_utterance_ms"],
      ["playback-tail-seconds", "playback_tail_seconds"], ["inactivity-timeout-seconds", "inactivity_timeout_seconds"]]) $(id).value = config[key];
    $("mode-pill").textContent = `${config.execution_mode} · ${config.tts_provider}`;
    $("mock-pill").classList.toggle("hidden", !config.mock_tts);
    await refreshDevices();
  } catch (error) { toast(`Dashboard configuration unavailable: ${error.message}`); }
  await Promise.all([refreshStatus(), refreshHistory(), refreshEvents(), refreshResources(), refreshBudget()]);
  setInterval(() => { refreshStatus(); refreshEvents(); }, 1700);
  setInterval(refreshResources, 15000);
  setInterval(refreshBudget, 30000);
}
boot();
