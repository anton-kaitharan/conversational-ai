"use client";

import { useCallback, useEffect, useState } from "react";
import { Mic, Snowflake, Square, RotateCcw, Settings2, Activity, MessageCircle } from "lucide-react";
import { BudgetPanel } from "../components/BudgetPanel";
import type { LiveBudget } from "../lib/budgets";

type Entry = { role: string; text: string };
type Status = { state: string; generation: number; rms: number; turns: number; history: Entry[];
  metrics: { total?: number; capture_end_to_handoff?: number | null } | null; error: string; mock: boolean;
  budget?: LiveBudget };
type Device = { id: number; name: string; host_api: string };
type Config = { input_device: number | null; output_device: number | null; gain: number };
type ProviderStatus = { credentials_present_in_process: { groq: boolean; fish: boolean };
  allowed_configuration: boolean; note: string };
type Diagnostics = { process_peak_mib: number | null; provider_status: string };
const initial: Status = { state: "CONNECTING", generation: 0, rms: 0, turns: 0, history: [], metrics: null, error: "", mock: true };
const api = "http://127.0.0.1:8766";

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
  const [config, setConfig] = useState<Config>({ input_device: null, output_device: null, gain: 1 });
  const [providers, setProviders] = useState<ProviderStatus | null>(null);
  const [diagnostics, setDiagnostics] = useState<Diagnostics | null>(null);
  const [tab, setTab] = useState<"conversation" | "setup" | "diagnostics">("conversation");
  const [eventMode, setEventMode] = useState(false);
  const [busy, setBusy] = useState(false);
  const active = !["STOPPED", "ERROR", "CONNECTING"].includes(status.state);
  const refresh = useCallback(async () => { try { setDevices(await request("/api/devices")); } catch { setError("Could not enumerate audio devices."); } }, []);
  useEffect(() => {
    let stopped = false; let timer: ReturnType<typeof setTimeout> | undefined; let socket: WebSocket;
    function connect() {
      socket = new WebSocket("ws://127.0.0.1:8766/api/events");
      socket.onopen = () => setConnected(true);
      socket.onmessage = event => { try { setStatus(JSON.parse(event.data) as Status); } catch { setError("Invalid status update."); } };
      socket.onclose = () => { setConnected(false); if (!stopped) timer = setTimeout(connect, 1500); };
      socket.onerror = () => socket.close();
    }
    connect(); void refresh();
    void request<{ audio: Config; live_configuration: ProviderStatus }>("/api/config").then(data => {
      setConfig(data.audio); setProviders(data.live_configuration);
    }).catch(() => setError("Could not load backend configuration."));
    void request<Diagnostics>("/api/diagnostics").then(setDiagnostics).catch(() => {});
    return () => { stopped = true; if (timer) clearTimeout(timer); socket.close(); };
  }, [refresh]);
  async function action(path: string, body: unknown = {}) {
    setBusy(true); setError("");
    try { await request(path, body); } catch (e) { setError(e instanceof Error ? e.message : "Operation failed"); }
    finally { setBusy(false); }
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
        <p className="subtitle">A friendly conversation, one moment at a time.</p><span className="mock">MOCK MODE · NO CLOUD REQUESTS</span></div>
        <div className="status-orb" aria-live="polite"><span className="orb"><Snowflake size={38}/></span><strong>{status.state.replaceAll("_", " ")}</strong><small>Current state</small></div></section>
      <section className="content-grid"><div className="card conversation"><div className="card-heading"><div><p className="eyebrow">LIVE SESSION</p><h2>Conversation</h2></div><span className="pill">{status.turns} turns</span></div>
        <div className="messages" aria-live="polite">{status.history.length === 0 ? <div className="empty"><MessageCircle size={28}/><p>Your conversation will appear here.</p><small>Start a session, then record a message.</small></div> : status.history.map((item, index) => <div key={index} className={`message ${item.role}`}><small>{item.role === "visitor" ? "VISITOR" : "OLAF"}</small><p>{item.text}</p></div>)}</div>
        <div className="controls">{!active ? <button className="primary" disabled={!connected || busy} onClick={() => action("/api/start")}><Snowflake size={18}/> Activate Olaf</button> : <button className="primary" disabled={!connected || busy || !["LISTENING", "CAPTURING"].includes(status.state)} onClick={() => action("/api/capture")}><Mic size={18}/> {status.state === "CAPTURING" ? "Finish recording" : "Start recording"}</button>}
          <button disabled={!active || busy} onClick={() => action("/api/reset")}><RotateCcw size={17}/> Reset</button><button disabled={!active || busy} onClick={() => action("/api/stop")}><Square size={15}/> Stop</button></div></div>
        <aside><div className="card"><p className="eyebrow">MICROPHONE</p><h3>Input level</h3><div className="meter" role="meter" aria-label="Microphone input level" aria-valuemin={0} aria-valuemax={1} aria-valuenow={Math.min(1, status.rms * 10)}><span style={{ width: `${Math.min(100, status.rms * 1000)}%` }}/></div><small>{active ? `RMS ${status.rms.toFixed(4)}` : "Available when active"}</small></div>
          <div className="card"><p className="eyebrow">SESSION</p><h3>Ready when you are</h3><p>Manual recording is enabled. The microphone pauses while a response is processed.</p><div className="divider"/><small>Audio and conversation remain in memory.</small></div></aside></section></>}
      {!eventMode && tab === "setup" && <section className="card settings"><p className="eyebrow">AUDIO SETUP</p><h1>Find your sound.</h1><p>Choose the devices connected to this computer.</p>
        <label>Microphone<select value={config.input_device ?? ""} disabled={active} onChange={e => setConfig({ ...config, input_device: e.target.value === "" ? null : Number(e.target.value) })}><option value="">System default</option>{devices.inputs.map(d => <option key={d.id} value={d.id}>{d.name} · {d.host_api}</option>)}</select></label>
        <label>Speaker<select value={config.output_device ?? ""} disabled={active} onChange={e => setConfig({ ...config, output_device: e.target.value === "" ? null : Number(e.target.value) })}><option value="">System default</option>{devices.outputs.map(d => <option key={d.id} value={d.id}>{d.name} · {d.host_api}</option>)}</select></label>
        <label>Microphone gain <input type="number" min="0.1" max="4" step="0.1" disabled={active} value={config.gain} onChange={e => setConfig({ ...config, gain: Number(e.target.value) })}/></label>
        <div className="controls"><button onClick={refresh}>Refresh devices</button><button className="primary" disabled={active || busy} onClick={() => action("/api/config", config)}>Save settings</button></div></section>}
      {!eventMode && tab === "diagnostics" && <section className="card settings"><p className="eyebrow">SYSTEM DIAGNOSTICS</p><h1>Behind the conversation.</h1><div className="data-row"><span>Backend connection</span><strong>{connected ? "Connected" : "Disconnected"}</strong></div><div className="data-row"><span>Providers</span><strong>{diagnostics?.provider_status ?? "Not available"}</strong></div><div className="data-row"><span>Credential presence</span><strong>{providers ? `Groq: ${providers.credentials_present_in_process.groq ? "set" : "not set"} · Fish: ${providers.credentials_present_in_process.fish ? "set" : "not set"}` : "Not available"}</strong></div><div className="data-row"><span>Capture</span><strong>Manual</strong></div><div className="data-row"><span>Playback</span><strong>Buffered · mocked</strong></div><div className="data-row"><span>Backend peak memory</span><strong>{diagnostics?.process_peak_mib != null ? `${diagnostics.process_peak_mib.toFixed(1)} MiB` : "Not measured"}</strong></div><div className="data-row"><span>Turn duration</span><strong>{status.metrics?.total !== undefined ? `${status.metrics.total.toFixed(2)} s` : "Not measured"}</strong></div><BudgetPanel budget={status.budget ?? null}/><p>{providers?.note ?? "Live provider readiness has not been verified."}</p></section>}
      {(error || status.error) && <div className="alert" role="alert">{error || status.error}</div>}
    </main><footer>LOCAL CONTROL <span>·</span> MOCK PROVIDERS <span>·</span> NO CREDITS USED</footer></div>;
}
