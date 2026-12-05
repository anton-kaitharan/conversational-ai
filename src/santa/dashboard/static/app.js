"use strict";
const $ = (id) => document.getElementById(id);
const stateMessages = {
  STOPPED: "Waiting for activation", INITIALIZING: "Checking models and starting workers",
  LISTENING: "Listening for a visitor", SPEECH_DETECTED: "Visitor speech detected",
  TRANSCRIBING: "Understanding the visitor", THINKING: "Santa is thinking",
  SYNTHESIZING: "Preparing Santa’s voice", SPEAKING: "Santa is speaking",
  RECOVERING: "Recovering the voice pipeline", STOPPING: "Releasing model resources", ERROR: "Activation or runtime error",
};
let config = {};
let busy = false;
let toastTimer;
let hasResourceSnapshot = false;
function toast(message) {
  const node = $("toast"); node.textContent = message; node.classList.add("show");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => node.classList.remove("show"), 3500);
}
async function api(path, options = {}) {
  const response = await fetch(path, {cache: "no-store", ...options,
    headers: {"Content-Type": "application/json", ...(options.headers || {})}});
  const value = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(value.error || `Request failed (${response.status})`);
  return value;
}
const post = (path, body = {}) => api(path, {method: "POST", body: JSON.stringify(body)});
function setBusy(value) {
  busy = value;
  for (const id of ["activate", "stop", "reset", "input-device", "output-device", "tts-provider", "execution-mode", "acknowledgements", "welcome-message", "mock-tts", "input-gain", "minimum-audio-rms", "vad-threshold", "vad-silence-ms", "vad-min-speech-ms", "vad-max-utterance-ms", "playback-tail-seconds", "inactivity-timeout-seconds"])
    $(id).disabled = value;
}
function updateState(status) {
  const state = status.state || "STOPPED";
  $("state-text").textContent = state;
  $("state-message").textContent = stateMessages[state] || "Santa status updated";
  $("state-visual").dataset.state = state;
  $("session-duration").textContent = `${String(Math.floor((status.session_seconds || 0) / 60)).padStart(2,"0")}:${String(Math.floor((status.session_seconds || 0) % 60)).padStart(2,"0")}`;
  $("turn-count").textContent = String(status.turns || 0);
  $("activate").disabled = busy || status.active || state === "INITIALIZING" || state === "STOPPING";
  $("stop").disabled = busy || !status.active;
  $("reset").disabled = busy || !status.active;
  for (const id of ["input-device", "output-device", "tts-provider", "execution-mode", "acknowledgements", "welcome-message", "mock-tts", "input-gain", "minimum-audio-rms", "vad-threshold", "vad-silence-ms", "vad-min-speech-ms", "vad-max-utterance-ms", "playback-tail-seconds", "inactivity-timeout-seconds"])
    $(id).disabled = busy || status.active;
  $("visitor-text").textContent = status.visitor_transcript || "Visitor transcript will appear here when a turn is processed.";
  $("visitor-text").classList.toggle("empty-copy", !status.visitor_transcript);
  $("santa-text").textContent = status.santa_response || "Santa’s validated response will appear here.";
  $("santa-text").classList.toggle("empty-copy", !status.santa_response);
  $("turn-latency").textContent = status.turn_latency_seconds == null ? "—" : `${Number(status.turn_latency_seconds).toFixed(2)} s`;
  $("conversation-provider").textContent = status.provider ? `TTS · ${status.provider}` : "";
  $("conversation-status").textContent = status.active ? stateMessages[state] : "No active conversation";
  $("conversation-dot").style.background = status.active ? "#82ce91" : "#65736a";
  $("session-error").textContent = status.error || "";
}
function pct(value, total) { return total > 0 ? Math.max(0, Math.min(100, value / total * 100)) : 0; }
async function refreshResources() {
  try {
    const r = await api("/api/resources");
    if (r.ram) {
      $("ram-value").textContent = `${r.ram.available_gib.toFixed(2)} GiB`;
      $("ram-detail").textContent = `Available of ${r.ram.total_gib.toFixed(2)} GiB`;
      $("ram-bar").style.width = `${pct(r.ram.total_gib-r.ram.available_gib,r.ram.total_gib)}%`;
    }
    $("cpu-value").textContent = r.cpu_percent == null ? "Unavailable" : `${r.cpu_percent.toFixed(1)}%`;
    $("cpu-bar").style.width = `${r.cpu_percent || 0}%`;
    if (r.gpu.available) {
      $("vram-value").textContent = `${r.gpu.used_mib} / ${r.gpu.total_mib} MiB`;
      $("gpu-name").textContent = r.gpu.name;
      $("vram-bar").style.width = `${pct(r.gpu.used_mib,r.gpu.total_mib)}%`;
    } else { $("vram-value").textContent = "Unavailable"; $("gpu-name").textContent = "NVIDIA telemetry unavailable"; }
    if (r.storage.free_gib != null) {
      $("storage-value").textContent = `${r.storage.free_gib.toFixed(1)} GiB free`;
      $("storage-detail").textContent = `${r.storage.path} · ${r.storage.total_gib.toFixed(1)} GiB total`;
      $("storage-bar").style.width = `${pct(r.storage.total_gib-r.storage.free_gib,r.storage.total_gib)}%`;
    }
    const pre = r.preflight;
    const resourceOkay = config.execution_mode === "performance" ? pre.performance_ok : pre.sequential_ok;
    const selectedOkay = resourceOkay && r.qwen_model_available;
    const reason = !resourceOkay
      ? (config.execution_mode === "performance" ? pre.performance_reason : pre.sequential_reason)
      : 'Local Ollama does not list the configured Qwen model. Start Ollama and verify the model before activation.';
    $("preflight-banner").className = `preflight-banner ${selectedOkay ? "" : "fail"}`;
    $("preflight-title").textContent = selectedOkay ? "Activation preflight available" : "Activation preflight blocked";
    $("preflight-text").textContent = selectedOkay
      ? 'RAM/VRAM gates and local Qwen model metadata pass. Activation rechecks selected audio devices and TTS allowance.'
      : reason;
    $("preflight-mark").textContent = selectedOkay ? "✓" : "!";
    $("ollama-residency").textContent = r.ollama_residency || "No residency data";
    $("backend-memory").textContent = r.dashboard_process_working_set_mib == null
      ? "Unavailable" : `${r.dashboard_process_working_set_mib.toFixed(1)} MiB`;
    $("resource-updated").textContent = `Updated ${new Date().toLocaleTimeString()}`;
    hasResourceSnapshot = true;
  } catch (e) {
    $("resource-updated").textContent = hasResourceSnapshot
      ? "Refresh failed · showing last snapshot" : "Resource check unavailable · retrying";
    $("preflight-banner").classList.add("warn");
    $("preflight-title").textContent = "Resource status could not be refreshed";
    $("preflight-text").textContent = hasResourceSnapshot
      ? "The activation endpoint repeats all resource checks before starting models."
      : e.message;
  }
}
async function refreshBudget() {
  try {
    const b = await api("/api/budget");
    if (b.error) throw new Error(b.error);
    const current = b.current || {};
    const historical = b.historical || {};
    const currentLabel = current.status === "active" ? "Additional allowance active"
      : current.status === "exhausted" ? "Latest additional allowance exhausted"
      : "Historical allowance exhausted · no additional allowance approved";
    $("budget-state").textContent = b.exhausted ? currentLabel : "Application test allowance available";
    $("budget-note").textContent = `${b.source} · separate from provider account quota; no automatic renewal.`;
    $("budget-requests").textContent = `${b.requests_consumed} / ${b.authorized_requests}`;
    $("budget-characters").textContent = `${b.characters_consumed} / ${b.authorized_characters}`;
    $("request-bar").style.width = `${pct(b.requests_consumed,b.authorized_requests)}%`;
    $("character-bar").style.width = `${pct(b.characters_consumed,b.authorized_characters)}%`;
    $("budget-remaining").textContent = b.exhausted ? "None" : `${b.remaining_requests} requests · ${b.remaining_characters} characters`;
    $("budget-current").textContent = `Historical ${historical.consumed_requests ?? "?"}/${historical.authorized_requests ?? "?"} requests, ${historical.consumed_characters ?? "?"}/${historical.authorized_characters ?? "?"} chars · Current ${current.status || "unknown"}: ${current.consumed_requests ?? 0}/${current.authorized_requests ?? 0} requests, ${current.consumed_characters ?? 0}/${current.authorized_characters ?? 0} chars`;
  } catch (e) { $("budget-state").textContent = "Remote TTS blocked"; $("budget-note").textContent = e.message; }
}
function populate(select, list, current, label) {
  const items = [`<option value="">Recommended ${label}</option>`];
  for (const device of list || []) {
    const rates = Array.isArray(device.supported_sample_rates) && device.supported_sample_rates.length
      ? ` · ${device.supported_sample_rates.map((rate) => `${rate/1000}k`).join("/")}` : "";
    const name = `${device.name} · ${device.host_api || "audio"}${rates}`;
    items.push(`<option value="${device.id}">${escapeOption(name)}</option>`);
  }
  select.innerHTML = items.join("");
  select.value = current == null ? "" : String(current);
}
function escapeOption(value) { const node = document.createElement("span"); node.textContent = value; return node.innerHTML; }
async function refreshDevices() {
  const result = await api("/api/devices");
  const input = config.input_device ?? result.recommended_input ?? null;
  const output = config.output_device ?? result.recommended_output ?? null;
  populate($("input-device"), result.inputs, input, "microphone");
  populate($("output-device"), result.outputs, output, "speaker");
  if (config.input_device == null && config.output_device == null && (input != null || output != null))
    config = await post("/api/config", {input_device: input, output_device: output});
}
async function saveConfig() {
  if (busy) return;
  const parseDevice = (id) => $(id).value === "" ? null : Number.parseInt($(id).value,10);
  try {
    config = await post("/api/config", {input_device: parseDevice("input-device"), output_device: parseDevice("output-device"),
      language: "en", tts_provider: $("tts-provider").value, execution_mode: $("execution-mode").value,
      acknowledgements: $("acknowledgements").checked, welcome_message: $("welcome-message").checked,
      mock_tts: $("mock-tts").checked,
      input_gain: Number($("input-gain").value), minimum_audio_rms: Number($("minimum-audio-rms").value),
      vad_threshold: Number($("vad-threshold").value), vad_silence_ms: Number($("vad-silence-ms").value),
      vad_min_speech_ms: Number($("vad-min-speech-ms").value), vad_max_utterance_ms: Number($("vad-max-utterance-ms").value),
      playback_tail_seconds: Number($("playback-tail-seconds").value),
      inactivity_timeout_seconds: Number($("inactivity-timeout-seconds").value)});
    $("config-feedback").textContent = "Configuration saved for the next activation.";
    refreshResources();
  } catch (e) { $("config-feedback").textContent = e.message; toast(e.message); }
}
async function refreshStatus() { try { updateState(await api("/api/status")); } catch (_) {} }
function actionError(nodeId, error) { $(nodeId).textContent = error.message; toast(error.message); }
$("activate").addEventListener("click", async () => {
  setBusy(true); $("state-text").textContent = "INITIALIZING"; $("state-message").textContent = stateMessages.INITIALIZING;
  try { await post("/api/start"); toast("Santa is initializing. Ready status appears after backend confirmation."); }
  catch (e) { $("session-error").textContent = e.message; toast(e.message); await refreshStatus(); }
  finally { setBusy(false); await refreshStatus(); }
});
$("stop").addEventListener("click", async () => { setBusy(true); try { const r=await post("/api/stop"); toast(r.state === "STOPPED" ? "Santa stopped and model cleanup completed." : "Santa stopped with a shutdown issue."); } catch(e){actionError("session-error",e);} finally{setBusy(false);refreshStatus();} });
$("reset").addEventListener("click", async () => { try { await post("/api/reset"); $("visitor-text").textContent="Visitor transcript will appear here when a turn is processed."; $("visitor-text").classList.add("empty-copy"); $("santa-text").textContent="Santa’s validated response will appear here."; $("santa-text").classList.add("empty-copy"); $("turn-count").textContent="0"; toast("Conversation memory cleared."); } catch(e){toast(e.message);} });
$("refresh-devices").addEventListener("click", async () => { try { await refreshDevices(); toast("Audio devices refreshed."); } catch(e){actionError("audio-feedback",e);} });
$("test-mic").addEventListener("click", async () => {
  $("audio-feedback").textContent="Speak now; capturing a short in-memory level sample…";
  $("mic-level").style.width="0";
  try { const device=$("input-device").value===""?null:Number($("input-device").value); const r=await post("/api/test/microphone",{device});
    $("mic-level").style.width=`${Math.min(100,Math.max(3,r.rms*1800))}%`; $("mic-level-text").textContent=`RMS ${r.rms} · peak ${r.peak}`;
    $("audio-feedback").textContent=`Captured ${r.duration_seconds}s · ${r.samples.toLocaleString()} samples · not saved.`;
  } catch(e){actionError("audio-feedback",e);} });
$("test-speaker").addEventListener("click", async () => {
  $("audio-feedback").textContent="Playing a cached WAV through the selected output…";
  try {const device=$("output-device").value===""?null:Number($("output-device").value); const r=await post("/api/test/speaker",{device}); $("audio-feedback").textContent=r.played?`Played cached ${r.file} (${r.duration_seconds}s).`:r.message;}
  catch(e){actionError("audio-feedback",e);} });
for (const id of ["input-device","output-device","tts-provider","execution-mode","acknowledgements","welcome-message","mock-tts", "input-gain", "minimum-audio-rms", "vad-threshold", "vad-silence-ms", "vad-min-speech-ms", "vad-max-utterance-ms", "playback-tail-seconds", "inactivity-timeout-seconds"])
  $(id).addEventListener("change", saveConfig);
async function boot() {
  try {
    config=await api("/api/config");
    $("tts-provider").value=config.tts_provider; $("execution-mode").value=config.execution_mode;
    $("acknowledgements").checked=config.acknowledgements; $("welcome-message").checked=config.welcome_message;
    $("mock-tts").checked=config.mock_tts;
    for (const [id,key] of [["input-gain","input_gain"],["minimum-audio-rms","minimum_audio_rms"],
      ["vad-threshold","vad_threshold"],["vad-silence-ms","vad_silence_ms"],
      ["vad-min-speech-ms","vad_min_speech_ms"],["vad-max-utterance-ms","vad_max_utterance_ms"],
      ["playback-tail-seconds","playback_tail_seconds"],["inactivity-timeout-seconds","inactivity_timeout_seconds"]])
      $(id).value=config[key];
    await refreshDevices(); $("config-feedback").textContent="Configuration ready · changes apply after saving.";
  } catch(e) { toast(`Dashboard initialization: ${e.message}`); }
  await Promise.all([refreshStatus(),refreshResources(),refreshBudget()]);
  setInterval(refreshStatus,2000); setInterval(refreshResources,15000); setInterval(refreshBudget,30000);
}
boot();
