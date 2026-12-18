# Olaf speculative voice architecture assessment

## Hands-free lifecycle mock boundary

The FastAPI controller has a separate mock-only automatic-capture mode. It
injects `MockWakeWordDetector` and `MockTurnSource`, which exercise the
existing `StreamingSessionBridge` and coordinator without creating a second
session manager. The detector only accepts an explicit simulated `Hi Olaf` or
`Hey Olaf`; it does not inspect microphone samples. The scripted source emits
bounded synthetic PCM and the local Flux fixture supplies deterministic EOT
events. Provider calls remain the existing durable mock-authorized Groq/Fish
transports. Only after authoritative commitment does the fake audio transport
receive one handoff. The dashboard exposes total `playback_handoffs`
separately from physical playback counters.

The controller defaults to manual capture and refuses automatic mode unless
the mock driver and mock streaming runtime are explicitly injected. The
`--handsfree-mock` launcher requires an explicit mock streaming launcher and
rejects live execution. The physical-mock launcher can use real audio devices
with cached playback while retaining simulated wake and provider responses.
Reset changes the generation and
re-arms wake mode; an integration test checks that another scripted turn
cannot start after reset. After ten scripted turns, inactivity clears
in-memory history and transcript diagnostics and returns to
`WAITING_FOR_WAKE_WORD` (30 seconds by default). Stop invalidates the generation and the existing controller/bridge
cleanup path releases resources. No user media or conversation text is
persisted.

The capture path uses the existing energy endpoint detector and bounded
pre-roll; the local Flux fixture emits EOT from those frames. Physical audio
is available in the mock launcher, but real wake detection, physical
hands-free acceptance, and live provider requests remain unverified. See
[`hands-free-conversation.md`](hands-free-conversation.md) for the wake-engine
assessment and production acceptance gaps. Real automatic mode must wait for a
licensed local wake adapter, captured-speech pre-roll, continuous stream
ownership, acoustic false/missed activation tests, physical half-duplex tests,
and separate live authorization.

## Phase 9.7.5 — concrete transport, loopback-only acceptance

This current checkpoint supersedes earlier 9.7.3 statements that no concrete
socket existed. `src/santa/speculation/websocket_transport.py` implements the
isolated Flux WebSocket boundary with the pinned `websockets==17.4` asyncio
client. The production sequential pipeline and dashboard do not call this
adapter.

The `DeepgramWebSocketTransport.connect()` method always refuses an unaccounted
connection. The accounted adapter atomically claims the persisted stream
reservation and receives a sealed one-use permit bound to the exact full URL,
session, generation, model, audio bytes/duration and lifetime. Only then does
the concrete transport consume that permit and attempt the handshake. Mock
capabilities can reach only literal IP loopback WebSocket endpoints; live
capabilities are issued only from already configured, explicitly enabled
`LiveLimits` and are restricted to `wss://api.deepgram.com/v2/listen`. The mock
transport has no default external endpoint. The live path was not executed.

Transport behavior is bounded: TLS certificate validation uses the platform
trust store, environment proxy discovery is disabled, redirects are rejected,
compression is disabled, WebSocket message/queue/write sizes are capped, and
handshake, read, write, operation and close deadlines are applied. There is no
retry or automatic reconnect. A close timeout aborts the local socket. A
cancelled write may already have handed bytes to the socket; local cancellation
cannot retract them or guarantee provider billing stops. Ledger reservation
remains consumed for failed or interrupted attempts. Numeric streaming
metadata distinguishes accepted bytes from locally handed bytes and is not
provider billing.

The pinned dependency was already present and locked: `websockets==17.4`,
Python 3.11, BSD-3-Clause, no additional runtime requirements; its
`py3-none-any` wheel is 212,900 bytes and Windows x64 wheel is 219,556 bytes.
It is pure Python and wheel metadata is platform-independent, but Raspberry Pi
OS/ARM64 behavior remains unverified on device. Upstream advisory
GHSA-6m5v-9gmr-5665 covers memory exhaustion from more than 4,096 fragmented
frames; 17.4 includes the fix. No install or lockfile change occurred.

Actual client acceptance used disposable SQLite ledgers and local loopback
WebSocket servers under the repository offline network guard. Tests covered
authorization headers with dummy values, binary PCM, Flux JSON events, timeout,
redirect rejection, blocked send/receive, cancellation, disconnect, duplicate
claim, scope separation and an integrated fake Groq/Fish result held behind the
authoritative commitment gate. Ten synthetic iterations measured median
transport construction **0.039 ms**, handshake **26.998 ms**, event receive and
adapter parsing **1.967 ms**, close **12.923 ms**, and cancellation-to-reader/
socket cleanup **12.540 ms**. Coordinator event delivery-to-dispatch median was
**0.094525 ms** across 20 events. CPU median was **0.203 ms** per synthetic
turn. `tracemalloc` peak was **364,782 bytes**, process peak working set since
start **35,540,992 bytes**, and PCM buffering high water **2,560 bytes**. These
are loopback results, not provider latency or audible onset.

The guarded suite passed **490 tests, 3 skipped**; the focused transport set
passed **59 tests**. The running dashboard was observed STOPPED/mock with
`live_enabled=false`, manual capture, buffered playback, input 2/output 4 and
gain 4.0; its API reports no attached allowances. No external provider call,
allowance creation, dependency install, model download or historical-ledger
write occurred. The historical Phase 9.6.3.1 incident remains unresolved.
This is offline transport acceptance only, not live release readiness.

The repository's Python socket guard is an opt-in test safeguard, not an OS
firewall: it guards Python socket connection APIs within the test process but
cannot constrain native networking or subprocesses that discard the guard's
environment. The current tests additionally use loopback fixtures and inspect
that external destinations are rejected before transport construction. It is
not a sandbox against arbitrary trusted-process Python code.

## Integrated offline acceptance (Phases 9.7.4.3B and 9.7.4.4)

The accounted Flux fixture and isolated coordinator now exercise real Groq and
Fish request builders through durable mock claims and injected fake responses.
For a ready exact-match draft, one LLM and one TTS claim precede one playback;
divergence after synthesis uses two of each, and divergence while the first
claimed LLM is running uses two LLM and one TTS. Unused final holds are
released on a hit; fallback converts protected slots. The actual serialized
request is charged, and insufficient capacity prevents submission. The
preflight bound accounts for JSON's 12-byte astral Unicode escape.

`telemetry` exposes numeric in-memory claimed submission sizes, completion
limits, reservation units, reported token usage, hit/miss, cancellation and
wasted-draft counts. `capacity_snapshot` reports
remaining and protected amounts from the mock ledger in one read transaction;
remaining includes protection. STT accepted and handed PCM byte counts remain
separately available in streaming session metadata. No telemetry is provider
billing. Draft usage maps currently grow for the lifetime of a coordinator;
bounded retention is a prerequisite for long-running production use.

Five synthetic iterations per mode measured median EOT-to-fake-handoff of
5.214 ms for a ready hit, 49.822 ms for divergence, and 51.986 ms without a
draft. Maximum observed handoff was 5.645, 50.560 and 53.055 ms, respectively.
The largest Python `tracemalloc` measurement was 1,022,903 bytes and the
largest private PCM buffer was 160 bytes. This is not process peak memory,
real provider latency, device handoff, or audible response latency. The ready
hit meets the synthetic 50 ms coordination target only.

One earlier regression unintentionally contacted Groq with a test-only key
and received HTTP 401 when a captured endpoint default bypassed a test's
loopback patch. The default was fixed. Later verification uses the opt-in
Python socket guard in `tests/offline_guard/README.md`; it is not an OS firewall
and cannot constrain native bypasses or subprocesses that remove its
environment. Live provider integration and the unresolved historical
live-turn incident remain outside offline acceptance.

**Status:** Phases 9.7.4.3B and 9.7.4.4 offline acceptance complete (475 passed, 3 skipped). This remains a fake-transport integration; production provider integration and live provider testing are not authorized.
**Reviewed:** 2026-12-17  
**Current interaction default:** explicit manual capture followed by the sequential cloud pipeline.  
**Live readiness:** blocked by the unresolved Phase 9.6.3.1 incident described in `PROJECT_PLAN.md` and `LIVE_READINESS_CHECKLIST.md`.

## Executive assessment

Speculation is technically feasible only after Olaf has a real streaming STT source that emits revisable interim hypotheses and an explicit final-turn event. The current Groq STT adapter accepts a complete PCM WAV upload and returns one final transcript. It cannot drive a speculative LLM while the visitor is still speaking. Re-uploading overlapping audio chunks to the file endpoint would create repeated requests, duplicate billing, inconsistent context, and new cancellation/accounting failure modes; it is not a recommended substitute.

The lowest-risk design is an isolated, opt-in orchestrator that starts at most one LLM draft from a provider-designated stable interim/utterance result. It may prepare a fully validated, bounded TTS audio buffer, but it must not play anything until the STT provider emits its final turn and normalized exact transcript matching succeeds. Any transcript divergence cancels and discards the draft and audio; the normal sequential path then handles the final transcript. Prefixes, confidence/stability values, or fuzzy similarity can decide whether to keep doing speculative work, but none can authorize playback.

This can reduce the *post-EOT* wait if the final audio buffer is ready before the final transcript arrives. It does not reduce total provider work. A draft miss can spend LLM tokens and TTS characters for audio that is discarded. The conventional sequential path remains the production default and fallback. Deepgram Flux is selected as the primary target only for future mocked protocol-adapter work; Azure stable Speech is the alternative. This does not authorize a live adapter, package installation, dashboard wiring, provider switch, allowance, or live call. Malayalam, Indian-English quality, account privacy and exact Raspberry Pi OS compatibility remain caveats.

## Current implementation and reusable pieces

Inspection of the current repository found the following relevant boundaries:

| Area | Existing implementation | Reuse and gap |
| --- | --- | --- |
| STT | `santa.stt.groq.GroqSTT` submits a complete WAV to Groq `/audio/transcriptions` and returns one final `Transcription`. | Keep for sequential/manual capture. Introduce a separate streaming STT protocol; do not change one-shot semantics to imitate streaming. |
| LLM | `santa.dialogue.groq.Session` sends a bounded in-memory history to Groq chat completions using SSE. It excludes reasoning, validates and normalizes the completed response, and only accepts a successful completed answer. | Wrap behind a draft-generation interface with an explicit draft ID and cancellation token. Do not append speculative user/assistant entries to canonical history. |
| Buffered TTS | `santa.tts.fish_audio` produces WAV after the entire validated text is known. | Safe fallback and default path; cannot overlap audio generation with speech capture. |
| Experimental streaming TTS | `santa.tts.fish_streaming` streams PCM for a supplied complete text into bounded playback buffering. | Can prepare/stream draft audio to a private bounded buffer, but its current method also plays. A separate buffer-only sink/contract would be required before speculative use. |
| Pipeline/session | `santa.audio.cloud_pipeline.CloudPipeline` sequences STT → LLM → TTS → playback. `CloudAudioSession` owns lifecycle states and generation checks. | Preserve sequential behavior. Add an independent coordinator rather than embedding speculative branches into this established path. |
| Dashboard | `santa.cloud_dashboard.controller` implements manual capture with explicit generation-bound start/finish and one-use capture IDs; REST/WebSocket state is operational and content is not persisted. | Reuse only after the incident gate. Speculative draft telemetry must be safe metadata, not transcript content. |
| Isolation/cancellation | STT and other network work use process isolation in relevant paths; session generation checks reject stale results. | Per-draft cancellation and cleanup need explicit ownership. Killing a client process does not prove provider-side processing or billing stopped. |
| Budgets | SQLite allowances, atomic reservation, payload-bound one-use capabilities and `BoundOpener` protect supported outbound requests. | Every speculative STT/LLM/TTS submission requires its own reservation. A cancelled or discarded attempt remains charged to the application allowance. |
| Safety | Complete LLM response validation, speech normalization, child-appropriate safeguards, no tools. | Validate the *complete* draft before TTS. Speculative text/audio remains private and cannot enter history or playback until commitment. |

The incident ledger records a transport claim as an authorized submission attempt, not proof that a provider accepted or completed work. Phase 9.6.3.1 cannot be declared fixed by this proposal, and no new live run should be enabled until that investigation has an approved resolution and fresh bounded authorization.

## Streaming STT feasibility

Provider documentation below was checked on 2026-12-17. Pricing, quotas, model availability, SDK support, and preview status can change and must be rechecked before selection. Account-specific limits are not inferred from public documentation.

| Provider | Interim and final semantics | Endpointing / cancellation | Pricing and limits (documented snapshot) | Python / Raspberry Pi ARM64 |
| --- | --- | --- | --- | --- |
| **Groq (current)** | The current Speech-to-Text documentation describes file transcription/translation, not an audio WebSocket with interim hypotheses. Current adapter is one-shot. | No streaming STT session to cancel. Existing process cancellation covers the client request path, not a provider-side billing guarantee. | `whisper-large-v3-turbo` is listed at $0.04/audio hour with a 10-second minimum billed length; current documented upload caps include 25 MB on Free and 100 MB on Dev. Account/model limits still apply. | Current implementation is standard-library HTTP and has no native model runtime; current hardware path is already used. No interim STT support is documented for this adapter. |
| **Deepgram** | WebSocket `/v1/listen`; interim results use `is_final=false`, stable segments use `is_final=true`, and `speech_final=true` marks detected utterance endpoint. `is_final` is segment stability, not necessarily turn completion. | Configurable pause endpointing; docs suggest 300–500 ms for mid-thought pauses, while the documented default is 10 ms. `Finalize` flushes processed audio; `CloseStream` closes the streaming lifecycle. A close is client session control, not a promise that already processed work is unbilled. | Pricing is model/plan dependent. Official pricing snapshot lists Nova-3 monolingual streaming at $0.29/audio hour Pay-as-you-go and Flux English at $0.39/audio hour; per-project concurrency and feature add-ons apply. | WebSocket Python integration is documented, but official end-to-end Raspberry Pi OS/ARM64 support was not established in this review. Treat as **unverified** pending a supported-wheel check and Pi test. |
| **AssemblyAI** | WebSocket streaming emits evolving turn transcripts, final turn (`end_of_turn`), and can expose a finalized `utterance` before the whole turn ends. Its docs explicitly describe this as useful for eager LLM inference. Replace interim text; do not append successive full-turn hypotheses. | Must explicitly send `Terminate`/disconnect; official guidance warns unclosed sessions can remain open and bill up to their session cap. Disconnect bounds the client session lifecycle but cannot be taken as proof that billing ceases at the instant local cancellation begins. | Current published prices: Realtime STT-3.7 $0.30/hour; Realtime-Agent $0.45/hour. Billing is based on WebSocket session duration, not only bytes/audio sent; explicit termination is important. Rate/concurrency details are plan-specific. | Python SDK and raw WebSocket examples are documented. A formal ARM64 compatibility guarantee was not found; Python dependency/wheel and Pi OS behavior remain **unverified**. |
| **Google Cloud Speech-to-Text** | Bidirectional gRPC `StreamingRecognize`; can return interim and final results. Interim `stability` is a volatility estimate, not correctness confidence. `isFinal=true` means a segment will not be revised; a final result is guaranteed after request stream half-close. | Client can half-close/cancel the gRPC stream; endpoint/speech events should be evaluated with exact API version. The client cancellation call is not a provider billing guarantee. | Quotas vary by project/API generation and can be adjusted; documented limits include request/message and streaming constraints. Current V2 standard price page lists $0.016/min for the first published tier; verify API version, region, recognition model, and applicable tier. | Python client uses gRPC and generated client libraries. Exact Windows and Raspberry Pi OS ARM64 wheel/runtime compatibility was not verified in this assessment; verify before dependency approval. |
| **Azure Speech** | Stable Speech-to-Text offers real-time transcription with intermediate recognition events and final recognized events. Python SDK supports single-shot and continuous recognition. | Continuous recognition can be stopped via SDK stop methods; cancellation events can also indicate direct cancellation or transport/protocol failure. Stop is not evidence that any provider-side billed work was reversed. | Quotas are tier/resource/region dependent; F0/S0 and concurrency values differ. Obtain current tenant-specific limits and pricing before choosing. | Official Python Speech SDK docs list Windows x64 and supported Linux x64/ARM64 distributions (including Debian 11/12); exact Raspberry Pi OS/Python wheel compatibility must still be checked. MAI-Transcribe-2-Streaming is documented as public preview without SLA and not recommended for production, so it is not the stable baseline. |

Official references: [Groq speech-to-text and limits](https://console.groq.com/docs/speech-to-text); [Deepgram interim results and endpointing](https://developers.deepgram.com/docs/understand-endpointing-interim-results), [Deepgram endpointing](https://developers.deepgram.com/docs/endpointing), [Deepgram streaming API](https://developers.deepgram.com/reference/speech-to-text/listen-streaming), and [Deepgram pricing](https://deepgram.com/pricing); [AssemblyAI streaming quickstart](https://www.assemblyai.com/docs/streaming/getting-started/transcribe-streaming-audio), [message sequence](https://www.assemblyai.com/docs/streaming/message-sequence), and [pricing](https://www.assemblyai.com/pricing); [Google request types and streaming semantics](https://docs.cloud.google.com/speech-to-text/docs/v1/speech-to-text-requests), [quotas](https://docs.cloud.google.com/speech-to-text/docs/v1/quotas), and [pricing](https://cloud.google.com/speech-to-text/pricing); [Azure real-time STT overview](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-to-text), [Python/platform requirements](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/quickstarts/setup-platform), [quotas](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-services-quotas-and-limits), and [preview streaming model status](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/mai-transcribe-2-streaming-realtime).

### Feasibility conclusion

1. **Groq remains the current provider for sequential mode**, but is not a documented source for live interim transcripts through the existing endpoint.
2. **Deepgram Flux is the recommended English-first prototype candidate.** It documents streaming interim/final turn events, configurable end-of-turn and eager-end-of-turn signals, cancellation/resume events, keyterm prompting, and English coverage. These features are unusually aligned with Olaf's speculative gate. The known tradeoffs are English-only Flux language choices (Malayalam is not listed), usage/default data-retention controls that must be explicitly reviewed, and unverified official Raspberry Pi ARM64 Python packaging.
3. **AssemblyAI Realtime-Agent is the runner-up for an English-first voice agent.** It documents full-turn transcript revisions, finalized utterance events for eager work, end-of-turn, keyterms, and a voice-agent model. It is billed while the WebSocket session is open, and the currently published 32-language list does not include Malayalam or a separate Indian-English locale. Opt-out/training and account plan requirements need review.
4. **Azure stable Speech SDK is the strongest documented language/platform alternative** if English India plus Malayalam and ARM64 become near-term requirements. It supports real-time partial/final recognition and phrase lists; Python supports Windows x64 and specified Linux ARM64 distributions. Regional SKU availability, costs, exact Raspberry Pi image compatibility, and end-of-turn configuration still need a pilot.
5. **Google Cloud STT and Amazon Transcribe are viable alternatives** with streaming, Indian English and Malayalam documented in supported language matrices. Google adds gRPC, cloud project/quota configuration and less voice-agent-specific turn signaling. AWS adds SigV4/event-stream or SDK plumbing and regional/feature-specific language caveats. AWS pricing may be attractive, but its docs say streamed content can be temporarily stored for service improvement; that policy needs review.

The next implementation phase should keep adapters pluggable and use simulated events only. Provider selection remains subject to operator review, security/account and privacy checks, ARM64 package validation, the unresolved 9.6.3.1 incident, and new bounded authorization before any live run.

## Pipeline variant comparison

| Variant | Expected latency behavior | Complexity and reliability | API consumption and cancellation | Memory / measurement status |
| --- | --- | --- | --- | --- |
| **A. Optimized sequential**: Groq file STT → Groq LLM → Fish PCM streaming TTS → speaker | Every stage begins after the prior stage. Fish PCM can begin playback while Fish is still returning audio, but cannot overlap with visitor speech. Existing measured one-turn buffered baseline was **6.328 s capture-end to audio handoff**. A separate one-turn Fish PCM experiment was **3.953 s capture-end to handoff**, with handoff before complete TTS download. These are single non-comparable turns, not a median or target acceptance. | Lowest change risk; current sequential state/session and budget logic already exists. Streaming TTS's current path writes to playback and is not a speculative private buffer. | One STT, one LLM, one TTS request per accepted turn. Existing STT/LLM cancellation and TTS stream stop behavior remain; provider-side work/billing is not guaranteed to stop. | Reuses the existing stack. Existing physical mock pipeline peak was **75.57 MiB sampled**; one Fish streaming live run's combined peak was explicitly unknown due to a child telemetry gap. No new variant A benchmark is implied here. |
| **B. Native streaming sequential**: streaming STT → final transcript → Groq LLM → Fish PCM streaming TTS → speaker | STT audio transmission and recognition occur during speaking; a final transcript should be available at/near EOT, so the post-EOT path starts directly with LLM. Likely lower post-EOT latency than one-shot upload, but stream setup, provider finalization, LLM, and TTS still occur sequentially after the final event. No Olaf end-to-end measurement exists. | Moderate change: adapter protocol, stream lifecycle, partial/final accumulation, session billing/timeout, explicit close, and reconnect behavior. No speculation means lower risk of answering an incomplete prompt. | One STT streaming session plus one LLM and one TTS request. The STT charge may depend on the entire connected session, including silence, not merely transmitted speech. Cancellation closes client resources, but does not assure provider billing reversal. | No local models; add one provider WebSocket/gRPC stream and buffers. Additional process/runtime memory is unmeasured. Prefer connect only for an explicit active session, with maximum session lifetime and watchdog. |
| **C. Speculative streaming**: streaming STT → eligible interim/eager event → one speculative LLM → full safety validation → private bounded TTS buffer → final transcript exact-match commit → speaker | Can overlap LLM and TTS with the end of user speech. The under-50-ms EOT-to-audio-handoff target applies only when a safe, fully buffered, exact-match draft is already ready. This is a synthetic coordination target, not measured real latency. Real EOT-to-audio depends on event timing and draft readiness; misses fall back to sequential final processing. | Highest complexity: explicit draft state, strict matching, one-use audio commit, cancellation, stale IDs, rollback, non-playable TTS sink, and concurrency races. Exact matching protects against changed wording but misses can be frequent; no production hit rate has been measured. | Normal hit: one streaming STT + one speculative LLM + one speculative TTS. Miss: those costs remain consumed and fallback can add another LLM and TTS; worst case up to two LLM and two TTS attempts per turn under the one-draft design. Need allowances sized for misses. Provider cancellation does not promise billing stops. | Bounded audio bytes are small, but worker/process overhead is not known. Existing base-pipeline memory is not a speculative benchmark. Requires measured 10+ turn stability and wasted-request metrics before any live use. |

**Recommendation:** first build and compare Variant B with deterministic streaming-STT fixtures; keep Variant A available. If latency remains unacceptable and transcript-final semantics prove reliable, test Variant C behind a disabled-by-default feature. Do not go directly to production speculation.

## Isolated contract module implemented in Phase 9.7.2

```text
src/santa/speculation/
  contracts.py       # STTStream, TranscriptEvent, LLMClient, TTSStream,
                     # AudioTransport, CancellationToken and state/draft values
  coordinator.py     # one-turn/one-draft coordinator, matcher, bounded buffer
  fakes.py           # deterministic event, LLM, TTS and audio fakes
tests/test_speculation_contracts.py
scripts/benchmark_speculation.py
```

The package remains isolated from `CloudPipeline`, the dashboard, and provider clients. `deepgram_flux.py` maps provider events and bounds PCM16 bytes; its transport is injected. The concrete transport and durable live-scope boundary are now documented in the Phase 9.7.5 section above. It has no physical device access, and it does not change the manual-capture sequential production path. The complete-response validator remains injected.

### Provider event mapping contract

The prototype normalizes provider events without inventing stability/confidence:

| Deepgram Flux event | Contract event | Coordinator behavior |
|---|---|---|
| `Connected` | `CONNECTED` | Provider connection acknowledgment; no transcript or draft work. |
| `StartOfTurn` | `SPEECH_STARTED` | Transcript-bearing speech cue; never starts LLM/TTS by itself. |
| Flux `Update` transcript | `INTERIM` or `REVISION` | Replace the current whole-turn hypothesis. Prefix growth is `INTERIM`; correction is `REVISION`. Flux provides no interim stability score in this mapping. |
| `EagerEndOfTurn` | `EAGER_END_OF_TURN` | Starts the single private draft. It is not authorization to play. |
| `TurnResumed` | `TURN_RESUMED` | Cancels draft tasks and clears private response/audio immediately; later authoritative EOT uses sequential fallback. |
| A provider-final segment, if exposed separately | `FINAL_SEGMENT` | Stores no authority to commit a whole turn. Flux `Update`/eager events must not be mislabeled as this. |
| `EndOfTurn` | `END_OF_TURN` | Authoritative whole-turn transcript; exact normalized match is required to release a completed buffer. |
| `Error` / malformed or unknown event / transport error | `ERROR` | Sanitized code only; fail closed and never commit draft audio. `Warning` increments numeric metadata and is not forwarded as transcript. |
| Receive EOF / socket close | `CLOSED` | Cancels any private draft and fails the incomplete turn; no fallback is run from a missing final transcript. |

`src/santa/speculation/deepgram_flux.py` implements this mapping over the injected transport. Loopback tests now exercise the concrete accounted WebSocket transport; provider `sequence_id` duplicates and stale `turn_index` values are ignored; the adapter assigns a local monotonic contract sequence and keeps the coordinator's random turn ID/session generation local. It does not infer provider confidence when absent, and deliberately leaves `stability=None`. The currently documented `end_of_turn_confidence` is passed as confidence only on EOT-related events. The coordinator treats an unexpected pre-EOT stream close as a terminal failure, cancelling the draft instead of leaving work alive. EOT arriving while a matching draft is synthesizing waits for that same draft; it does not launch a second one. A TurnResumed received first cancels the draft; subsequent final EOT uses separately reserved sequential fallback. Post-EOT events are ignored.

### Deepgram Flux protocol snapshot (official docs checked 2026-12-17)

- WSS handshake: `wss://api.deepgram.com/v2/listen`, HTTP GET upgraded to 101. Required query parameter is `model=flux-general-en`; raw audio uses `encoding=linear16&sample_rate=16000`. The configured test keyterm is `keyterm=Olaf` (plain string, repeated query parameters for multiple terms). Standard API-key auth is `Authorization: Token <API_KEY>`; temporary bearer tokens are also documented. No credential is retained in adapter diagnostics.
- Flux audio input is raw binary WebSocket messages. The docs strongly recommend 80 ms chunks; at 16 kHz mono PCM16 that is 2,560 bytes. The prototype accepts any non-empty even-length PCM16 blocks, preserves order and sends full 2,560-byte chunks, with a final partial block when explicitly finalized. This is protocol fixture handling, not microphone capture.
- Provider `Connected` identifies an active connection. `TurnInfo` contains `event`, `sequence_id`, `turn_index`, transcript, audio windows, words, and (for EOT decisions) `end_of_turn_confidence`; actual fields can vary by event. The adapter only relies on fields needed for mapping and does not save word timings or raw messages.
- Default Flux turn events documented by Deepgram are `Update`, `StartOfTurn`, `EndOfTurn`. `eager_eot_threshold` enables `EagerEndOfTurn` and `TurnResumed`. Deepgram states that the eager transcript exactly matches later EOT if no resume occurs. `Update` is a revised transcript, not a separately finalized segment. No numeric “stable transcript” contract is invented here.
- `eot_threshold` (0.5–1.0), `eager_eot_threshold` (0.3–0.9), and `eot_timeout_ms` (500–60,000) are documented. Eager defaults off. This prototype supports configured EOT parameters but does not choose production thresholds.
- Keyterm prompting is supported for Flux; use repeated `keyterm` parameters and plain terms, not weighted syntax. User-provided terms can appear in usage records; future live design must review `redact_usage=true` and provider account privacy controls.
- Flux `/v2/listen` does **not** accept the Nova `KeepAlive` text message; Deepgram documents WebSocket pings for connection management. This mock prototype schedules no pings. Client termination uses the documented `CloseStream` control; `ForceEndTurn` is used only when a caller explicitly finalizes the fixture stream. Neither local cancellation nor close guarantees provider-side work or billing stops.
- `Warning` is informational; `Error` is a fatal Flux v2 event. Socket close without EOT is treated as failed turn. The adapter does not retry or reconnect.

The adapter's `PCMFrameBuffer` has a configurable byte ceiling (64 KiB default). Full buffers raise `PCMBufferFull`; it never silently discards frames. Awaited writes provide backpressure. Cancellation clears unsent bytes, cancels tracked send/receive tasks, and closes the transport. Local loopback tests verify actual client send/read interruption and bounded close behavior. Provider-side cancellation/billing, live endpoint behavior, and ARM64 runtime remain unverified.

## State and flow

`TurnSpeculationState` is an immutable metadata snapshot. Each turn has a unique `turn_id`, session generation, ordered event sequence and at most one random draft ID. Provider callbacks carry turn/generation/sequence; mismatch, duplicate sequence, post-EOT event, or stale generation is ignored. The production capture ID remains the responsibility of the existing capture lifecycle and is not yet wired into this prototype.

```mermaid
stateDiagram-v2
    [*] --> Listening
    Listening --> Capturing: start turn / allocate generation and bounded queue
    Capturing --> Drafting: stable interim or finalized utterance eligible
    Drafting --> DraftReady: full LLM response validated / private TTS buffer complete
    Drafting --> DraftCancelled: failure, divergence, stop, reset, budget or timeout
    DraftReady --> AwaitFinal: keep audio private; never play yet
    Drafting --> AwaitFinal: no draft available by EOT
    AwaitFinal --> CommitCheck: final transcript event
    CommitCheck --> Committed: normalized exact match + current IDs + safety + live budgets
    CommitCheck --> SequentialFallback: mismatch, no draft, or unusable draft
    Committed --> Playing: release only committed buffer
    SequentialFallback --> ProcessingFinal: standard final transcript pipeline
    Playing --> Cooldown: completion or bounded stop
    Cooldown --> Listening: dispose stale input and rearm
    Capturing --> Cancelled: stop/reset/device failure
    Drafting --> Cancelled: stop/reset/device failure
    Playing --> Cancelled: stop/reset
```

```mermaid
sequenceDiagram
    participant Mic as Capture adapter
    participant STT as Streaming STT adapter
    participant C as Turn coordinator
    participant LLM as Existing validated LLM
    participant TTS as Fish buffered/PCM adapter
    participant Sink as Non-playable bounded audio buffer
    participant Speaker as Playback adapter

    Mic->>STT: bounded PCM frames for current generation
    STT-->>C: interim(stability/finality metadata, revision)
    C->>C: gate draft; at most one active draft
    C->>LLM: speculative request with draft ID and durable reservation
    LLM-->>C: complete response
    C->>C: validate complete response and current IDs
    C->>TTS: validated full response + durable reservation
    TTS-->>Sink: bounded private WAV/PCM, not speaker
    STT-->>C: final transcript + authoritative final event
    C->>C: normalized exact equality + generation/draft/budget checks
    alt exact match and current
        C->>Sink: commit one-use buffer handle
        Sink->>Speaker: play exactly once
    else mismatch, stale, cancelled, or invalid
        C->>Sink: discard buffer
        C->>C: run normal sequential path on authoritative final
    end
```

## Matching and safety rules

- A provider final event, not a high interim stability score or endpoint timer guess, closes the STT transcript for matching.
- Initial commit uses exact equality after a narrowly defined normalizer: Unicode NFC, whitespace collapse, case-folding, and punctuation/format normalization explicitly tested not to erase words. Do not remove negation, numbers, names, or semantic tokens. The allowed normalizer must be reviewed as a security rule.
- A prefix extension may keep a draft running only when the final intent is not yet known and the budget policy permits it; it can never release audio. A transcript divergence cancels the draft. No edit-distance or similarity percentage authorizes commit.
- Validate the complete model response before TTS. Do not stream unvalidated LLM fragments into audible playback. Do not expose hidden reasoning.
- TTS-generated draft audio is private, bounded, and unplayable until a one-use commit token is consumed. Discarded audio cannot be reused by a later turn.
- Only after successful commit/playback should the final user transcript and accepted assistant response be added to the ordinary in-memory conversation history, each exactly once. Speculative history is isolated and never affects the next turn.
- Olaf has no tools. Any future side-effecting action would need its own post-final, explicit authorization gate; speculation must never invoke it.

## Concurrency, cancellation, and ownership

One coordinator actor owns turn transitions and serializes callbacks; provider work executes outside locks. Locks protect only short state snapshots and one-use token transitions, never network waits. Every worker owns its connection, cancellation token, queue, and cleanup; session stop/reset increments generation and cancels STT, LLM, TTS, and playback. Provider completions are accepted only if turn ID, generation, draft ID, and expected state still match.

Each capture has one explicit start, one finalization, one final STT event, and one terminal outcome. Duplicate EOT/final events are idempotently rejected. Audio queue overflow, device loss, malformed frame, provider disconnect, timeout, or dropped capture frames cancels speculation and forbids submission/commit as applicable. Stop/reset closes provider sessions, stops speaker output, empties frame and PCM queues, discards draft buffers, and waits only within documented bounds. A local cancellation does not imply provider work or billing has stopped.

## Budget and security model

- Every speculative STT connection/session, LLM call, and TTS call needs a separate durable reservation in the correct live scope before submission. Existing mock allowances remain incapable of authorizing live requests. A live reservation is claimed once at the actual supported transport boundary and bound to exact provider, destination, model, and request payload. The prototype defines metadata-only `BudgetRequest`/`BudgetCapability` contracts and uses an atomic in-memory fake; this is not a durable authorization boundary.
- Reserve conservatively. LLM reservation includes full serialized system prompt/history/current partial and maximum completion tokens. TTS reservation binds the exact validated response text, character and byte units. Streaming STT policy should budget session time, not only audio bytes, where the provider bills socket-open duration.
- Reservations are never refunded for a failed, cancelled, divergent, or discarded draft. Provider usage/billing is separately reported from application allowance consumption. Before enabling speculation, operators must explicitly approve a higher test budget that accounts for expected misses and speculative waste.
- Keep the strict approved endpoint allowlist, TLS verification, no redirects, no retries, no paid fallback, one-use capabilities, and no secrets in client payloads. The boundary protects supported application paths, not arbitrary malicious Python code executing in the trusted process.
- Visitor audio, partial/final transcripts, prompts, generated responses, and audio buffers remain volatile in memory and are never written to logs, SQLite, analytics, crash dumps, or documentation. Durable storage contains only reservation/claim IDs, provider, units, numeric timing/status metadata and sanitized reason codes.
- Speculative partial transcript is still transmitted to the selected LLM, and the generated answer text to the TTS provider. This increases disclosure surface and must be described to operators before consent.

## Telemetry and resource estimate

Record only operational numeric metadata keyed by random IDs: capture/draft IDs, generation, state/reason codes, provider stage, timestamps, queue high-water marks, buffer duration/bytes, cancellation reason, request counts, reserved/consumed units, response timing, provider-reported token usage, wasted draft count, audio underruns, sampled combined process memory and CPU. Never record transcript or response strings.

Audio storage is linear and modest when bounded: 16 kHz mono PCM16 is 32 KB/s (about 96 KB for 3 s); 44.1 kHz mono PCM16 is 88.2 KB/s (about 265 KB for 3 s), before WAV/container overhead. These are calculated sizes, not process-memory measurements. Actual Python buffers, worker processes, WebSocket libraries, provider SDKs, and decoder/output buffers must be measured. The latest documented physical mock baseline sampled about 75.57 MiB combined peak for the existing pipeline, but it is not a speculative-mode measurement and does not include proof of cloud provider memory. A speculative worker may increase process overhead; quantify on the laptop and target ARM64 device before release.

No local neural models, GPU, database beyond the existing budget ledger, or heavyweight orchestration runtime is required. Reuse bounded queues and existing process isolation. Do not maintain an always-open STT cloud session while idle unless an explicit cost/privacy review justifies it.

## Offline test and benchmark plan

Use deterministic fake STT/LLM/TTS/audio contracts and synthetic PCM. No HTTP/WebSocket transport is included, so there are no external endpoints to call. Tests assert coordinator/provider fakes only and do not access or create allowances. Implemented coverage:

1. Exact normalized match commits one buffer exactly once.
2. Final divergence discards draft and performs sequential processing of final transcript.
3. Negation change (`do`/`don't`) always diverges; no similarity shortcut.
4. Prefix continuation may hold a draft but cannot play it.
5. Duplicate final event, duplicate callback, or repeated capture finish cannot duplicate provider work or playback.
6. Stop/reset/session-generation change at every stage prevents subsequent provider work, history mutation, and audio release.
7. Cooperative cancellation before LLM/TTS completion, reset while audio handoff is pending, and stale worker completion produce no playback/history leakage. This does not test a blocked network read or provider-side cancellation.
8. Audio queue full, malformed/unaligned PCM, buffer cap, and playback underrun discard or fail safely.
9. TTS or LLM validation failure, empty final transcript, unsafe output, incomplete stream, and invalid finish reason never commit.
10. Fake budget tests cover atomic concurrent exhaustion, request/provider binding, one-use claims, explicit rejection of live scope, LLM complete-input/output reservations, TTS characters/UTF-8 bytes, and STT session duration units. Durable SQLite reservation and real transport capability enforcement remain a later adapter/integration gate; this package cannot submit provider requests.
11. Dashboard tabs, device loss, physical playback/cooldown, and capture controls are not connected or verified by this prototype.
12. Conversation history includes only the committed final user/assistant turn once; reset clears it and drafts never mutate it.
13. No transport exists here; destination/redirect/retry controls remain the responsibility of the already-tested production transport boundary.

Benchmark the synthetic path only: wait until the mock response and PCM buffer are ready, inject exact EOT, and measure coordinator validation to fake `AudioTransport.handoff` completion. The latest 200-iteration run on this Windows host measured **p50 0.0163 ms, p95 0.0326 ms, max 0.0917 ms**. All iterations were below 50 ms. This is an in-process ready-buffer handoff benchmark only; it excludes microphone/EOT detection, real provider calls, durable budget reservation, IPC, playback API/device buffering, and audible onset. It is not conversational latency or a real audio measurement. Draft miss/waste, CPU/RAM at production scale, provider cancellation, and 10+ real turn stability remain unmeasured.

## Budget design for a future streaming adapter

### Durable mock provider authorization

`MockAuthorization.bind` attaches a keyed digest to an already committed
mock-scope reservation. It binds reservation ID, scope, session identity and
generation, turn, draft, speculative/final classification, provider, model,
destination, operation and exact serialized payload. Only digest and state are
persisted. The key remains in the returned capability. A SQLite immediate
transaction claims or invalidates pending bindings once, and checks the
reservation's mock scope/provider. `MockTransport` has no default transport:
it requires an injected fake and a session-current validator, then claims
before calling the fake without holding a database lock across that callback.
The live `BoundOpener` continues to require live scope and does not accept
mock capabilities. Keyed-digest computation is shared; enforcement is separate.

Cancellation must call `invalidate` and coordinate generation changes with
the session owner. If invalidation commits first, claim fails; if claim commits
first, the attempt remains consumed, including if the fake fails. A callback
that merely checks an in-memory generation without synchronized invalidation
is not an atomic cross-process cancellation protocol. The API does not undo
already submitted work, and trusted Python inside the process is not sandboxed.
This checkpoint does not integrate Groq/Fish clients or coordinator provider
calls; their current mock capabilities remain separate until a later phase.

The offline `AccountedSpeculationSession` binds an accounted fake Flux stream
to the coordinator's active turn and generation, rejecting the plain fixture
adapter at its boundary. It forwards stream events and converts transport
failure, buffer failure, and watchdog expiry into coordinator failure before
authoritative EOT. That cancels the draft, discards uncommitted audio, releases
unused final holds and preserves consumed reservations. A single async lock
orders EOT and failure: whichever enters first determines whether finalization
can proceed. After EOT wins, a later stream failure cannot retract handed
audio or undo the final decision. Stop/reset cancel both sides. Synthetic tests
use barriers for blocked writes and LLM/TTS stages. Accepted bytes are counted
before an attempted write; handed bytes after successful return. Transport
close is injected and may block indefinitely; real networking, bounded close,
provider-side cancellation and billing remain unverified. The trust boundary is
the supported session API, not arbitrary Python code within the process.

The offline `StreamBudget` and `make_accounted_flux` wrapper now use the
existing ledger with **mock scope only**. `reserve` atomically charges one
connection plus maximum audio milliseconds and maximum lifetime milliseconds;
the record also has a byte cap, session/generation, fixed endpoint and model.
An HMAC capability is claimed once immediately before the fake handshake.
The accounted transport records accepted PCM16 bytes before each write and
successful handed bytes after the write. `accepted_bytes * 1000 <=
max_audio_ms * 32000` and the separate byte limit are integer checks. Failed or
cancelled writes are conservatively accepted; no bytes are stored. A local
monotonic deadline bounds the fake connection and a watchdog closes it.

The whole reserved allowance remains spent after close, cancellation, failure
or process interruption, including unused capacity. A process interruption can
leave an open status; it cannot be replayed because the capability has been
claimed. No inferred refund or provider-side cancellation is claimed. Estimated
audio duration is accepted bytes / 32,000 seconds; local connection lifetime
is separate, and future provider billing must use its own reported usage and
current price. The unwrapped Flux fixture adapter remains unaccounted and must
not be used as an authorized production transport. The wrapper does not
establish a real WebSocket, and future live authorization needs a separately
reviewed transport-bound capability and live-scope policy.

Final-response capacity is implemented in the existing `BudgetLedger` via
`protect_final`, `convert_final`, and `release_final`. A `BEGIN IMMEDIATE`
transaction protects one LLM and one TTS request together. Every ordinary
reservation includes active holds in its limit check. Conversion consumes one
held provider slot and, in live scope, creates the existing one-use
payload-bound capability in the same transaction. Release affects held slots
only; converted requests are never refunded. Holds persist across process
restart and need explicit lifecycle cleanup after stop/reset or draft commit.
The isolated mock coordinator now manages turn ownership and releases; the
production dashboard remains unconnected. No historical ledger was changed.

The isolated coordinator now integrates these holds through
`DurableMockBudget`, which only accepts mock allowances. Before beginning a
turn it checks configured final bounds against the fake provider's serialized
worst-case transcript estimate and response character/UTF-8 bounds, then
holds both providers atomically. If speculative reservation is unavailable,
the draft fails privately and the final hold is retained for EOT fallback.
Successful draft commitment releases the unconsumed hold. Final fallback
converts each held provider slot before its fake submission. Stop, reset,
closed/error and fallback failure release remaining holds; consumption is
never refunded. These bounds rely on the current fake JSON estimator and are
not proof for a real provider payload or transport.

Recovery is explicit and fail-closed: a restarted process does not release any
holds automatically. Record the protection ID, turn and generation as
operational metadata in a future controlled operator workflow. After verifying
that the owning process has stopped and cannot resume, an authorized operator
may call `BudgetLedger.release_final` with the exact identity; wrong identities
fail, repeated release returns zero, and converted reservations stay consumed.
If owner status or identity is uncertain, do not release. No process-liveness
or distributed ownership proof is implemented by this offline prototype.

The existing durable SQLite allowance ledger is unchanged. A Flux stream must
reserve one live STT request and the maximum authorized connection/audio
duration **before** opening the WSS connection, because streamed duration is
not known in advance. Request metadata should bind provider/model, random turn
and stream IDs, maximum audio milliseconds and conservative billable
milliseconds, but never PCM, transcript, keyterms, or credentials. The one-use
STT capability is claimed immediately before the handshake. Each speculative
LLM call and TTS call require separate durable reservations; final sequential
fallback uses distinct operation IDs and consumes additional allowance.
Cancellation, divergence, connection failure and provider error are not
refunded. Mock-scope allowances cannot substitute for live authorization. The
historical ledger is unchanged in this prototype.

**Future dependency list:** no new dependency was added. `websockets==17.4` is
already in `uv.lock` in the optional `cloud-dashboard` extra; the lock includes
CPython 3.11 Windows x64 and pure-Python wheels. This mock adapter uses only
the standard library. The optional official `deepgram-sdk` is not locked and
is not required; avoid adding it unless future coverage justifies its
footprint. Production transport behavior and the target Raspberry Pi OS/Python
ARM64 image remain unverified. The pure-Python wheel is not itself ARM64
acceptance evidence.

## Proposed Phase 9.7 roadmap

The provider-selection assessment and the Phase 9.7.2 offline contract
checkpoint are complete. Provider network integration and production changes
remain unapproved.

### 9.7.0 — Provider selection assessment

**Complete.** The weighted qualitative assessment selects Deepgram Flux as the
primary future candidate and Azure stable Speech as the alternative. The
assessment does not establish real-world accuracy or production readiness.

### 9.7.2 — Offline contracts and mock coordinator

**Complete.** Provider-independent contracts, deterministic mock coordinator,
and injected-fake-only Deepgram Flux adapter are implemented under
`src/santa/speculation/`. Events include connected, speech-start, eager-EOT,
turn-resumed, segment-final, authoritative-EOT, error and closed.
The fake budget contract models separately reserved STT duration, complete LLM
input/max completion, and validated TTS characters/UTF-8 bytes. The fake
allowance rejects live scope. Twenty-nine
focused tests pass. A
200-iteration ready-buffer synthetic benchmark measured p50 0.0163 ms, p95
0.0326 ms, and max 0.0917 ms. No performance of a real provider, live
cancellation, physical device, or production path was measured. The historical
incident remains a separate prerequisite before live traffic.

### 9.7.3 — Deepgram Flux mocked adapter and concurrency hardening

**Offline checkpoint complete.** The protocol mapper accepts an injected fake
transport in this historical checkpoint; the real transport is added in
Phase 9.7.5 below. Tests exercise documented
`Connected` and `TurnInfo` fixtures, duplicate/stale events, transcript
updates/revisions, eager/resumed/final events, errors, malformed messages,
close, PCM framing/backpressure, cancellation and cleanup. Unexpected stream
close cancels private speculative work and fails the turn without fallback or
history mutation. Production dashboard and Groq batch STT are unchanged. At
that checkpoint no connection, dependency, ledger change or live request was
made. The historical live incident continues to block new live tests.

### 9.7.4 — Draft generation and private TTS buffering

The isolated coordinator, private bounded TTS sink, durable final-capacity
holds, request authorization and integrated fake Groq/Fish path are implemented
and covered by the 9.7.4.3B/9.7.4.4 offline acceptance described above. They
remain experimental and are not wired to production audio or the dashboard.

### 9.7.5 — Real Flux WebSocket transport

**Offline transport acceptance complete.** The concrete client is authorized
through the existing durable stream reservation/capability boundary and was
tested only against loopback fixtures. It remains isolated from production
dashboard and sequential pipeline code. External provider use is not authorized.

### 9.7.6 — Shadow/opt-in dashboard mode

Expose numeric draft lifecycle/latency metrics and clear experimental status in the dashboard. Sequential mode stays default and can be restored immediately. No content persistence and no live execution by default.

### 9.7.7 — Separately approved bounded live pilot

Only after the prior live incident is resolved, offline acceptance passes, dependency/security and ARM64 checks are complete, and the operator approves a fresh finite allowance. Start with one turn, then review cost, mismatch/waste, playback and cancellation before any larger test. Keep the old path available.

### 9.7.8 — Acceptance or rollback

Evaluate consecutive natural turns, hit/miss rate, transcription corrections, under-50-ms buffered handoff, actual EOT-to-audible-onset (if physically measured), provider spend, cancellation and resource stability. Promote only after operator review; otherwise remove/disable speculation and keep sequential as default.

## Open questions and blockers

- Which provider's final/interim semantics best fit Olaf's single-speaker, manual-device lifecycle and expected pause behavior?
- Is AssemblyAI session-duration billing acceptable when the stream is open during listening silence? Can its stream be created only during an explicit active listening window without adding startup delay?
- Can the selected SDK and TLS/WebSocket stack be supported and tested on the intended Raspberry Pi OS/ARM64 image without native or oversized dependencies?
- What exact semantics should count as “stable interim” for draft initiation, while never authorizing playback?
- How many draft misses and wasted LLM/TTS reservations can the operator budget tolerate?
- Is there a compliant way to prebuffer Fish Audio PCM into a sink without opening speaker playback, or should speculative drafts use WAV synthesis only?
- How will the UI communicate that a transcript is preliminary and that partial visitor speech is sent to cloud providers before the final turn?
- The unexplained Phase 9.6.3 live-turn/STT-ledger incident remains unresolved. New live or speculative requests are blocked until separately reviewed and authorized.

## Current checkpoint boundary

Phase 9.7.5 is complete for offline loopback transport acceptance only. Keep
the production sequential pipeline and dashboard live-disabled. The Phase
9.6.3.1 incident remains unresolved. Any production wiring or live Deepgram
request requires a separate implementation/release decision and explicit
bounded operator authorization.

### Phase 9.7.6A.1 — Standalone runner lifecycle acceptance

`StreamingSessionRunner` is an offline standalone owner around the existing
accounted Flux stream and coordinator. It bounds PCM to a frame-count queue and
owns the reader, writer, speculative draft, and terminal EOT/fallback tasks.
Shutdown invalidates the turn through `AccountedSpeculationSession.stop()`,
cancels local tasks, closes the transport, joins owned asyncio tasks with a
bounded wait, and clears queued PCM. It does not claim that cancellation
retracts a provider request already claimed/submitted on a worker thread; those
reservations remain consumed, and late output cannot pass the invalidated
generation/token checks.

The runner reports success only after an authoritative EOT path reaches
`complete`. A socket close before EOT remains a failed turn; cleanup does not
overwrite that failure with a cancellation status. Pending EOT/fallback task
exceptions are awaited and propagate to the caller. EOT commitment and stop
are ordered by the existing coordinator/session lifecycle; duplicate EOT is
covered by the coordinator's one-use release gate and integrated offline
regression.

**Verified offline:** 7 runner tests and 85 focused runner/Flux/budget/adapter/
coordinator tests passed under the loopback-only test network guard. The runner
tests use disposable SQLite ledgers, synthetic PCM, local WebSocket fixtures,
and injected fake Groq/Fish transports. They verify cancellation during active
Groq and Fish calls, cancellation while waiting for EOT commitment, late-result
discard, consumed reservations, protected-hold release, disconnect before EOT,
commit-task exception propagation, one matching-EOT playback/history commit,
and cleanup of runner/coordinator tasks and socket. The test guard is not an OS
firewall and cannot constrain arbitrary native code or malicious code in the
trusted Python process.

This checkpoint does not wire the runner into FastAPI or Next.js. Controller
ownership, engine selection while stopped, REST/WebSocket state publication,
and frontend acceptance remain required before any dashboard exposure.
Production remains sequential, live-disabled, and unchanged.

### Phase 9.7.6A.2 — FastAPI controller bridge (offline only)

`SessionController` can opt into `StreamingSessionBridge`, which owns one
`StreamingSessionRunner` per manually finalized capture while the existing
controller continues to own the microphone and session generation. The bridge
reuses the existing coordinator, durable mock accounting, Flux adapter and
provider request builders. The controller's existing sequential
`CloudPipeline` branch remains unchanged and default. Engine selection is
stopped-only; unavailable factories are not advertised and speculative
selection is rejected in live mode.

Captured processed samples are converted to bounded aligned PCM16 chunks and
submitted with bounded queue backpressure. Capture drop counts are checked
before a stream is opened. During remote/mock processing and playback, the
controller does not read microphone blocks; it discards pending blocks before
returning to LISTENING. Generation checks reject late results after reset/stop.
REST and WebSocket snapshots expose stream connection, interim and
transcription-final text, coordinator draft/commit status, provider attempts,
queue occupancy, protected capacity, and cleanup state. Only a completed
coordinator turn updates committed history.

The bridge fails closed unless the injected stream is the accounted adapter
with mock-scope budget and capability, matching session/turn/generation, and a
literal loopback endpoint. Failed factory/validation resets the new turn and
releases unused protection. This application-level check does not sandbox
arbitrary Python code or malicious injected transports; test transports remain
explicitly injected. Live transport authorization remains separate and is not
reachable through the mock-only controller path.

**Offline verification:** **113 focused tests and 503 full-suite tests passed**
(3 skipped) with the offline network guard, including end-to-end FastAPI TestClient execution, reset/stop
races, dropped-frame rejection, factory/authorization rejection, runner cleanup,
Flux, budgets and coordinator regressions. No cloud request, real WebSocket,
physical audio, local neural model or frontend change was involved. The stock
`olaf_api.py` launcher does not inject this test-oriented mock stream factory;
therefore the stock dashboard still lists sequential only. Frontend controls
and streaming-state presentation are not part of this checkpoint. Python
compileall, `uv lock --check`, and `git diff --check` passed. The only pytest
warning was the guard plugin's existing assertion-rewrite warning.

### Phase 9.7.6B — launcher and exported dashboard integration

The normal `scripts/olaf_api.py` invocation remains sequential-only. The explicit
`--enable-mock-streaming` option constructs the existing `SessionController`
with an injected mock `StreamingSessionBridge`, ephemeral mock SQLite allowance
ledger, synthetic in-memory microphone, local loopback Flux fixture, and fake
Groq/Fish transports. It refuses live flags and externally supplied budgets.
The fixture and temporary ledger are closed/removed through FastAPI lifespan
shutdown. The optional `--port` supports side-by-side local testing. The
synthetic source is paced as 1024 samples at 16 kHz (64 ms/block); it does not
open a physical microphone.

`/api/config` and `/api/status` report backend engine availability. The frontend
selects Sequential by default and sends selection to FastAPI only when stopped
and resources are released. Experimental transcript/draft fields remain
visually separate from committed history. Streaming diagnostics show only
backend-reported values and identify synthetic/mock scope. A standard launcher
without the option exposes only Sequential and a restart reason for unavailable
streaming.

**Observed acceptance (2026-12-18):** Chrome loaded the static export from the
mock launcher at port 8767, selected speculative streaming, activated and
completed one synthetic manual turn. Matching provisional and authoritative
transcripts reached one coordinator commitment. Fake provider attempts were
LLM=1/TTS=1 (one local Flux stream), callback playback=1, committed history
turn=1, speculation hit=1/miss=0. PCM accepted/handed=194,560 bytes, peak
queue=23,040 bytes; EOT-to-playback-callback handoff=109 ms synthetic. The
loopback stream closed and controller cleanup reported released. After stop,
backend engine switch to Sequential succeeded. The standard launcher at port
8768 reported speculative streaming unavailable, sequential only, and
live-disabled. Full suite was 506 passed/3 skipped; frontend typecheck and
static build passed. Browser screenshots were viewed but not saved as files by
the available automation tool.

This verifies the mock dashboard integration only. It does not test physical
audio, real provider latency, provider-side cancellation/billing, live Flux,
real TTS playback, or Raspberry Pi ARM64. The test network guard restricts
supported Python socket paths to loopback during tests but cannot sandbox
arbitrary trusted code or native extensions. Live execution stays disabled.

## Phase 9.7.6C — physical audio acceptance boundary

The separate `--enable-physical-mock-streaming` launcher changes only the
audio adapters. The microphone is the existing bounded `MicrophoneCapture`
adapter; its gained/resampled float32 mono blocks are converted to little-endian
PCM16 and submitted in bounded frames to the accounted loopback Flux fixture.
That fixture emits a deterministic transcript regardless of speech content.
Groq and Fish remain payload-authorized fake transports. Fake Fish returns a
bounded, normalized copy of the cached WAV sample. The coordinator buffers this
audio privately and the physical playback adapter invokes
`SoundDevicePlayback` only after authoritative EOT commits the response. This
is not speech recognition and is not a live-provider path.

During the complete mock pipeline, the controller does not consume additional
microphone callback blocks. It rejects capture-local dropped frames, disposes
pending audio after the turn, and in physical mode waits 800 ms before exposing
LISTENING again. Stop/reset invalidates the coordinator generation and the
playback token; the playback adapter aborts the output stream and awaits bounded
cleanup. A callback already handed to the audio driver cannot be retracted;
operator confirmation is still needed for audible outcome and no-self-trigger.
Ten consecutive turns can expose immediate leaks or state errors but do not
prove long-duration stability.

### Physical mock launch

Use currently enumerated audio-device IDs; the preflight on 2026-12-18 found
Realtek MME input 2 and output 6. Output 4 had changed to Microsoft Sound
Mapper between two enumerations. Both selected formats passed the installed
PortAudio checks (16 kHz mono float32 input, 44.1 kHz mono float32 output).
Launch on a separate local port:

```powershell
uv run --no-sync python scripts/olaf_api.py --enable-physical-mock-streaming --input-device 2 --output-device 6 --gain 4.0 --port 8767
```

The launcher explicitly rejects live flags, external allowance identifiers,
missing audio indices and unsupported selected formats. It leaves the normal
synthetic `--enable-mock-streaming` mode and sequential default unchanged.
Physical acceptance requires an operator to verify one capture/playback turn,
then ten consecutive capture/playback turns, and stop/reset/restart behavior.

### Future live validation order (not authorized or executed)

1. Deepgram Flux transcription-only: authorize one narrowly bounded streaming
   STT allowance, connect only after explicit operator approval, verify actual
   transcript/EOT behavior and cancellation semantics, then stop and inspect
   consumed/remaining application allowance.
2. Ordinary streaming without speculation: separately authorize bounded Groq
   LLM and Fish Audio requests, run sequential final-only turns, and compare
   end-to-end timing/quality against the existing buffered sequential baseline.
3. Full speculation: only after the historical unmatched STT reservation
   incident is reconciled or explicitly accepted as an unresolved risk; require
   separate allowances for speculative and protected final requests, report
   hits, misses, wasted reservations, transcript divergence and cancellation.

Each stage requires fresh explicit operator consent at the durable allowance
creation boundary, exact request/audio/text ceilings, zero automatic retries
and a post-run ledger audit. Application estimates are not provider invoices.
No such allowance or external connection exists in this physical mock phase.
