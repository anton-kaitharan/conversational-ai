"use client";

import { useCallback, useEffect, useState } from "react";
import { Mic, Snowflake, Square, RotateCcw, Settings2, Activity, MessageCircle } from "lucide-react";
import { BudgetPanel } from "../components/BudgetPanel";
import type { LiveBudget } from "../lib/budgets";

type Entry = { role: string; text: string };
type EngineCapabilities = { sequential: { available: boolean }; speculative_streaming: { available: boolean; experimental_mock_streaming_enabled: boolean; reason: string | null }; external_provider_execution_available: boolean; external_provider_execution_enabled: boolean };
type MockAllowance = { scope: string; provider: string; max_requests: number; used_requests: number; remaining_requests: number; max_input: number; used_input: number; remaining_input: number; max_output: number; used_output: number; remaining_output: number };
type Status = { state: string; generation: number; rms: number; turns: number; history: Entry[];
  metrics: { total?: number; capture_end_to_handoff?: number | null; stt_api?: number | null; llm_api?: number | null; tts_api?: number | null } | null; error: string; mock: boolean;
  capture_id?: string | null; capture_phase?: "idle" | "starting" | "capturing" | "finishing";
  capture_diagnostics?: { rms: number; raw_rms: number | null; peak: number; clipping_percent: number; dropped_frames: number; dropped_blocks?: number; duration_ms: number; rejection_reason?: string | null } | null;
  budget?: LiveBudget; mock_budget?: { mode: string; tracking: boolean; allowances: Partial<Record<"stt" | "llm" | "tts", MockAllowance>>; error?: string };
  engine?: "sequential" | "speculative_streaming"; engine_options?: string[]; engine_capabilities?: EngineCapabilities;
  physical_audio_mock?: boolean; physical_playback?: boolean; physical_playback_count?: number;
  physical_playback_status?: string; physical_playback_duration_seconds?: number | null;
  physical_playback_handoff_seconds?: number | null; physical_playback_underruns?: number;
  physical_playback_peak?: number | null; physical_playback_clipping_percent?: number | null;
  physical_playback_cleanup?: string | null;
  streaming_connection?: string; interim_transcript?: string | null; authoritative_transcript?: string | null;
  draft_status?: string; committed?: boolean; playback_status?: string; speculation?: Record<string, number | null>;
  provider_attempts?: { stt?: number; llm?: number; tts?: number }; pcm_buffer_bytes?: number; pcm_peak_buffer_bytes?: number;
  pcm_transport?: { status: string; accepted_bytes?: number; handed_bytes?: number; max_bytes?: number; elapsed_ms?: number } | null;
  capture_mode?: "manual" | "automatic" | "cloud_wake_mock"; inactivity_timeout_seconds?: number; mock_wake_available?: boolean;
  cloud_wake_mock_available?: boolean;
  wake_diagnostics?: { attempts: number; accepted: number; rejected: number; audio_ms: number;
    connection_ms: number; remaining_attempts: number; failure: string | null;
    rejection_reasons: Record<string, number>; allowance?: { max_requests?: number; used_requests?: number;
      remaining_requests?: number; max_input?: number; used_input?: number; remaining_input?: number;
      error?: string; status?: string } | null };
  handsfree_completed_turns?: number; handsfree_wake_count?: number;
  remaining_protected_capacity?: Record<string, Record<string, number>>; resource_cleanup?: string; stream_error?: string | null };
type Device = { id: number; name: string; host_api: string };
type Config = { input_device: number | null; output_device: number | null; gain: number; cached_playback: boolean; mode: "mock" | "live"; engine: "sequential" | "speculative_streaming"; capture_mode: "manual" | "automatic" | "cloud_wake_mock" };
type ProviderStatus = { credentials_present_in_process: { groq: boolean; fish: boolean };
  allowed_configuration: boolean; note: string };
type Diagnostics = { process_peak_mib: number | null; provider_status: string };
type AudioCheck = { state: string; kind?: string; raw_rms?: number; rms?: number; peak?: number;
  clipping_percent?: number; dropped_frames?: number; source_rate?: number; channels?: number;
  separation_db?: number; recommended_gain?: number; recommended_rms?: number; error?: string;
  audio?: { peak?: number; clipping_percent?: number; underruns?: number; duration_seconds?: number } };
const initial: Status = { state: "CONNECTING", generation: 0, rms: 0, turns: 0, history: [], metrics: null, error: "", mock: true };
const api = typeof window !== "undefined" && !["3000", "3001"].includes(window.location.port)
  ? window.location.origin
  : `http://${typeof window === "undefined" ? "127.0.0.1" : window.location.hostname}:8766`;
const eventsUrl = api.replace(/^http/, "ws") + "/api/events";
const initialConfig: Config = { input_device: null, output_device: null, gain: 1, cached_playback: false, mode: "mock", engine: "sequential", capture_mode: "manual" };

function displayMetric(value: number | null | undefined, digits = 0) {
  return value === null || value === undefined || !Number.isFinite(value) ? "Unavailable" : value.toFixed(digits);
}

async function request<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(api + path, body === undefined ? { cache: "no-store" } :
    { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!response.ok) { const error = await response.json().catch(() => ({})); throw new Error(error.detail || "Request failed"); }
  return response.json() as Promise<T>;
}

export default function Home() {
  const [status, setStatus] = useState<Status>(initial);
  const [connected, setConnected] = useState(false);
  const [error, setError] = useState("");
  const [devices, setDevices] = useState<{ inputs: Device[]; outputs: Device[] }>({ inputs: [], outputs: [] });
  const [config, setConfig] = useState<Config>(initialConfig);
  const [engineCapabilities, setEngineCapabilities] = useState<EngineCapabilities | null>(null);
  const [liveAvailable, setLiveAvailable] = useState(false);
  const [providers, setProviders] = useState<ProviderStatus | null>(null);
  const [diagnostics, setDiagnostics] = useState<Diagnostics | null>(null);
  const [check, setCheck] = useState<AudioCheck>({state: "idle"});
  const [tab, setTab] = useState<"conversation" | "setup" | "diagnostics">("conversation");
  const [eventMode, setEventMode] = useState(false);
  const [busy, setBusy] = useState(false);
  const active = !["STOPPED", "ERROR", "CONNECTING"].includes(status.state);
  const canChangeEngine = connected && status.state === "STOPPED" && status.resource_cleanup === "released" && !busy;
  const capabilities = status.engine_capabilities ?? engineCapabilities;
  const checking = ["starting", "recording", "playing"].includes(check.state);
  const refresh = useCallback(async () => { try { setDevices(await request("/api/devices")); } catch { setError("Could not enumerate audio devices."); } }, []);
  useEffect(() => {
    let stopped = false; let timer: ReturnType<typeof setTimeout> | undefined; let socket: WebSocket;
    function connect() {
      socket = new WebSocket(eventsUrl);
      socket.onopen = () => setConnected(true);
      socket.onmessage = event => { try { setStatus(JSON.parse(event.data) as Status); } catch { setError("Invalid status update."); } };
      socket.onclose = () => { setConnected(false); if (!stopped) timer = setTimeout(connect, 1500); };
      socket.onerror = () => socket.close();
    }
    connect(); void refresh();
    void request<{ audio: Config; live_configuration: ProviderStatus; live_enabled: boolean; engine_capabilities: EngineCapabilities }>("/api/config").then(data => {
      setConfig(data.audio); setProviders(data.live_configuration); setLiveAvailable(data.live_enabled);
      setEngineCapabilities(data.engine_capabilities);
    }).catch(() => setError("Could not load backend configuration."));
    void request<Diagnostics>("/api/diagnostics").then(setDiagnostics).catch(() => {});
    return () => { stopped = true; if (timer) clearTimeout(timer); socket.close(); };
  }, [refresh]);
  useEffect(() => {
    if (!checking) return;
    const timer = setInterval(() => { void request<AudioCheck>("/api/audio-check").then(setCheck).catch(() => setError("Audio check status unavailable.")); }, 500);
    return () => clearInterval(timer);
  }, [checking]);
  async function runCheck(kind: string) {
    setError("");
    try { await request(`/api/audio-check/${kind}`, {}); setCheck({state:"starting", kind}); }
    catch (e) { setError(e instanceof Error ? e.message : "Audio check failed"); }
  }
  async function action(path: string, body: unknown = {}) {
    setBusy(true); setError("");
    try { await request(path, body); } catch (e) { setError(e instanceof Error ? e.message : "Operation failed"); }
    finally { setBusy(false); }
  }
  async function selectEngine(engine: "sequential" | "speculative_streaming") {
    if (!canChangeEngine) return;
    setBusy(true); setError("");
    try {
      const saved = await request<Config>("/api/config", { engine });
      setConfig(current => ({ ...current, ...saved }));
    } catch (e) { setError(e instanceof Error ? e.message : "Engine selection failed"); }
    finally { setBusy(false); }
  }
  async function selectCaptureMode(capture_mode: Config["capture_mode"]) {
    if (active || busy) return;
    setBusy(true); setError("");
    try {
      const saved = await request<Config>("/api/config", { capture_mode,
        ...(capture_mode !== "manual" ? { engine: "speculative_streaming", mode: "mock" } : {}) });
      setConfig(current => ({ ...current, ...saved }));
    } catch (e) { setError(e instanceof Error ? e.message : "Capture mode selection failed"); }
    finally { setBusy(false); }
  }
  async function simulateWake(phrase: "Hi Olaf" | "Hey Olaf") {
    await action("/api/mock/wake", { phrase });
  }
  async function captureAction() {
    const start = status.state === "LISTENING";
    const body = start ? { action: "start", generation: status.generation } :
      { action: "finish", generation: status.generation, capture_id: status.capture_id };
    await action("/api/capture", body);
  }
  async function toggleEventMode() {
    if (eventMode) {
      if (document.fullscreenElement) await document.exitFullscreen().catch(() => {});
      setEventMode(false);
      setError("");
    } else {
      setEventMode(true);
      if (document.documentElement.requestFullscreen) {
        await document.documentElement.requestFullscreen().catch(() => setError("Fullscreen is unavailable; event layout is still active."));
      } else setError("Fullscreen is unavailable; event layout is still active.");
    }
  }
  return <div className={eventMode ? "shell event" : "shell"}>
    <header><div className="brand"><span className="brand-icon"><Snowflake size={23}/></span><span><strong>Olaf</strong><small>CONTROL CENTER</small></span></div>
      <div className="header-right"><span className={connected ? "connection online" : "connection"}><i/> {connected ? "Connected" : "Disconnected"}</span>
        <button className="ghost" onClick={toggleEventMode}>{eventMode ? "Exit event mode" : "Event mode"}</button></div></header>
    {!eventMode && <nav aria-label="Dashboard sections"><button className={tab === "conversation" ? "selected" : ""} onClick={() => setTab("conversation")}><MessageCircle size={16}/> Conversation</button>
      <button className={tab === "setup" ? "selected" : ""} onClick={() => setTab("setup")}><Settings2 size={16}/> Audio setup</button>
      <button className={tab === "diagnostics" ? "selected" : ""} onClick={() => setTab("diagnostics")}><Activity size={16}/> Diagnostics</button></nav>}
    <main>{(tab === "conversation" || eventMode) && <>
      <section className="hero"><div><p className="eyebrow">YOUR CONVERSATION COMPANION</p><h1>Let’s make a little magic.</h1>
        <p className="subtitle">A friendly conversation, one moment at a time.</p><span className="mock">{status.mock ? "MOCK MODE · NO CLOUD REQUESTS" : "LIVE MODE · AUDIO AND RESPONSES SENT TO PROVIDERS"}</span></div>
        <div className="status-orb" aria-live="polite"><span className="orb"><Snowflake size={38}/></span><strong>{status.state.replaceAll("_", " ")}</strong><small>Current state</small></div></section>
      <section className="content-grid"><div className="card conversation"><div className="card-heading"><div><p className="eyebrow">LIVE SESSION</p><h2>Conversation</h2></div><span className="pill">{status.turns} turns</span></div>
        <div className="engine-picker"><label htmlFor="conversation-engine">Conversation engine</label><select id="conversation-engine" value={config.engine} disabled={!canChangeEngine} onChange={event => void selectEngine(event.target.value as Config["engine"])}>
          <option value="sequential">Sequential</option><option value="speculative_streaming" disabled={!capabilities?.speculative_streaming.available}>Speculative streaming (experimental mock)</option></select>
          <small>{config.engine === "speculative_streaming" ? "Experimental synthetic session · fake providers · no external provider execution." : capabilities?.speculative_streaming.available ? "Sequential is the default. The experimental mock engine is available from this explicitly enabled launcher." : capabilities?.speculative_streaming.reason ?? "Streaming availability is being checked with the backend."}</small>
          {!canChangeEngine && <small>Engine changes require backend-confirmed STOPPED state and released resources.</small>}
        </div>
        <div className="messages" aria-live="polite">{status.history.length === 0 ? <div className="empty"><MessageCircle size={28}/><p>Your conversation will appear here.</p><small>{config.capture_mode === "automatic" ? "Activate Olaf, then simulate a wake phrase." : config.capture_mode === "cloud_wake_mock" ? "Activate the offline wake fixture; no cloud provider is contacted." : "Start a session, then record a message."}</small></div> : status.history.map((item, index) => <div key={index} className={`message ${item.role}`}><small>{item.role === "visitor" ? "VISITOR" : "OLAF"}</small><p>{item.text}</p></div>)}</div>
        {config.engine === "speculative_streaming" && <section className="stream-card" aria-live="polite"><div className="card-heading"><strong>Experimental streaming · mock only</strong><span className="pill">{status.streaming_connection ?? "Unavailable"}</span></div>
          <div className="stream-grid"><div><small>Microphone capture</small><strong>{status.capture_phase ?? "Unavailable"}</strong></div><div><small>Draft preparation</small><strong>{status.draft_status ?? "Unavailable"}</strong></div><div><small>Commitment</small><strong>{status.committed === undefined ? "Unavailable" : status.committed ? "Committed" : "Provisional"}</strong></div><div><small>Playback</small><strong>{status.playback_status ?? "Unavailable"}</strong></div></div>
          {status.interim_transcript && <p><b>Provisional transcript:</b> {status.interim_transcript}</p>}{status.authoritative_transcript && <p><b>Authoritative transcript:</b> {status.authoritative_transcript}</p>}
          <small>{status.physical_audio_mock ? "Physical microphone capture is active; transcripts and replies are deterministic mock results. Cached sample playback uses the selected physical speaker only after authoritative commitment." : "Only backend-committed turns appear above. This mock fixture uses synthetic audio and deterministic transcripts; it does not recognize visitor speech."}</small></section>}
        {config.capture_mode === "automatic" && <section className="stream-card" aria-live="polite"><strong>Hands-free · simulated wake only</strong><p>{status.state === "WAITING_FOR_WAKE_WORD" ? "Waiting for a locally simulated wake event. No audio is sent to a provider." : status.state === "LISTENING" ? "Conversation is active; follow-up mock turns continue without recording buttons." : `Hands-free state: ${status.state.replaceAll("_", " ")}`}</p><p>Mock turns {status.handsfree_completed_turns ?? 0} · inactivity reset {status.inactivity_timeout_seconds ?? 30} seconds · wake events {status.handsfree_wake_count ?? 0}</p></section>}
        {config.capture_mode === "cloud_wake_mock" && <section className="stream-card wake-card" aria-live="polite">
          <div className="card-heading"><strong>Wake detection · offline mock only</strong><span className="pill">{status.state.replaceAll("_", " ")}</span></div>
          <p>Candidate speech is sent only to a local loopback STT fixture in this mode; no microphone audio is sent to Deepgram, Groq, or Fish Audio. Fixture transcripts are synthetic and do not recognize your speech.</p>
          <p className="privacy-notice"><strong>Future live privacy notice:</strong> if live wake transcription is separately authorized later, candidate speech may be transmitted to Deepgram before “Hi Olaf” or “Hey Olaf” is confirmed. Do not use live wake detection at a public event until the privacy review and explicit operator authorization are complete.</p>
          <div className="stream-grid"><div><small>Wake stage</small><strong>{status.state.replaceAll("_", " ")}</strong></div><div><small>Attempts · accepted · rejected</small><strong>{status.wake_diagnostics?.attempts ?? 0} · {status.wake_diagnostics?.accepted ?? 0} · {status.wake_diagnostics?.rejected ?? 0}</strong></div><div><small>Candidate audio to local fixture</small><strong>{status.wake_diagnostics?.audio_ms ?? 0} ms</strong></div><div><small>Loopback connection time</small><strong>{status.wake_diagnostics?.connection_ms ?? 0} ms</strong></div></div>
          <p>Rejection counts: {Object.keys(status.wake_diagnostics?.rejection_reasons ?? {}).length ? Object.entries(status.wake_diagnostics?.rejection_reasons ?? {}).map(([reason, count]) => `${reason.replaceAll("_", " ")}: ${count}`).join(" · ") : "None"}.</p>
          <p>Offline wake allowance: {status.wake_diagnostics?.allowance?.used_requests === undefined ? "Unavailable" : `${status.wake_diagnostics.allowance.used_requests} / ${status.wake_diagnostics.allowance.max_requests} requests · ${status.wake_diagnostics.allowance.remaining_requests} remaining · ${status.wake_diagnostics.allowance.used_input} / ${status.wake_diagnostics.allowance.max_input} reserved audio-ms units · ${status.wake_diagnostics.allowance.remaining_input} remaining`}.</p>
          {status.wake_diagnostics?.failure && <p role="status">Wake status: {status.wake_diagnostics.failure.replaceAll("_", " ")}</p>}
          <small>Stop ends wake detection. To disable it for later sessions, stop first, then choose Manual capture in Audio setup.</small>
        </section>}
        <div className="controls">{!active ? <button className="primary" disabled={!connected || busy} onClick={() => action("/api/start")}><Snowflake size={18}/> Activate Olaf</button> : config.capture_mode === "automatic" ? <>{status.state === "WAITING_FOR_WAKE_WORD" && status.mock_wake_available && <><button className="primary" disabled={!connected || busy} onClick={() => void simulateWake("Hi Olaf")}><Mic size={18}/> Simulate “Hi Olaf”</button><button disabled={!connected || busy} onClick={() => void simulateWake("Hey Olaf")}>Simulate “Hey Olaf”</button></>}</> : config.capture_mode === "cloud_wake_mock" ? <small>Wake listener is controlled by session activation and Stop.</small> : <button className="primary" disabled={!connected || busy || !["LISTENING", "CAPTURING"].includes(status.state) || status.capture_phase === "starting" || status.capture_phase === "finishing" || (status.state === "CAPTURING" && !status.capture_id)} onClick={captureAction}><Mic size={18}/> {status.capture_phase === "starting" ? "Starting recording…" : status.capture_phase === "finishing" ? "Finishing recording…" : status.state === "CAPTURING" ? "Finish recording" : "Start recording"}</button>}
          <button disabled={!active || busy} onClick={() => action("/api/reset")}><RotateCcw size={17}/> Reset</button><button disabled={!active || busy} onClick={() => action("/api/stop")}><Square size={15}/> Stop</button></div></div>
        <aside><div className="card"><p className="eyebrow">MICROPHONE</p><h3>Input level</h3><div className="meter" role="meter" aria-label="Microphone input level" aria-valuemin={0} aria-valuemax={1} aria-valuenow={Math.min(1, status.rms * 10)}><span style={{ width: `${Math.min(100, status.rms * 1000)}%` }}/></div><small>{active ? `RMS ${status.rms.toFixed(4)}` : "Available when active"}</small></div>
          <div className="card"><p className="eyebrow">SESSION</p><h3>Ready when you are</h3><p>{config.capture_mode === "automatic" ? "Automatic capture uses a simulated wake and mock transcripts. No cloud providers are contacted." : status.physical_audio_mock ? "Physical microphone and cached speaker are connected. Transcript and reply are deterministic mock data; no cloud providers are contacted." : status.mock ? "Manual recording is enabled. Mock transcripts do not recognize your words." : "Manual recording is enabled. Audio is sent to Groq and validated response text to Fish Audio."}</p>{status.capture_diagnostics && <p>Last capture: {status.capture_diagnostics.duration_ms} ms · raw RMS {status.capture_diagnostics.raw_rms?.toFixed(5)} · RMS {status.capture_diagnostics.rms.toFixed(5)} · peak {status.capture_diagnostics.peak.toFixed(4)} · clipping {status.capture_diagnostics.clipping_percent.toFixed(2)}% · dropped frames {status.capture_diagnostics.dropped_frames} / blocks {status.capture_diagnostics.dropped_blocks ?? 0}{status.capture_diagnostics.rejection_reason && ` · rejected: ${status.capture_diagnostics.rejection_reason}`}</p>}<div className="divider"/><small>Audio and conversation remain in memory.</small></div></aside></section></>}
      {!eventMode && tab === "setup" && <section className="card settings"><p className="eyebrow">AUDIO SETUP</p><h1>Find your sound.</h1><p>Choose the devices connected to this computer.</p>
        <label>Microphone<select value={config.input_device ?? ""} disabled={active} onChange={e => setConfig({ ...config, input_device: e.target.value === "" ? null : Number(e.target.value) })}><option value="">System default</option>{devices.inputs.map(d => <option key={d.id} value={d.id}>{d.name} · {d.host_api}</option>)}</select></label>
        <label>Speaker<select value={config.output_device ?? ""} disabled={active} onChange={e => setConfig({ ...config, output_device: e.target.value === "" ? null : Number(e.target.value) })}><option value="">System default</option>{devices.outputs.map(d => <option key={d.id} value={d.id}>{d.name} · {d.host_api}</option>)}</select></label>
        <label>Microphone gain <input type="number" min="0.1" max="4" step="0.1" disabled={active} value={config.gain} onChange={e => setConfig({ ...config, gain: Number(e.target.value) })}/></label>
        <label>Conversation mode<select disabled={active || busy} value={config.capture_mode} onChange={e => void selectCaptureMode(e.target.value as Config["capture_mode"])}><option value="manual">Manual capture · diagnostic fallback</option><option value="automatic" disabled={!status.mock_wake_available || config.mode !== "mock"}>Hands-free · simulated wake only</option><option value="cloud_wake_mock" disabled={!status.cloud_wake_mock_available || config.mode !== "mock"}>Wake transcription · offline mock fixture</option></select></label>
        {config.capture_mode === "automatic" && <p role="note">Wake is simulated. The mock launcher uses scripted speech or the explicitly selected physical microphone. No real “Hi Olaf” detector is installed.</p>}
        {config.capture_mode === "cloud_wake_mock" && <div className="stream-card"><strong>Offline-only wake path</strong><p>Speech candidates are processed by an accounted loopback fixture only. No external provider execution is available in this server. If live Deepgram wake transcription is separately authorized in a future phase, candidate audio would be transmitted before wake confirmation; privacy review and explicit authorization are required first.</p><p>Enable or disable this mode here while stopped. Stop also ends the current wake-detection session.</p></div>}
        <label>Provider mode<select disabled={active || !liveAvailable} value={config.mode} onChange={e => {
          const mode = e.target.value as "mock" | "live";
          if (mode === "live" && !window.confirm("Live mode sends microphone audio to Groq and validated response text to Fish Audio. Continue?")) return;
          setConfig({...config, mode});
        }}><option value="mock">Mock only</option><option value="live">Live providers</option></select></label>
        <label><span><input type="checkbox" disabled={active || checking || config.mode === "live"} checked={config.mode === "mock" && config.cached_playback} onChange={e => setConfig({...config, cached_playback: e.target.checked})} style={{width:"auto"}}/> Play the cached voice sample after each mock turn</span></label>
        <div className="controls"><button onClick={refresh}>Refresh devices</button><button className="primary" disabled={active || busy || checking} onClick={() => action("/api/config", config)}>Save settings</button></div>
        <div className="divider"/><h2>Local audio checks</h2><p>Save your selected devices first. Measure five seconds of silence, then five seconds of normal speech. Wait for “Recording” before speaking. No audio is saved or sent online.</p>
        <div className="controls"><button disabled={active || checking} onClick={() => runCheck("noise")}>Measure silence</button><button disabled={active || checking} onClick={() => runCheck("speech")}>Measure speech</button><button disabled={active || checking} onClick={() => runCheck("speaker")}>Play cached sample</button></div>
        <div aria-live="polite"><p>{check.state === "recording" ? `Recording ${check.kind}: ${check.kind === "noise" ? "remain silent" : "speak normally"} now.` : check.state === "playing" ? "Playing cached sample now." : `Audio check: ${check.state}`}</p>
        {check.error && <p role="alert">{check.error}</p>}
        {check.rms !== undefined && <p>Raw RMS {check.raw_rms?.toFixed(5)} · RMS after gain {check.rms.toFixed(5)} · peak {check.peak?.toFixed(4)} · clipping {check.clipping_percent?.toFixed(2)}% · dropped frames {check.dropped_frames} · source {check.source_rate} Hz / {check.channels} channels</p>}
        {check.kind === "speech" && check.raw_rms !== undefined && check.raw_rms < .001 && <p role="alert">Speech is very weak. Check microphone selection and placement.</p>}
        {check.clipping_percent !== undefined && check.clipping_percent > 0 && <p role="alert">Clipping detected. Reduce gain or move away from the microphone.</p>}
        {check.separation_db !== undefined && check.separation_db < 10 && <p role="alert">Speech is close to the background level. Reduce noise or move closer to the microphone.</p>}
        {check.dropped_frames !== undefined && check.dropped_frames > 0 && <p role="alert">Audio frames were dropped; repeat the measurement.</p>}
        {check.separation_db !== undefined && <><p>Speech-to-noise separation {check.separation_db.toFixed(1)} dB · recommended gain {check.recommended_gain?.toFixed(2)} · suggested RMS {check.recommended_rms?.toFixed(5)}. Review before applying; RMS threshold is not changed.</p><button onClick={() => setConfig({...config, gain: Math.round((check.recommended_gain ?? 1)*10)/10})}>Use recommended gain in form</button></>}
        {check.audio && <p>Output peak {check.audio.peak?.toFixed(4)} · clipping {check.audio.clipping_percent?.toFixed(2)}% · underruns {check.audio.underruns} · duration {check.audio.duration_seconds?.toFixed(2)} s</p>}</div></section>}
      {!eventMode && tab === "diagnostics" && <section className="card settings diagnostics"><p className="eyebrow">SYSTEM DIAGNOSTICS</p><h1>Behind the conversation.</h1>
        <div className="data-row"><span>Backend connection</span><strong>{connected ? "Connected" : "Disconnected"}</strong></div>
        <div className="data-row"><span>Conversation engine</span><strong>{status.engine ?? config.engine}</strong></div>
        <div className="data-row"><span>Sequential engine</span><strong>{capabilities?.sequential.available ? "Available" : "Unavailable"}</strong></div>
        <div className="data-row"><span>Speculative streaming</span><strong>{capabilities?.speculative_streaming.available ? "Available · experimental" : "Unavailable"}</strong></div>
        <div className="data-row"><span>Experimental mock streaming enabled</span><strong>{capabilities ? capabilities.speculative_streaming.experimental_mock_streaming_enabled ? "Yes" : "No" : "Unavailable"}</strong></div>
        <div className="data-row"><span>External provider execution</span><strong>{capabilities ? capabilities.external_provider_execution_enabled ? "Enabled by backend" : "Disabled" : "Unavailable"}</strong></div>
        <div className="data-row"><span>Provider configuration</span><strong>{diagnostics?.provider_status ?? "Not available"}</strong></div>
        <div className="data-row"><span>Credential presence only</span><strong>{providers ? `Groq: ${providers.credentials_present_in_process.groq ? "set" : "not set"} · Fish: ${providers.credentials_present_in_process.fish ? "set" : "not set"}` : "Not available"}</strong></div>
        <div className="data-row"><span>Capture / playback</span><strong>{config.capture_mode === "automatic" ? "Hands-free mock" : "Manual"} · buffered · {status.physical_audio_mock ? "physical mock audio" : "synthetic/mock audio"}</strong></div>
        <div className="data-row"><span>Backend peak memory</span><strong>{diagnostics?.process_peak_mib != null ? `${diagnostics.process_peak_mib.toFixed(1)} MiB` : "Not measured"}</strong></div>
        <div className="data-row"><span>Turn duration</span><strong>{status.metrics?.total !== undefined ? `${status.metrics.total.toFixed(2)} s` : "Not measured"}</strong></div>
        {config.engine === "speculative_streaming" && <><h2>Streaming diagnostics · mock measurements</h2>
          <div className="data-row"><span>Connection / microphone</span><strong>{status.streaming_connection ?? "Unavailable"} · {status.capture_phase ?? "Unavailable"} · {status.physical_audio_mock ? "physical input" : "synthetic input"}</strong></div>
          <div className="data-row"><span>Eager / authoritative EOT events</span><strong>{displayMetric(status.speculation?.eager_end_of_turn_events)} / {displayMetric(status.speculation?.authoritative_end_of_turn_events)}</strong></div>
          <div className="data-row"><span>Speculation hits / misses</span><strong>{displayMetric(status.speculation?.speculation_hits)} / {displayMetric(status.speculation?.speculation_misses)}</strong></div>
          <div className="data-row"><span>Speculation hit rate</span><strong>{status.speculation && ((status.speculation.speculation_hits ?? 0) + (status.speculation.speculation_misses ?? 0)) > 0 ? `${((((status.speculation.speculation_hits ?? 0) / ((status.speculation.speculation_hits ?? 0) + (status.speculation.speculation_misses ?? 0))) * 100).toFixed(1))}%` : "Unavailable"}</strong></div>
          <div className="data-row"><span>Cancelled drafts</span><strong>{displayMetric(status.speculation?.cancelled_drafts)}</strong></div>
          <div className="data-row"><span>LLM / TTS attempts</span><strong>{displayMetric(status.provider_attempts?.llm)} / {displayMetric(status.provider_attempts?.tts)}</strong></div>
          <div className="data-row"><span>PCM accepted / handed bytes</span><strong>{displayMetric(status.pcm_transport?.accepted_bytes)} / {displayMetric(status.pcm_transport?.handed_bytes)}</strong></div>
          <div className="data-row"><span>PCM buffered current / peak</span><strong>{displayMetric(status.pcm_buffer_bytes)} / {displayMetric(status.pcm_peak_buffer_bytes)} bytes</strong></div>
          <div className="data-row"><span>EOT to playback handoff</span><strong>{status.speculation?.eot_to_playback_handoff_ms == null ? "Unavailable" : `${displayMetric(status.speculation.eot_to_playback_handoff_ms, 3)} ms · mock timing`}</strong></div>
          <div className="data-row"><span>Draft / commitment / playback</span><strong>{status.draft_status ?? "Unavailable"} / {status.committed === undefined ? "Unavailable" : status.committed ? "committed" : "provisional"} / {status.playback_status ?? "Unavailable"}</strong></div>
          {status.physical_audio_mock && <><div className="data-row"><span>Physical cached playback</span><strong>{status.physical_playback_status ?? "idle"} · {displayMetric(status.physical_playback_count)} handoff(s)</strong></div>
            <div className="data-row"><span>Output format / duration</span><strong>44.1 kHz mono · {status.physical_playback_duration_seconds == null ? "Not played" : `${displayMetric(status.physical_playback_duration_seconds, 2)} s`}</strong></div>
            <div className="data-row"><span>Handoff / underruns / clipping</span><strong>{status.physical_playback_handoff_seconds == null ? "Unavailable" : `${displayMetric(status.physical_playback_handoff_seconds * 1000, 1)} ms`} · {displayMetric(status.physical_playback_underruns)} · {status.physical_playback_clipping_percent == null ? "Unavailable" : `${displayMetric(status.physical_playback_clipping_percent, 3)}%`}</strong></div>
            <div className="data-row"><span>Playback cleanup / peak</span><strong>{status.physical_playback_cleanup ?? "Unavailable"} · {status.physical_playback_peak == null ? "Unavailable" : displayMetric(status.physical_playback_peak, 4)}</strong></div></>}
          <div className="data-row"><span>Transport cleanup</span><strong>{status.resource_cleanup ?? "Unavailable"} · stream {status.pcm_transport?.status ?? "Unavailable"}</strong></div>
          <div className="data-row"><span>Final protected capacity</span><strong>{status.remaining_protected_capacity ? `LLM ${status.remaining_protected_capacity.llm?.protected_requests ?? "unavailable"} req / TTS ${status.remaining_protected_capacity.tts?.protected_requests ?? "unavailable"} req held` : "Unavailable"}</strong></div>
          {status.stream_error && <p role="alert">Sanitized stream error: {status.stream_error}</p>}
          <p>Mock fixture measurements are synthetic and do not represent conversational latency, audible playback, or provider billing.</p>
          <h2>Remaining mock allowances</h2>{status.mock_budget?.error && <p role="alert">{status.mock_budget.error}</p>}
          {status.mock_budget?.tracking ? Object.entries(status.mock_budget.allowances).map(([name, allowance]) => allowance && <div key={name}><div className="data-row"><span>{name.toUpperCase()} mock requests</span><strong>{allowance.used_requests} / {allowance.max_requests} · {allowance.remaining_requests} remaining</strong></div><div className="data-row"><span>{name.toUpperCase()} input / output units</span><strong>{allowance.used_input} / {allowance.max_input} · {allowance.used_output} / {allowance.max_output}</strong></div></div>) : <p>Mock allowance measurements are unavailable.</p>}</>}
        <BudgetPanel budget={status.budget ?? null} providerExecutionObserved={!status.mock && status.metrics?.stt_api !== undefined && status.metrics?.llm_api !== undefined && status.metrics?.tts_api !== undefined}/>
        <p>{providers?.note ?? "Configuration presence only; provider access and billing have not been checked."}</p></section>}
      {(error || status.error) && <div className="alert" role="alert">{error || status.error}</div>}
    </main><footer>LOCAL CONTROL <span>·</span> {status.mock ? "MOCK PROVIDERS · NO CREDITS USED" : "LIVE PROVIDERS · APPLICATION ALLOWANCES APPLY"}</footer></div>;
}
