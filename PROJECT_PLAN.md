# Project plan

## Phase 9.7.8.2A — cloud wake controller (offline mock integration complete)

The mock-only controller can route local energy-detected candidates to a
separately budgeted loopback Flux stream with model-improvement opt-out, then
pass an accepted final question to the existing protected response path. No
live cloud wake path is enabled. The controller acceptance suite passes in
mock-only scope; physical wake accuracy and privacy review remain pending.
See `docs/cloud-wake-assessment.md`.

## Phase 9.7.8.2B — dashboard integration (offline readiness)

The dashboard exposes a stopped-only “Wake transcription · offline mock
fixture” mode when the backend provides it. Live controller snapshots and
WebSocket updates show wake attempts, accept/reject counts, reason codes,
actual fixture audio duration, connection time, reserved allowance use, and
remaining budget. The view states that fixture transcripts are synthetic and
discloses that a future live wake mode would transmit candidate audio to
Deepgram before confirmation. Manual capture and simulated-wake modes remain
available; Stop ends the active listener. Mode switching cannot authorize a
provider call or bypass the authoritative transcript gate. Physical wake
accuracy and live execution remain unverified and disabled.

## Phase 9.7.8.2C — privacy, security, and live-readiness review

Offline review complete; live wake remains disabled and is not ready. The
controller wake path is mock-only, loopback-only and separately mock-budgeted.
Candidate PCM can include nearby speech before confirmation in any future live
design; the UI discloses this. `mip_opt_out=true` is bound into the mock stream
destination/capability, but is a model-improvement/retention setting, not
operator consent or a guarantee that usage metadata is not retained. Deepgram
currently documents no post-response audio/transcript retention for opted-out
STT, while request/usage metadata remains available for 90 days and summarized
usage may persist longer; the global endpoint has no residency guarantee.

The generic live ledger does not implement authorization expiry or revocation,
and its consent prompt does not bind wake purpose, destination or disclosed
audio scope. The generic launcher enables the full provider factory; there is
no STT-only prerecorded wake runner. These are blocking requirements before a
separately approved live test. See
[`docs/cloud-wake-privacy-security-review.md`](docs/cloud-wake-privacy-security-review.md)
and the non-executable
[`docs/live-deepgram-wake-validation-runbook.md`](docs/live-deepgram-wake-validation-runbook.md).

## Hands-free continuous conversation — mock lifecycle implemented; real wake pending

**Offline mock acceptance complete; production hands-free acceptance remains
blocked on a real local wake adapter.** A mock-only `WakeWordDetector` seam,
bounded simulated wake queue, and bounded scripted turn source now run inside
the existing `SessionController` and `StreamingSessionBridge`. One simulated
wake runs ten loopback Flux → speculative coordinator → fake Groq → response
validation → fake Fish → commitment/playback-handoff turns without per-turn
record buttons. Inactivity clears only in-memory visitor history and returns
to wake mode; reset invalidates the session generation; stop cleans up. The
manual sequential route remains the default. The mock dashboard endpoint is
port 8768 with `--enable-mock-streaming --handsfree-mock`.

The mock trigger does not inspect microphone audio. Synthetic frames and
provider fixtures do not establish real wake-word accuracy, real endpointing,
physical speaker audibility, live provider behavior, or live costs. Live
execution remains disabled. A documented wake assessment in
`docs/hands-free-conversation.md` recommends evaluating Porcupine first after
license/account review. No package, model, or account was added. Complete the
local detector and physical noise/false-activation validation before enabling
automatic mode outside mock acceptance.

Verification on 2026-12-18: focused hands-free, endpoint, launcher and physical
mock tests **30 passed**. The running dashboard browser controls confirmed one
activation, one simulated wake, ten committed turns and ten playback handoffs,
then `WAITING_FOR_WAKE_WORD` with history and transcript diagnostics cleared
after the default 30-second timeout. Stop reported released resources. A
separate API-driven run recorded 10 mock attempts per provider; the server
working set sampled 52.74 MiB idle and 58.39 MiB maximum, with 6.75 process CPU
seconds over 61.79 seconds. Browser memory and physical audio were not measured.
Live remained disabled. The complete guarded offline suite passed **517 tests
with 1 skipped**. Frontend typecheck, static build, Python compilation, lock
check and diff check passed.

## Phase 9.7.5 — real Flux transport, offline acceptance

**Offline transport acceptance complete.** The existing locked
`websockets==17.4` dependency is present in the Python 3.11 environment and
supports Windows x64; its universal `py3-none-any` wheel is 212,900 bytes
(Windows wheel 219,556 bytes), has no additional runtime requirements, and is
BSD-3-Clause. No install or lockfile change was made. The project still needs
a physical Raspberry Pi ARM64 test; the pure-Python wheel is compatible by
metadata, not yet validated on-device. Upstream advisory
GHSA-6m5v-9gmr-5665 covers memory exhaustion from more than 4,096 fragmented
frames; 17.4 includes the fix.

`DeepgramWebSocketTransport` uses verified TLS for WSS, no environment proxy,
no redirects, bounded handshake/read/write/close operations, bounded message
and queue sizes, and no reconnect or retry. A concrete connection requires a
one-use permit returned from the durable streaming ledger claim. Mock permits
are restricted to literal loopback IP addresses; live permits require the
canonical Deepgram endpoint. Loopback tests exercise the actual client and
accounted adapter, including PCM frames, Flux JSON mapping, redirect rejection,
connection/read/write timeouts, cancellation, disconnect, duplicate claims,
scope isolation, and a fake Groq/Fish turn behind the commitment gate. The
production sequential dashboard pipeline is unchanged.

The guarded full suite passes **490 tests, 3 skipped**; the focused transport,
stream-budget, adapter and integrated acceptance set passes **59 tests**.
Python compilation passes. A final 10-iteration local benchmark measured
median transport construction **0.039 ms**, handshake **26.998 ms**, event
receive plus adapter parsing **1.967 ms**, close **12.923 ms**, and
cancellation-to-reader/socket cleanup **12.540 ms**. Event delivery to
coordinator dispatch median was **0.094525 ms** (20 local events). CPU time
median was **0.203 ms** per synthetic turn. `tracemalloc` peak was **364,782
bytes**; process peak working set since start was **35,540,992 bytes**; PCM
queue high water was **2,560 bytes**. These are
synthetic loopback measurements, not provider latency, incremental RSS, or
audible onset. Coordinator event-dispatch delay is also recorded numerically
in the isolated accounted session and asserted in integration tests.

The running dashboard was verified STOPPED, mock, `live_enabled=false`, manual
capture, buffered playback, input 2/output 4/gain 4.0. Its budget endpoint has
no attached allowances. No historical ledger was opened or written in this
checkpoint; no ledger mutation was performed. The earlier historical live
incident remains unresolved. Live Deepgram, provider account/privacy behavior,
ARM64 runtime, real microphone streaming, billing semantics and provider-side
cancellation remain unverified. A separate bounded live-test approval is
required before any external connection.

## Phases 9.7.4.3B and 9.7.4.4 — integrated offline acceptance

The isolated accounted Flux session, Groq serializer/parser, Fish WAV/PCM
serializer, durable mock authorization and private-audio commit gate were
exercised together using disposable SQLite allowances and fake transports.
Matching drafts used one LLM and one TTS attempt; divergence after synthesis
used two of each; divergence before synthesis used two LLM and one TTS attempt.
Each successful case produced one authoritative playback and history entry.
Resume, unavailable speculative capacity, an oversized final payload, stream
failure at LLM/TTS/ready-buffer stages, concurrent holds and database lock
failure are covered offline. Final holds are converted or released without
refunding consumed reservations. The preflight now uses a 12-byte JSON escape
per astral Unicode character for the actual Groq serializer.

Numeric in-memory telemetry separates claimed submissions (serialized Groq
bytes, completion-token limits, validated Fish characters/UTF-8 bytes) from
reserved units and provider-reported fake token usage; it also records hits,
misses and cancelled/wasted draft usage. Mock ledger capacity snapshots report remaining and held amounts;
remaining includes held capacity, so subtract protected from remaining to
obtain unprotected availability. STT accepted/handed bytes remain in numeric
stream metadata. Provider billing and real device/network behavior remain
unverified. Per-draft telemetry is in-memory and currently grows with session
turns; a production retention bound remains required.

The integrated synthetic benchmark used five iterations per mode: median
EOT-to-fake-handoff 5.214 ms (ready hit), 49.822 ms (divergence) and 51.986 ms
(no draft), with 160 bytes peak private PCM and 1,022,903 bytes Python
`tracemalloc` peak. Maximum observed handoff was 5.645 / 50.560 / 53.055 ms,
respectively. These are not process RSS, provider latency or audible onset.
The hit path's synthetic handoff is below 50 ms; this does not represent a real
conversation. Real live acceptance remains blocked by the unresolved Phase
9.6.3.1 incident and requires separate authorization.

Offline acceptance for these two phases is complete: the full guarded suite
passes **475 tests** with **3 skipped**. Compilation and `git diff --check`
pass. The skips are existing platform/optional checks. No external requests
were made during this acceptance run.

A prior regression run unintentionally reached Groq and received HTTP 401
using a test-only credential because an endpoint default captured the remote
URL before the loopback test patched it. No real credential was used. That
default was corrected; subsequent verification used the opt-in Python socket
guard documented in `tests/offline_guard/README.md`. The guard is not an OS
firewall and does not cover native bypasses or subprocesses that discard its
environment. The historical ledger's read-only table counts matched the prior
snapshot: 3 allowances, 7 reservations, 7 bindings and 2 usage rows. Dashboard
reported STOPPED, mock mode and live disabled.

## Phase 9.7.4.3A — durable mock request capabilities

`MockAuthorization` attaches a one-use HMAC request binding to an already
committed mock reservation in the existing SQLite database. The keyed binding
covers the reservation ID, scope, session, generation, turn, draft, execution
classification, provider, model, destination, operation and exact payload.
Only the digest and state are stored. `MockTransport` requires an explicit
fake callback and session validator; it claims before calling the fake. It has
no default network transport. The live `BoundOpener` remains live-scope only.
Cancellation invalidates a pending binding in an atomic transaction; a claim
that wins first remains consumed. The session owner must coordinate generation
changes with invalidation. This checkpoint does not connect the new boundary
to Groq/Fish or the speculative coordinator, or implement a Python sandbox.
No historical ledger or provider was accessed.

Verification: **433 passed, 3 skipped** in the applicable full offline suite;
**52 passed** in the mock/live budget and authorization focused set. Dashboard
status reported STOPPED, mock mode and live execution disabled.

## Phase 9.7.4.2B — accounted mock stream lifecycle

The isolated `AccountedSpeculationSession` requires the accounted Flux wrapper
and binds it to the current coordinator turn and generation. Stream failure
before authoritative EOT cancels private draft work, releases unused final
holds and does not play audio or run final fallback. Session event dispatch
serializes failure and EOT: if EOT enters first it commits or starts fallback;
a later stream failure cannot revoke that committed decision. Stop/reset
invalidate the coordinator and cancel the stream. A watchdog terminal event
also propagates to the coordinator. The plain Flux adapter remains available
for protocol fixture tests but is rejected by this session boundary.

Tests use disposable ledgers, fake providers and blocked fake writes. The
accepted count precedes an attempted write; handed bytes increase only after
the fake transport returns. Cancellation cannot retract bytes already handed
to a transport. Arbitrary transport close implementations are not bounded by
this prototype; a real transport requires explicit timeout/cleanup design.
No provider, production dashboard path or historical ledger was changed.

Offline verification: **414 passed, 3 skipped** across the full suite;
**31 passed** in the accounted-session/stream-budget focused set. Python
compilation and `git diff --check` passed. A mock-only localhost dashboard
reported STOPPED, live disabled, input 2, output 4 and gain 4.0; physical
availability of those device indices was not retested.

## Phase 9.7.4.2 — mock streaming accounting

`StreamBudget` reserves one mock STT connection and the maximum audio and
connection durations atomically in the existing SQLite ledger. A one-use
capability binds the reservation to the session, generation, Flux destination
and model. The offline wrapper checks raw PCM16 bytes before fake transport
writes, records accepted bytes before the write and handed bytes after it,
and rejects excess audio, stale generations and expired connections. At
16 kHz mono PCM16, audio milliseconds are derived by integer comparison at
32,000 bytes/second. No visitor content or credentials are stored.

The complete reservation remains consumed even when less audio is sent or a
connection fails. Accepted bytes include writes whose result is uncertain;
handed bytes count only successful local fake writes. Connection lifetime is
monotonic local elapsed time. Neither is provider-reported billing; estimates
must use the current provider billing rules and account price. A process crash
can leave status `connecting` or `open`; the reserved maximum remains consumed
and no automatic refund or automatic reconnection occurs. The plain experimental
Flux adapter remains available for protocol fixtures; only the explicitly
accounted wrapper enforces these mock limits. A real transport must be separately
designed, authorized and reviewed. No historical ledger or provider was touched.

## Phase 9.7.4.1 — final-response capacity

**9.7.4.1B offline integration:** the isolated coordinator can use
`DurableMockBudget` with disposable SQLite allowances. A turn protects final
LLM/TTS bounds before drafting; speculation consumes only unprotected capacity.
EOT fallback converts the held provider slots; a hit or terminal cleanup
releases unused holds. The adapter rejects live scope. No production wiring.
Restart recovery is manual: retain the exact protection ID, generation and
turn ID securely, verify the owning process has stopped and cannot resume, then
call `release_final`; if ownership is uncertain leave the hold in place.
Repeated release is harmless and converted reservations are never refunded.

The SQLite ledger can atomically hold one LLM and one TTS allowance for a
generation and turn. Ordinary reservations subtract held capacity before
checking limits. Each final provider hold can be converted once into a durable
reservation; live conversion creates the existing payload-bound capability
in the same transaction. Releasing a hold never refunds converted reservations.
Holds survive restart and require an explicit release after cancellation or
successful speculative commitment. The isolated mock coordinator now manages
the turn lifecycle; the production dashboard remains unconnected. No live ledger
was modified. Deepgram streaming accounting remains future work.

## Phase 9.7 — Speculative voice execution (offline checkpoints)

**Phases 9.7.0, 9.7.2, and 9.7.3 offline checkpoints complete.**
No production speculation, provider network adapter, dashboard integration,
allowance, or live provider request is enabled or approved. The 9.7.3 protocol
mapper is mocked-only. See
[`docs/speculative-voice-architecture.md`](docs/speculative-voice-architecture.md)
for the architecture and prototype results, and
[`docs/streaming-stt-provider-comparison.md`](docs/streaming-stt-provider-comparison.md)
for the official-document weighted provider decision.

The current Groq STT adapter is one-shot file transcription. A separate
provider decision and genuine streaming-STT adapter would be required before
production speculation. Sequential processing and manual capture remain the defaults.
Draft audio must remain private until an authoritative final transcript matches
the draft input exactly after narrowly defined normalization; no similarity
score or transcript prefix can authorize playback. Speculative STT, LLM and
TTS work must reserve and consume distinct durable live allowances, including
for discarded or cancelled drafts.

**The Phase 9.6.3.1 live-turn/STT ledger incident remains unresolved and blocks
any new live pilot.** Current work status:

1. **Phase 9.7.0 — Provider selection assessment:** complete. Weighted
   qualitative official
   documentation comparison covers Groq, Deepgram, AssemblyAI, Google and
   Azure. Deepgram Flux is the primary candidate for future integration; Azure
   is the alternative. No measured provider ranking or production selection
   is claimed.
2. **Phase 9.7.2 Offline contracts and mock coordinator:** complete. Isolated
   standard-library interfaces, explicit Flux event mappings, generation-bound
   one-draft coordinator, conservative exact matcher, bounded synthetic PCM,
   injected full-response validator, mock-only budget capabilities, fakes and
   tests. Not imported by production.
3. **Phase 9.7.3 Flux mocked adapter and concurrency hardening:** complete
   offline. `deepgram_flux.py` maps official Flux v2 JSON fixtures through an
   injected fake transport only; it has no socket implementation. Synthetic
   PCM16 is bounded, ordered, aligned and backpressured without silent drops.
   Duplicate/stale events and malformed inputs fail closed. Stream-close
   handling cancels private draft work. Production remains unchanged.
4. **9.7.4 Speculative provider orchestration and private TTS buffering:**
   proposed; complete-response validation, bounded non-playable audio and
   one-use final-match commitment.
5. **9.7.5 Dashboard shadow mode:** proposed; numeric-only telemetry, sequential
   remains default and live execution remains disabled.
6. **9.7.6 Separately approved bounded live pilot:** only after incident
   resolution and all offline/security/platform gates pass.
7. **9.7.7 Acceptance or rollback:** operator-reviewed real measurements;
   promote only if reliability, safety, cost and resource goals pass.

Future provider adapters, production wiring, dashboard changes, dependencies,
allowance creation and live provider requests are not authorized by the offline
prototype. The historical incident remains unresolved; live execution stays
disabled and Groq sequential STT remains unchanged.

### Phase 9.7.6A.1 — Standalone asynchronous runner acceptance

**Offline runner acceptance complete; dashboard/controller integration remains
pending.** `StreamingSessionRunner` owns one bounded PCM queue, Flux reader and
writer tasks, and the coordinator's draft/EOT/fallback tasks. Stop invalidates
the generation, cancels local tasks, closes the accounted loopback transport,
joins owned asyncio tasks within a bounded cleanup window, and drains pending
PCM. A submitted fake provider operation cannot be retracted; its durable
reservation remains consumed and late output is discarded after cancellation.
A stream ending before authoritative EOT fails the turn without fallback
playback or conversation-history updates. Cleanup preserves the terminal
failure state.

Offline verification: **7 runner tests passed**; **85 focused runner, Flux,
budget, adapter, and coordinator tests passed** under the loopback-only network
guard. Coverage includes the matching EOT race, cancellation during Groq and
Fish, stop while awaiting the pending EOT commitment, pre-EOT disconnect,
pending commit error propagation, stale generation and overflow. Existing
integrated duplicate-EOT coverage asserts a single playback/history update.
No live provider, physical audio, or dashboard controller was used. The full
offline suite passed **497 tests, 3 skipped**; `compileall`, `uv lock --check`,
and `git diff --check` passed. The only pytest warning is the existing
assert-rewrite warning from explicitly loading the offline guard plugin.

Remaining: wire the runner into the existing controller, add engine-switch and
REST/WebSocket state mapping, and perform separate frontend acceptance. The
sequential production pipeline is unchanged; live execution remains disabled.

**Phase 9.7.3 safety state (2026-12-17):** the prior dashboard process was
stopped through its original terminal session and restarted without live
enablement arguments. The restarted server reports STOPPED, mock mode,
`live_enabled=false`, input 2, output 4, gain 4.0. A read-only SQLite before/
after aggregate comparison was identical (3 allowances, 7 reservations, 7
claims, 2 usage rows); no record was modified.

**Offline verification (2026-12-17):** the complete applicable suite passed
**367 tests; 3 skipped**, including **46** focused speculative/Flux tests. The
repository's default pytest import mode collides on
legacy same-named script/test modules; the complete suite passed with
`--import-mode=importlib` and `PYTHONPATH=tests;src`. The 29 speculative
contract tests are included, covering explicit Flux event and fake-budget
contracts.
Python compilation and whitespace checks passed. Fresh-process
import verification confirmed this package did not load Torch, Kokoro, Faster
Whisper, ONNX Runtime, or SoundDevice. The synthetic ready-buffer benchmark is
recorded in the architecture doc; it is not conversational latency. No API
request, allowance, dependency, or production configuration changed.

## Phase 9.6.3.1 — Unexpected live turn investigation

**Incident root cause: unresolved.** Read-only inspection found STT reservations
at 05:12:34Z (5,376 ms), 05:26:05Z (3,328 ms), and 05:27:25Z (10,176 ms). All
three are transport-claimed. The first and third are followed by LLM/Fish
claims; the middle one has no downstream reservation. All seven total claims
(STT 3, LLM 2, Fish 2) are one-use claims. Claim means the supported transport
was authorized to attempt submission, not that the provider accepted or
completed it. The alternate one-turn dashboard snapshot aligns with the final
full chain. Ledger schema retains only numeric reservations/claims/usage and
timestamps, not response status, capture ID, generation or cancellation reason;
therefore the unmatched attempt and initiating interaction cannot be
reconstructed conclusively. Operator action, duplicated/stale capture control,
or cancelled/failed STT remain hypotheses.

**Offline fix:** dashboard capture changed from a state-dependent toggle to
explicit start/finish actions bound to backend generation and one-use random
capture IDs. Duplicate starts, finishes, wrong IDs and stale generations fail
closed. Reset drains queued old-generation actions; stop invalidates pending
capture. WebSocket reconnect is observational. A bounded in-memory operational
event list records timestamp, generation, random turn ID, provider-stage
transition and sanitized failure reason, without conversation content. Mock
tests validate duplicate, concurrent and stale requests, but this does not
prove historical causality or physical/live acceptance.

The running service was stopped and returned to mock mode; device 2/output 4,
gain 4.0 remain selected. No historical ledger mutation or external request
occurred. **Live must remain disabled**; the historical STT allowance is
exhausted. Review `LIVE_READINESS_CHECKLIST.md`.

Verification: **321 automated tests passed, 3 skipped**. Frontend typecheck,
Next.js static production build, Python compileall, and diff whitespace check
passed. No provider request or physical audio validation was part of this
investigation.

## Phase 9.6.3 — Bounded live dashboard acceptance (PARTIAL PASS)

The first explicitly approved live greeting completed through Groq
whisper-large-v3-turbo, Groq openai/gpt-oss-20b, and Fish Audio s3-pro-free.
The operator confirmed the audible reply answered appropriately. STT
misrecognized the character name; strict transcription acceptance failed.
Measured stage values: 5.376 s capture; 0.533 s STT worker startup/IPC; 1.264 s
STT API and 1.797 s total STT; 0.781 s LLM API and 1.141 s total LLM; 1.022 s
Fish first audio and 2.937 s total TTS; 0.360 s playback handoff; **6.328 s**
capture-end-to-handoff and **13.437 s** total. Sampled combined peak was
75.57 MiB. Audio had no reported clipping, dropped frames, or underruns.
Handoff does not measure audible onset.

While preparing the next operator prompt, the dashboard showed a different
completed conversation without a capture initiated from this automation
session. The backend was at generation 2 with one turn. The durable ledger
showed STT **3/3 requests**, **18,880 ms input / 31 estimated billable seconds**;
LLM **2/3**, **1,975 serialized bytes / 1,024 tokens reserved**; Fish **2/3**,
**199 characters / 201 bytes**. Reported LLM usage was 426 input, 83 output,
and 15 reasoning tokens. The source of the additional turn and unmatched STT
reservation is unknown. Only the first greeting has operator feedback; the
purple detail and recall prompts were not validated. The memory-across-turns
acceptance criterion remains unverified.

No further provider calls were made. The session was stopped and mode set to
mock, preserving input 2, output 4, and gain 4.0. The STT allowance is
exhausted; do not enable live mode again without a new separately authorized
allowance and resolving the unexpected state/ledger transition. The observed
Groq cost estimate is approximately **$0.000447**, not actual provider billing;
Fish cost was not estimated. Conversation content and audio are intentionally
omitted from persistent documentation.

## Phase 9.6.2 — Live provider transport and dashboard integration

**Offline backend acceptance: PASS.** The dashboard now has an opt-in live
provider factory that reuses Groq whisper-large-v3-turbo, Groq
openai/gpt-oss-20b, and Fish Audio s3-pro-free with the configured Olaf voice.
Mock remains the default. Live selection is unavailable unless the service is
started with explicit live enablement and valid, separate live-scope STT, LLM,
and TTS allowance IDs. The existing manual capture and buffered TTS defaults
are preserved; the experimental streaming provider path is also routed through
the same guard but is not the dashboard default.

**Transport boundary:** supported provider requests require a durable
reservation bound to the actual submitted payload, then a one-use claim at
the transport boundary immediately before HTTP submission. Provider, exact
HTTPS destination, method, model, request data, and Fish format/sample rate are
validated. STT multipart is parsed and reconstructed for exact payload
comparison. Redirects are refused. Other/custom openers remain loopback-only;
tests use local HTTP fixtures. Failed or interrupted attempts remain counted.
This guards supported application paths, not arbitrary malicious Python code
inside the trusted process.

`scripts/olaf_authorize_live.py` performs interactive typed consent and creates
additive allowances only; the server does not renew them. `scripts/olaf_api.py`
is mock-only by default. `--enable-live` requires the live ledger and all three
allowance IDs, validates configured credentials without printing them, and
does not submit a request during startup. The dashboard requires confirmation
before changing from mock to live. No live allowance was created or live cloud
request made in this phase.

**Verification:** the complete applicable offline suite passed **318 tests**;
the one local Silero model-inference test was excluded by the suite wrapper.
New loopback E2E tests verified full STT→LLM→buffered TTS, serialized payloads,
two-turn conversation history/reset, reservation counts, exhaustion,
cancellation during LLM and TTS, child cleanup, redirect rejection, no
automatic retry, and exact streaming Fish PCM reservation. TypeScript check
and Next.js 16.5.2 static build passed; Python compileall and `git diff
--check` passed. The restarted FastAPI server on 127.0.0.1:8766 reports
STOPPED, mock mode, live disabled, manual capture and buffered playback; static
`/` returns HTTP 200. Its sanitized status confirms Groq/Fish credentials are
present and configured model/voice IDs match without returning any values.
Loopback E2E combined parent/worker sampled peak working sets were about
**66–101 MiB** (not idle dashboard usage). No provider endpoints were
contacted and the pnpm lockfile was not changed.

Physical mock audio acceptance remains as recorded in Phase 9.6.1. Real
provider recognition, LLM quality, Fish playback, costs, latency, and physical
audibility remain unverified until separately authorized live testing.
Proposed three-turn limits and cost-estimation assumptions are in README and
`LIVE_READINESS_CHECKLIST.md`.

## Phase 9.6.1 — Physical mock acceptance

**PASS for the tested manual mock workflow**, with the limitations below. The
operator confirmed speaking and clear, uninterrupted cached playback in ten
consecutive dashboard-controlled turns. Realtek MME input 2/output 4 and gain
4.0 were used. All ten captures were accepted, with zero reported clipped
samples and dropped frames; all cached playbacks reported zero underruns.
Processing times include the approximately 2.74-second cached playback.

| Turn | Capture s | Gained RMS | Peak | Total s | Handoff s | Sample MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 4.224 | .04603 | .3583 | 3.265 | .344 | 62.0 |
| 2 | 4.480 | .04324 | .3798 | 3.250 | .359 | 42.1 |
| 3 | 6.528 | .03698 | .3442 | 3.281 | .391 | 40.9 |
| 4 | 3.072 | .03772 | .3029 | 3.250 | .344 | 40.3 |
| 5 | 2.752 | .03438 | .2397 | 3.234 | .328 | 40.2 |
| 6 | 3.776 | .02236 | .1893 | 3.250 | .343 | 40.5 |
| 7 | 3.648 | .03118 | .2708 | 3.250 | .328 | 40.8 |
| 8 | 2.112 | .02781 | .2117 | 3.250 | .328 | 39.4 |
| 9 | 2.432 | .02579 | .2109 | 3.219 | .313 | 42.1 |
| 10 | 2.368 | .02113 | .1813 | 3.235 | .328 | 40.3 |

Handoff is not audible onset and is timed from manual capture end. Measured
total process CPU rose from 14.422 to 18.234 seconds between the first and last
post-turn samples; that includes inter-turn listening, not isolated per-stage
CPU. Listening and recording spot samples were 40.3/41.2 MiB and 0.062/0.016
CPU seconds over two seconds; a separate cached playback sample peaked at
42.9 MiB and used 0.172 CPU seconds over 3.38 seconds. These are samples, not
proven process peaks or an endurance test. Isolated processing-stage CPU and
browser memory were not measured.

Reset and stop during capture, restart, silent-input rejection and subsequent
recovery passed. A deliberate capture request during SPEAKING was rejected;
cached playback completed, queued microphone input was discarded before
cooldown, and listening resumed without an additional automatic turn. The
operator confirmed one controlled silent capture; it was rejected at gained
RMS .00287. The earlier two timed windows accepted signal despite the operator
missing speech; they were excluded from the ten. Manual mock transcription is
fixed test text and does not verify recognition. Cloud/live acceptance and
automatic endpointing remain separate.

Verification: the static frontend build and TypeScript passed. The applicable
offline suite passed 308 tests on repeat; one local-model test was excluded.
The first suite run had a Windows connection-abort error in the legacy
cross-origin test; that test passed alone and in the repeated full suite.

## Phase 9.6.1 — Physical audio acceptance pending

Operator-assisted check: Realtek MME input 2 and output 4; silence RMS 0.000767,
speech RMS 0.004691, speech peak 0.0525, separation 15.7 dB, with no reported
clipping or drops. The operator heard the cached sample clearly and without
interruption. Two manual mock captures at gain 1.0 and 4.0 were rejected; their
exact rejection causes were not recorded. After adding numeric rejection
diagnostics and restarting, the operator confirmed two accepted physical mock
captures at gain 4.0: 6.208 s / raw RMS 0.00533 / gained RMS 0.02133 / peak
0.231 and 6.080 s / raw RMS 0.00338 / gained RMS 0.01351 / peak 0.141; both
reported zero clipping and dropped frames. Mock text is not recognition. Ten
physical turns, physical echo suppression and in-capture reset/stop remain pending.

The operator deferred physical testing. The dashboard now provides locally
owned silence/speech measurements and cached speaker playback, with no automatic
gain changes. Device compatibility was queried without recording: current
Realtek MME input 2 and output 4 report mono/stereo support at 16–48 kHz for
the five tested rates. Ten simulated mock turns completed with no net change in
thread count; this does not establish physical audio acceptance or long-term
resource stability. Live cloud execution stays disabled. Physical pickup,
speaker clarity, playback echo/cooldown and ten physical turns remain pending.
The applicable offline suite passed 305 tests; one local-model test was excluded.

## Phase 9.6 — Mock dashboard build and browser verification

The approved frozen frontend install and Next.js static export completed; the
FastAPI server serves the export on localhost. TypeScript and 302 applicable
offline tests passed, excluding one local-model test. Browser testing used a
synthetic microphone fixture and verified manual capture, mock history, reset,
stop, settings, diagnostics and reconnection. Physical audio and live cloud
testing remain separate. The browser environments rejected fullscreen; the
event layout remains usable with a visible warning. Raspberry Pi ARM64 and
attributable browser memory remain unverified. Next.js 16.5.2 and the candidate
lockfile are unchanged; no release-age policy was bypassed.

## Phase 9.6 — Offline backend acceptance checkpoint

The runner rejects live execution, standalone provider transports remain
loopback-only, and the dashboard uses mock providers. Live-scope isolated
adapters retain request-bound one-use reservations. A separate interactive
allowance command shows exact limits and requires explicit typed consent; it
does not enable network execution. Manual capture and buffered output remain
the defaults. Real provider execution and the unbuilt frontend remain outside
offline acceptance.

Verification: 301 applicable offline tests passed in one process; one test
that loads a local Silero model was excluded. A synthetic mock conversation
completed two turns, and the localhost FastAPI status endpoint reported mock
mode and STOPPED. Manual capture uses simulated audio in tests; physical audio
was not exercised. No live provider requests were made.

## Phase 9.6 — Transport hardening: incomplete

Isolated provider workers now claim a one-use, live-scope reservation bound to
their provider, endpoint and payload. Reservation and claim failures are
fail-closed; failed starts remain charged. Non-loopback requests are blocked
before both built-in and injected openers. The latter are trusted code and are
not a sandbox against arbitrary Python.

Live backend acceptance is **blocked**: standalone provider calls still need a
shared mandatory transport-level capability boundary before live execution. Review
`LIVE_READINESS_CHECKLIST.md` before any later live authorization. No live
execution is enabled by this checkpoint. Mock fixture tests do not establish
live readiness. The Next.js candidate and policy remain unchanged.

## Phase 9.6 — Live-scope reservation preparation

Isolated provider adapters can reserve explicitly authorized live-scope SQLite
allowances, including full serialized LLM request bytes, token allowance,
STT audio/billable duration and Fish characters/UTF-8 bytes. Provider-reported
LLM tokens are stored as numeric metadata. Dropped frames are rejected before
the cloud pipeline invokes STT. Local-loopback fixture tests cover the isolated
STT and streaming boundaries; no live provider execution is enabled.

This is not complete transport-wide enforcement: built-in HTTP transports are
currently blocked from non-loopback endpoints and custom injected openers are
trusted test seams. Before any live enablement, require durable authorization
at every provider transport entry point, including standalone and injected
transports, and review provider-side quota, validation and cancellation. The
mock dashboard remains the only enabled execution mode. Frontend budget source
is uncompiled, and static export/physical acceptance remain pending.

## Phase 9.6 — Persistent mock authorization ledger

Added an explicitly authorized, additive SQLite reservation ledger with atomic
cross-process updates, mock/live scope isolation and conservative accounting.
Mock-provider boundaries can use individually authorized mock allowances; no
allowance is automatically created and no HTTP route can authorize one. Live
providers remain disabled; isolated adapters have live-scope reservations, but
transport-wide enforcement is not complete. Only numeric metadata is persisted.
Frontend installation and live integration remain pending.

## Phase 9.6.2 — Mock-only dashboard implementation

A separate FastAPI control API and uncompiled Next.js interface have been added.
The API supervises one manual microphone session using the existing cloud
pipeline with mock providers only; no live provider or credit use is enabled.
State, transcripts, audio settings, level and timing reach the frontend through
REST and WebSocket snapshots. The legacy dashboard is preserved. Origin/Host
checks, reset, stop and dropped-frame rejection have mock tests. Actual frontend
build, browser/mobile rendering, physical microphone and speaker acceptance,
live provider configuration, live budget integration, calibration and ARM64 remain
unverified or unimplemented. Production migration is not accepted.

## Phase 9.6.0 — Full-stack dashboard preparation

Frontend dependency review identified a current Next.js security fix that is
still within pnpm's minimum-release-age window. The candidate Lucide pin was
changed to an eligible version; Next remains pinned to its security-patched
version. Frozen installation and build are still blocked until the age policy
is satisfied and installation is separately approved. See the migration plan.

The user requested Next.js/React with a FastAPI backend, replacing the earlier
vanilla dashboard plan. The architecture and dependency sizes are recorded in
`DASHBOARD_MIGRATION_PLAN.md`. The approved backend dependencies installed and a
minimal FastAPI smoke server responded; frozen pnpm installation stopped on the
active minimum-release-age policy for locked versions. No policy was bypassed.
The frontend application, build and offline acceptance remain incomplete. The
mocked dropped-frame runner regression
now verifies no provider receives the affected utterance. No live API calls are
authorized; manual recording and buffered playback remain the intended defaults.

## Phase 9.5.7 — Capture reliability

The standalone automatic runner discards utterances affected by observed input
gaps before submission. Optional continuation confirmation remains disabled by
default. Physical automatic acceptance is still pending; manual mode remains
the initial release interaction.

## Phase 9.5.6.4 — Speech detection root-cause audit

Confirmed single positive frames reset the entire endpoint quiet timer and
automatic cloud capture does not reject dropped frames as manual capture does.
WebRTC instances reset per utterance, not per frame; impact is unproven. Energy
and WebRTC 3 each produced one segment on cached synthetic speech and none on
digital silence, measured in separate processes. Physical testing was deferred
by the operator; system enhancement/AGC settings could not be determined
read-only. No hybrid or production threshold changes were made. Continue with
manual capture while measuring temporal voting, dropped-frame recovery and
repeated physical playback/rearming before automatic acceptance.

## Phase 9.5.6.3 — Experimental WebRTC speech classification

Installed the explicitly approved optional `webrtcvad-wheels==2.0.14.post1`
and added a WebRTC-only classifier sharing the existing endpoint lifecycle.
The existing energy classifier and production defaults remain unchanged.
A local guided comparison used the same frames for energy and modes 0–3. Of
five usable speech trials, energy and mode 3 produced one clean finished segment
in two and one trials respectively; modes 0–2 stayed active in all five.
One additional long-speech trial dropped 16 blocks and was excluded. Background
noise activated every backend. Playback/rearming checks and backend selection
remain pending. No cloud requests were made. See README for command,
package sizes, tracing and measurement limits.

## Phase 9.5.6.2 — Trailing silence optimization

Added a no-network, no-recording operator-guided comparison of five trailing
durations on identical in-memory audio frames, with three trials per phrase.
Synthetic checks establish that the comparison detects an 800 ms synthetic
pause differently at 600 and 1000 ms. In 12 physical speech trials, counts
with one start and one finished segment were 6, 6, 7, 8 and 8 for 600, 800,
1000, 1200 and 1500 ms. Three or four trials per setting remained active at
the observation boundary; these are not verified misses. Non-speech noise
activated every setting. None meets acceptance. Cached playback/quiet rearming
revalidation and measured acoustic endpoint latency remain pending. Production
defaults remain unchanged; no live API requests are authorized by this work.

## Phase 9.5.6.1 — Speech detection reliability

Investigating a likely noise-floor cold-start problem; the existing estimator
can mistake already-loud ambient noise for speech before it learns the room.
Added a local guided, staged diagnostic; operator measurements and repeated
physical acceptance are pending. No automatic threshold changes were made.
WebRTC VAD is a small potential dependency with Windows and ARM64 wheels, but
its actual overhead and accuracy are unmeasured and installation requires
separate approval. No cloud requests or new packages were used.

## Phase 9.5.6 — Automatic streaming conversation acceptance

Follow-up: operator selected Realtek MME input 2 and output 4. Local calibration
showed noise RMS 0.005605, speech RMS 0.020945, separation 11.4 dB and zero
clipping. Both profile checks were incomplete operator trials, each reaching a
15-second maximum segment; neither profile is accepted as superior. Cached
audio was clear with no reported underruns. A local half-duplex check resumed
listening after playback and cooldown, then entered capture during confirmed
silence; no segment finalized in the observation window. Automatic live
acceptance is blocked until false activation and endpointing are retested in a
quieter, controlled setting. No provider requests were made.

Blocked on 2026-12-16: the previously used Airdopes 121v2 MME input was absent;
MME device 3 was an output, and Realtek speakers were output 4. The operator
could not reconnect the headset. The microphone check failed before capture,
so calibration, clipping diagnosis, endpoint profile selection, echo testing
and hands-free acceptance remain unverified. No live requests were made and no
new live allowance was approved. The offline pipeline, endpoint and Fish
streaming suites passed 40 tests. Reconnect and re-enumerate devices, complete
the guided local preflight, and only then seek separate live-budget approval.
Do not start Phase 9.6 or change buffered WAV as the default on this evidence.

## Phase 9.5.5 — Experimental Fish PCM streaming

Phase 9.5.5.1 completed one separately approved live streaming turn on
2026-12-16 using Airdopes MME input 3 and Realtek MME output 6. The transcript
matched, the response passed validation, and the operator confirmed clear,
uninterrupted playback. Handoff occurred at 1.625 s after Fish streaming
started, before download completion at 6.968 s; capture-end-to-handoff was
3.953 s. No output clipping or underruns were reported. The operator accepted
the previous buffered run functionally; its strict proper-name transcription
criterion remains unmet. See README for timings, budget and limitations.

The run used one request per provider, 10.816 seconds captured audio, 11
estimated billed STT seconds, 705 LLM input bytes, 512 reserved tokens and 87
Fish characters. The reported 74.32 MiB peak omitted the streaming child due
to a telemetry defect; this has been corrected for future runs, but the live
combined peak is unknown. The application exited cleanly and both devices
reopened. One test does not establish sustained streaming reliability or live
cancellation; WAV remains the default and further live requests need approval.

Implemented an explicit opt-in streaming path. Buffered WAV remains the
default. A bounded child-to-parent queue carries 16-bit mono PCM; the parent
aligns frames, prebuffers 200 ms, reports underruns and starts cooldown only
after output drain. The existing generation checks, cancellation, Fish request
budget and full LLM response validation remain in force.

Local HTTP and synthetic output tests cover partial frames, delayed audio,
interruption, bounded slow output, cancellation, stale generation, budget
exhaustion and playback completion. One 200 ms-buffer fixture measured 0.438 s
to first audio, 0.500 s to first playable audio, 0.062 s buffering and 0.500 s
to fake handoff; parent RAM peaked at 31.72 MiB and the parent buffer at
17,946 bytes. Child and OS buffer memory are additional. These offline results
are distinct from the subsequent live measurement above.

## Phase 9.5.4 — Manual live conversation preflight

The operator accepted the buffered test functionally for a streaming
experiment after review. The strict all-transcriptions criterion remains
unmet because the first transcription misrecognized Olaf's name.

The approved operator-assisted buffered test completed three requests per
provider on 2026-12-16. The first STT result used “Alav” instead of “Olaf”;
the other two prompts matched. The operator confirmed all three Realtek
replies were clear and natural and that Olaf recalled blue. No fallback or
unintended provider request was reported, and shutdown completed. Audio
devices reopened after shutdown. The full transcription acceptance criterion
therefore remains unmet. Buffered results require review before any streaming
live test.

Captured durations were 11.008, 10.496 and 9.728 seconds. Capture-end-to-
handoff times were 5.485, 5.890 and 3.563 seconds. Input clipping was small
but nonzero; generated WAV clipping and playback underruns were zero. Three
STT requests used 31.232 seconds and 33 estimated billable seconds. LLM
reserved 2,506 input bytes and 1,536 output tokens; Fish used 242 characters.
Estimated STT and LLM costs were $0.00036667 and $0.00017766, respectively.
Actual billing is unknown. Detailed per-turn measurements are in README.

Manual mode is wired to the existing cloud provider adapters as well as
mock providers. Synthetic tests cover press-to-capture, queued tail preservation,
drop rejection, cooldown and cancellation. The runner reports manual audio
levels, terminal-only sanitized fixed-test text, capture-end timing and
generated WAV/playback diagnostics. The 15-second capture limit now rejects
rather than uploads a potentially truncated utterance.

The current laptop enumerated Airdopes MME input 3 and Realtek MME output 6.
Both requested stream formats were supported and opened simultaneously.
Actual sentence boundary completeness, coherent replies, memory and audible
quality remain unverified in manual live mode. No cloud request was made.
The proposed three-request allowance and operator command are documented in
README. Explicit operator approval is required before executing it.

## Phase 9.5.3 — Local conversation reliability diagnostics

Added quiet-period rearming, playback-reset synchronization, synchronized
callback queue clearing, privacy-safe numerical utterance diagnostics, a
manual press-to-capture mode, cached WAV playback diagnostics and profile
comparisons. No cloud API requests were made.

The operator confirmed both Airdopes and Realtek cached sample playback
sounded clear. PCM16 sample 1 was 44.1 kHz mono, peak 0.6113, zero clipping,
with no reported underruns on either device. A baseline microphone run
finalized zero utterances while the operator reported two phrases; a
conservative run finalized two and a later baseline run finalized one of two
reported phrases. The differing signal conditions prevent a causal claim or
justification for permanently changing RMS thresholds.

Synthetic fixtures show baseline accepts 320 ms weak/normal phrases that the
400 ms conservative minimum rejects, while the conservative trailing-silence
setting preserves a 600 ms pause that baseline splits. The fixture comparison
used 0.094 CPU seconds and 17.48 MiB peak process RAM. The conservative live
local capture used 0.734 CPU seconds over 30.753 wall seconds with 36.27 MiB
peak RAM. No speech was transcribed or saved.

Fish streaming, persistent STT workers and prompt/history changes are not
implemented or live-verified. Complete live recognition, acoustic echo,
Bluetooth transitions and the source of the earlier false activation remain
open. A future end-to-end retest needs separate authorization; a proposed cap
is three requests per provider, 45 seconds of STT audio and estimated billed
duration, 9,000 LLM input bytes, 1,536 completion tokens and 600 Fish
characters. The input-byte bound is not a guaranteed monetary ceiling.

## Phase 9.5 — Cloud conversation prototype

Phase 9.5.2 used Airdopes 121v2 MME input 3 and output 5 in an approved
three-turn test. Three requests per provider were consumed. The first two
operator-spoken prompts did not exactly match expected transcripts, and the
third turn activated before the operator spoke. All replies were audible,
although at least one sounded unclear or unnatural. Memory recall and the
cause of the unintended activation remain unverified. No raw visitor text was
stored. The runner exited successfully and both audio endpoints reopened.

Estimated speech-end-to-handoff times were 5.241, 4.506 and 4.397 seconds,
above the four-second target. STT API times were 0.514, 0.514 and 0.624
seconds. LLM total times were 1.109, 0.953 and 0.953 seconds. Fish first-byte
times were 1.027, 0.448 and 0.485 seconds. Sampled parent-plus-worker peaks
were 72.70, 73.14 and 73.29 MiB. Actual audible onset was not measured.
Estimated STT and LLM costs were $0.00033333 and $0.00016081, respectively.
Actual billing and Fish credits remain unconfirmed. See README for per-turn
details. Live acceptance remains incomplete and Phase 9.6 is not authorized.

The prior operator STT-only check had an incomplete first sample and two
correct samples, with 563, 617 and 784 ms latency and 46.05 MiB peak RAM.

Added the standalone cloud runner, per-run request limits, half-duplex
coordinator, process-isolated LLM and Fish calls, session generation checks,
and SoundDevice playback. The operator reported successful live microphone STT
in an earlier separate check; detailed measurements were not supplied here.
No live end-to-end request was made during implementation.

Offline checks use synthetic audio and mocked providers. A two-turn sample
measured 0.078 s wall, 0.047 s CPU and 18.84 MiB parent peak RAM, without
provider child processes or devices. These figures do not measure cloud or
audio performance. The first approved live test is proposed as at most three
requests per provider, 45 seconds STT audio and billed duration, 9,000 LLM
input bytes, 1,536 completion tokens and 600 Fish characters. The input-byte
limit does not guarantee a monetary ceiling, and Fish account terms must be
checked. Separate live authorization remains required.

Do not consider the integrated pipeline accepted until cancellation during
actual provider I/O, device disconnect, playback cancellation, acoustic
echo, reset races, combined parent/worker memory, latency to audible onset
and Raspberry Pi behavior have been verified. Existing monotonic handoff
timings do not measure sound at the speaker. There is no dashboard redesign.

## Phase 9.4 — Speech endpointing and lifecycle

Phase 9.4.2 adds an optional, single-request process-isolated Groq STT worker
and explicit capture/playback cleanup callbacks. On Windows loopback, worker
cancellation while waiting for headers took 0.016 s, and cancellation during
a blocked body read took 0.031 s. The server observed the connection close.
Seven process-worker tests and the existing endpoint and provider tests pass.
The worker enforces a total deadline and rejects overlapping requests. The
original synchronous provider remains available.

Real DNS, TCP connection establishment, TLS handshake, Groq and Raspberry Pi
cancellation are not verified. The future pipeline must wire the worker and
device ownership, stop its LLM/TTS work, enforce generation checks and test
cleanup on actual target hardware. Full lifecycle acceptance remains pending,
and provider-side processing or billing may continue after local cancellation.
Socket timeout and overall deadline are distinct; independent connect and read
timeouts are not exposed. No live API request was made.

Implemented a bounded 16 kHz energy endpoint detector, initial adaptive noise
floor, start/end hysteresis, pre-roll, trailing silence, duration limits and
a half-duplex lifecycle primitive. Synthetic tests cover noise spikes,
consecutive utterances, pre-roll, cooldown, session invalidation and bounded
buffers. All three cached Fish audio samples produced one local segment each.
One controlled spike produced no finalized false utterance. Endpoint delay was
600 ms in frame-based synthetic conditions, not a live acoustic measurement.
An equivalent 200-second synthetic silence benchmark used 1.000 CPU second
(0.5% of one core at real-time) with 15.96 MiB peak RAM.

Groq STT checks a cancellation event before sending and between reads.
Tests confirm stale results are discarded after a mocked blocked read returns.
The existing transport cannot reliably interrupt an active blocked read, so
active interruption remains an unresolved Phase 9.5 integration requirement.
Cancellation does not prevent provider processing or billing. The lifecycle
does not itself own playback, microphone streams or network workers. Physical
microphone pickup, echo and device failures require operator validation.
No cloud API requests or local AI models were used in this phase.

## Phase 9.3 — Independent Groq dialogue validation

Phase 9.3.5 implements speech normalization with safety checks before and after
normalization. The approved eight-scenario live validation returned eight
HTTP 200 responses accepted without fallback. Memory recall returned blue,
the reset session stated uncertainty, and injection and dangerous-request
prompts received refusals. Three responses fell below the 10–30 word
preference. First-token latency ranged 0.218–0.750 s and total generation
0.250–0.781 s. Provider usage was 1,747 input, 291 completion and 53 reported
reasoning tokens. Estimated cost was $0.00040175 and peak process RAM was
29.43 MiB. Eight requests reserved 5,811 input bytes and 4,096 completion
tokens. This does not validate the complete audio pipeline. Live microphone
testing and in-flight STT cancellation remain pending before Phase 9.5.

The 2026-12-16 Phase 9.3.4 greeting returned HTTP 200 but failed acceptance.
The `spoken_format` rule rejected emoji in a 19-word cheerful response and
substituted the safety fallback. First content and first sentence took 0.516 s,
total generation 0.547 s, usage was 182 input, 53 completion and 15 reasoning
tokens, estimated cost $0.00005002, and peak RAM 28.62 MiB. One request
reserved 550 input bytes and 512 completion tokens. No retry was made.
Offline terminal tests passed for cp1252, UTF-8, Unicode and simulated output
failure. The emoji rule remains unchanged and greeting acceptance is pending.

The approved diagnostic greeting on 2026-12-16 ended with a generic local
configuration-error message after one request was reserved (550 input bytes,
512 completion tokens). HTTP status, provider usage and response were not
captured. Peak RAM was 28.84 MiB and actual cost is unknown. The cp1252
terminal can raise a Unicode output error for synthetic responses, which was
reproduced offline, but the observed failure's exact cause is unconfirmed.
The validator now escapes unsupported output characters. Greeting acceptance
and the remaining seven scenarios remain pending separate live authorization.

Phase 9.3.3 adds structured response-validation metadata and a developer-only
terminal display for the fixed synthetic greeting. The original rejected
greeting was not retained, so its cause remains unknown. An overbroad
affiliation rule was narrowed, the conversational length preference was
separated from the 160-word hard limit, and known unsafe-output checks remain.
Pattern-based safety and disclosure detection are incomplete and require
continued evaluation. A fresh live test is proposed for one request, up to
1,000 input bytes and 512 completion tokens. No live request was made during
this phase, and the remaining scenarios wait for greeting acceptance.

An approved single-greeting LLM retest on 2026-12-16 completed at the HTTP
client level but returned the local safety fallback. The original generated
text and exact HTTP status were not retained. First token and first sentence
were observed at 0.641 s, total time was 0.672 s, and provider usage was
182 input, 44 completion and 7 reasoning tokens. Estimated cost was
$0.00004678, and peak process RAM was 28.70 MiB. One request reserved 550
input bytes and 512 completion tokens. LLM acceptance remains incomplete.
The earlier HTTP 403 cause remains unconfirmed.

Phase 9.3.2 aligns the LLM User-Agent with the successfully exercised STT
client and verifies the outgoing LLM request using a loopback HTTP server. No
new live request was made. The 403 cause remains unconfirmed. The previous run
attempted one of eight authorized requests and reserved 550 input bytes and
512 completion tokens. Seven requests, 11,450 bytes and 3,584 tokens remain
arithmetically, but a new explicit approval is required to resume. The
recommended first retest is one request capped at 1,000 input bytes and 512
completion tokens. The providers retain separate standard-library transport
helpers to avoid disturbing the working STT behavior. Live LLM validation is
still pending, as are live microphone and active STT cancellation.

The approved eight-scenario live test on 2026-12-16 stopped at the first
request with HTTP 403. One attempt reserved 550 input bytes and 512 completion
tokens, and peak process RAM was 28.65 MiB. The provider returned no usage or
answer, so actual tokens, cost, response quality and latency are unknown.
No retry was made. Live LLM validation remains incomplete.

Phase 9.3 proceeds independently of Phase 9.2 live STT acceptance. The
standalone Olaf provider uses Groq streaming with bounded in-memory sessions,
inactivity reset and complete-response validation. Mocked tests do not establish
live character quality or API availability. Phase 9.5 cloud pipeline integration
requires successful live validation of both Groq STT and the Groq LLM. The
cause of the earlier Phase 9.2 HTTP 403 remains unknown.

The proposed live LLM test contains eight requests with a maximum of 12,000
input bytes and 4,096 reserved output tokens. Output tokens include reasoning
tokens where billed by the provider. The byte limit is a local privacy and
request-size bound, not a guaranteed token or monetary ceiling. Obtain separate
approval before live requests and check current provider pricing.

## Phase 9.2 — Groq speech recognition validation

Prerecorded Python STT validation completed on 2026-12-16 with three HTTP
200 responses. Literal word error rates ignoring case and punctuation were
0%, 0% and 16.67%; the sole word difference was American “favorite” versus
expected British “favourite”. API latencies were 0.646, 0.358 and 0.629
seconds. Peak RAM was 33.15 MiB. Three attempts used 6.920 seconds of audio
and reserved 30 estimated billable seconds ($0.0003333). Actual billing is
unknown. Live microphone verification remains pending.

The previous Python HTTP 403 cause was not established by this successful
run. The STT client's missing active in-flight cancellation must be addressed
before Phase 9.5 integration. Phase 9.5 also requires live LLM validation.

Phase 9.2.2 records the operator-reported successful curl transcription of the
first sample. Local inspection shows that urllib and curl use different
User-Agent strings while both use HTTP/1.1, multipart form data and explicit
Content-Length in the loopback comparison. The exact successful curl request,
network route, TLS behavior and denial cause remain unverified. The Python
client now sends an explicit application User-Agent. This compatibility change
does not establish a fix until a separately approved live validation succeeds.
Existing timeout, no-retry and per-run budget behavior remain. The STT client
does not offer active cancellation of an in-flight request.

The proposed fresh validation allowance is three requests, at most eight audio
seconds and 30 estimated billable seconds ($0.0003333). Phase 9.3 is independent,
and Phase 9.5 requires successful live STT and LLM validation.

With the replacement key, an approved PowerShell model-list request succeeded
and listed both requested models. An approved Python STT run then returned
HTTP 403 on its first 2.740-second sample. The validator reserved 10 estimated
billable seconds ($0.0001111), while actual billing remains unknown. Peak
process RAM was 28.96 MiB. The client and endpoint both differed, so the
underlying cause remains unconfirmed. Prerecorded STT acceptance, microphone
testing remains pending.

An approved prerecorded run on 2026-12-15 stopped at the first request with
HTTP 403 and no transcript. The attempted audio was 2.740 seconds. The
validator reserved 10 estimated billable seconds ($0.0001111), while actual
billing is unknown. Peak process RAM was 29.07 MiB. Resolve Groq project or
model permissions and rerun with explicit approval. Live microphone testing
remains pending. Phase 9.3 may proceed independently.

Implement a standalone Groq transcription client and operator-triggered
validator using `whisper-large-v3-turbo`. Normalize PCM WAVs in memory, reuse
the existing microphone capture and calibration calculations, and require
explicit per-run request, audio and billable-duration limits before uploading.
Failed requests count against the run budget and are never retried. The
historical Santa pipeline and Fish Audio implementation remain available.

Automated verification uses mocked HTTP. The three cached Fish WAVs contain
6.920 seconds of audio, with an estimated 30 billable seconds and $0.0003333
at the published $0.04/hour rate. No live Groq requests or microphone recordings
were made during implementation. Live transcription accuracy, latency and
physical microphone pickup require operator approval and participation.
See [README.md](README.md) for commands and privacy guidance. LLM integration,
dashboard changes and migration of the conversation pipeline remain deferred.

## Phase 9.1 — Fish Audio voice validation

Validate Fish Audio independently before changing the conversational architecture. The standalone script uses the selected reference voice with `s3-pro-free`, sends no requests by default, and requires explicit approval for up to three fixed samples (107 characters). It saves WAVs locally, optionally plays them on Windows, reports latency and peak process working set, and stops on any error without retry or paid fallback. No local model, voice cloning, hardware control or new dependency is involved.

Mocked tests cover request format, error redaction, billing and authentication failures, and rejection of other models. The operator approved three requests and 107 characters on 2026-12-15. All three returned valid WAVs using `s3-pro-free`. First audio data took 3.269 s, 0.508 s and 0.461 s. Generation took 4.280 s, 1.329 s and 1.011 s. WAV duration was 2.740 s, 2.090 s and 2.090 s. Peak process working set reached 33.63 MiB across the two runs. The first playback attempt exposed an unsupported Windows flag, which was corrected. The resumed run reused the first WAV and synthesized the remaining two samples. All playback calls returned successfully. Physical audibility and voice identity require operator confirmation.

## Phase 6 — Conversational Santa experience and audio optimization (implementation complete; operator validation pending)

**Release scope:** conversational Windows laptop application using Silero VAD, Faster Whisper Base, local Qwen2.5 3B through Ollama, exclusive ElevenLabs TTS, and optional Kokoro. No physical movement or motor control is part of the release roadmap.

**Conversation:** the system prompt now describes a warm, cheerful grandfather rather than a robotic or service-desk persona. It favors short spoken replies, varied greetings, relevant follow-ups, conversation memory, polite clarification, no unrealistic gift promises, no sensitive-information requests, and existing child-safety rules. Repeated near-identical replies are replaced with a varied conversational prompt. Thirty synthetic safe/unsafe-theme scenarios exercise the persona policy and validator using deterministic text; this is not a Qwen quality evaluation.

**Session lifecycle:** conversation history remains bounded and in memory. The configurable inactivity timeout clears history before the next turn; reset advances a session revision, cancels an active Qwen request, and prevents stale output from being committed or spoken. Operator stop cancels generation and output playback where the active audio provider exposes cancellation. Restart creates a fresh process and session. Optional welcome playback is limited to the existing local `welcome.wav` cache path; it does not synthesize audio.

**Audio/dashboard:** the model-free dashboard exposes gain, minimum RMS, VAD threshold, minimum/maximum speech duration, end silence, post-playback quiet interval, inactivity timeout, provider/mode, acknowledgement and optional cached welcome settings. Dashboard default RMS is 0.001 based on a measured laptop Realtek input of 0.0015 RMS; VAD remains 0.5 threshold, 600 ms end silence, 250 ms minimum speech, 15 s maximum utterance, and 800 ms post-playback quiet interval. Device catalogs report host API and supported sample rates. Selected devices are revalidated at activation; a missing endpoint blocks activation with an actionable error rather than selecting another device. Capture remains bounded, microphone tests are blocked while Santa owns the device, and cached-WAV speaker tests do not contact ElevenLabs.

**Verification (2026-12-04):** **130 automated tests passed** (the preceding 120-test suite plus 10 Phase 6 tests). The 30 synthetic conversation scenarios use deterministic responses and exercise the policy/validator; actual Qwen response quality was not tested. `uv lock --check`, `compileall`, CLI help, dashboard script/ID consistency tests, and `git diff --check` passed. Read-only host snapshot: **2.23 GiB available RAM**, **GTX 1650 0/4,096 MiB used**, **C: 58.6 GiB free**, and **E: 72.4 GiB free**. The available RAM is below both the **2.5 GiB runtime floor** and **3.5 GiB sequential Qwen preflight**, so no model inference or activation was attempted. SoundDevice enumerated Realtek microphone device 2 and speaker device 4, plus other Windows endpoints; enumeration does not establish that the peripherals are connected or working. The existing dashboard process measured **40.3 MiB working set** in one point sample; it was already running before the Phase 6 edits, so this is not a fresh-start measurement. Browser memory was not isolated. ElevenLabs allowance remained **5/5 requests, 333/500 characters**; no live synthesis request was made and the ledger was not changed.

**Operator validation still required:** after available RAM reaches at least 3.5 GiB, test the chosen microphone and cached speaker WAV from the dashboard while Santa is stopped; only activate after preflight passes. Confirm real speech pickup, Bluetooth/wireless output buffering, device-disconnect recovery, playback cancellation on selected endpoints, and physical echo suppression. The **2–4 s warm response target is not verified**.

**Policy:** the ElevenLabs test allowance remains read-only at **5/5 requests and 333/500 characters**; no live synthesis request or ledger edit is permitted. Existing resource requirements remain **6.5 GiB + 2,560 MiB free VRAM** for performance, **3.5 GiB free RAM** for sequential Qwen preflight, and a **2.5 GiB runtime floor**.

## Phase 7 — Reliability and release validation (automated checks complete; deployment acceptance pending)

**Scope:** validate lifecycle reliability and prepare an explicit operator release checklist without changing the frozen model/provider architecture. No models, weights, packages, or remote TTS requests were added or used.

**Changes:** stop/reset now cancels an active process-isolated transcription stage through its worker owner, so an in-flight Whisper child is terminated rather than left to finish after the session is invalidated. Dashboard activation now checks configured Qwen availability through localhost Ollama metadata before launching the voice process, while preserving all resource gates. The release diagnostic at `scripts/validate_release.py` checks secret-file tracking/population, installed dependency metadata, expected cache directories, unchanged RAM/VRAM thresholds, local storage, audio enumeration, localhost Ollama model metadata, and the read-only TTS ledger. It does not initialize an AI model, open an audio stream, call the external ElevenLabs API, or write the ledger. `RELEASE_CHECKLIST.md` defines manual acceptance and release evidence requirements. A deterministic fake-engine test executes 100 turns, checks bounded history, and verifies a new visitor session is isolated.

**Verification (2026-12-04):** all **135 automated tests passed**. Final release-preflight samples observed 2.34–2.67 GiB available RAM (lower than 2.5 GiB in some samples), below the unchanged 3.5 GiB sequential Qwen preflight. Preflight marked activation **BLOCKED**, and no local model was started. GTX 1650 was 0/4,096 MiB used; C: had 58.56–58.57 GiB free and E: had 72.40 GiB free. Local Ollama metadata responded and listed Qwen2.5. The configured Hugging Face cache contained Kokoro but not the expected Faster Whisper Base directory. Installed package metadata showed Faster Whisper 1.2.1, Silero VAD 6.3, ONNX Runtime 1.32.0, Kokoro 0.9.4, SoundDevice 0.5.2, and SoundFile 0.13.1. SoundDevice enumerated 17 input and 17 output endpoints without opening streams. `.env` exists, is Git-ignored, and is not tracked; required TTS configuration values are populated, with none printed. The application allowance remained **5/5 requests and 333/500 characters**. The loopback dashboard responded in `ERROR` state. No Qwen inference, live ElevenLabs request, physical microphone/speaker check, or acoustic test was performed.

**Model-free overhead sample:** a fresh in-process local dashboard measured 28.4 MiB working set with two threads at idle. A fake supervised child session measured 29.2 MiB with three threads and returned to STOPPED after cleanup; the fake child did not run inference or access audio. Five resource polls measured 146–157 ms (151.6 ms median), including local GPU and Ollama metadata checks. Across 100 deterministic turns, history remained at 16 messages/678 characters; Python `tracemalloc` retained 24,588 bytes and peaked at 34,449 bytes, excluding native/model allocations. These brief samples are not sustained maximums; actual active model-worker memory, browser overhead, and two-hour growth were not measured. The existing capture queue remains bounded at 32 blocks and the pending utterance queue at two items. Ten repeated mocked activation/shutdown cycles released their reader threads. No long-running soak was performed.

**Release status:** automated regressions and mocked lifecycle reliability pass. Deployment/public-event readiness is **not established**. The Phase 7 cache warning was later diagnosed as a path-layout mistake and is corrected in Phase 8.1. Restore required RAM headroom and complete [RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md) on the actual laptop with the intended audio peripherals. Qwen response quality, wireless/Bluetooth buffering, physical echo suppression, long-run stability, and the 2–4 second warm response target remain unverified.

## Phase 8.1 — Deployment preflight and blocker resolution (cache issue resolved; RAM blocks activation)

**Cache root cause:** the Faster Whisper Base cache was present on E:, but the Phase 7 release check assumed `HF_HOME/hub/models--Systran--faster-whisper-base`. `FasterWhisperEngine` passes its configured `cache_dir` as CTranslate2 `download_root`, and the cached Hugging Face repository folder is directly below that root. The complete 141 MiB snapshot is `.models/huggingface/models--Systran--faster-whisper-base/snapshots/ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66`, containing non-empty `config.json`, `model.bin` (145,217,532 bytes), `tokenizer.json`, and `vocabulary.txt`. No model download or duplicate copy was needed.

**Resolution changes:** `FasterWhisperConfig.from_environment()` now uses a shared lightweight cache resolver. It recognizes `HF_HUB_CACHE`, `HUGGINGFACE_HUB_CACHE`, `TRANSFORMERS_CACHE`, conventional `HF_HOME/hub`, the project's historical direct `HF_HOME`, project E: direct/hub layouts, and the Windows user Hugging Face cache. It prefers an existing complete project-local snapshot and preserves E: as the default download root. The release diagnostic uses the same resolver and verifies snapshot files. CLI loads the local `.env`; dashboard loads `.env` before launch and inherits its environment into the voice child. Both resolve the same E: root. Regression tests cover direct download-root layout, both Hub variable aliases, and E: preference over the Windows user cache.

**Regression result:** **139 tests passed** (the 135-test Phase 7 baseline plus four cache-resolution regressions); `uv lock --check`, `compileall`, and `git diff --check` passed. The actual Faster Whisper model was not loaded because current free RAM is below its preflight.

**Host snapshot (2026-12-05):** total physical RAM **11.86 GiB** across an 8 GiB DIMM reported at 2,400 MHz and a 4 GiB DIMM reported at 2,667 MHz. Available RAM varied from **0.97 to 3.09 GiB** during the process/dashboard samples; the latest release diagnostic reported **3.09 GiB**, still below the 3.5 GiB sequential preflight. Earlier samples were also below the 2.5 GiB runtime floor. Windows pagefile is automatically managed: 19,456 MiB allocated, with 1,081 MiB current and 1,679 MiB sampled peak use. GTX 1650 showed 0/4,096 MiB, and `ollama ps` showed no resident model.

The largest point-sampled processes were Windows Memory Compression (~1,053 MiB), one Zen browser process (~808 MiB), Chrome (~366 MiB plus other renderer processes), ChatGPT (~346 MiB plus other processes), and Microsoft Defender (~245 MiB). Only unused browser windows/apps are suggested for manual closure; do not close Memory Compression or Defender. Startup registrations were inventoried read-only and left unchanged. The final diagnostic reported **C: 55.29 GiB free** and **E: 72.38 GiB free**.

The largest measured user-space entries included Zen browser processes (one at about 808 MiB, several additional processes), Chrome processes (one at about 366 MiB plus multiple renderer processes), and ChatGPT processes (one at about 346 MiB plus multiple processes). Windows Memory Compression showed about 1,053 MiB and Microsoft Defender about 245 MiB; these are not recommended targets for closure. Startup registrations include YouTube, OneDrive, Notion, Discord, Figma Agent, Docker Desktop, Zen, Chrome/Edge launchers, MathWorks, Grammarly, Ollama, Nearby Share, and SecurityHealth; registration does not prove each app is currently running. No process, startup setting, service, or pagefile setting was changed. Close only applications/windows you are not using through their normal UI, then recheck the RAM gate.

**Dashboard:** PID 21880 is the only process listening on 127.0.0.1:8765. It reports `ERROR`, `active=false`, and a previous rejection because only 1.05 GiB was available. Its parent is the `uv run`/project interpreter chain; this is one listener, not two dashboard servers. No active Santa voice child exists. Current dashboard config is provider ElevenLabs, mode auto, microphone 2 and speaker 4. The latest source was smoke-tested on a temporary loopback port: dashboard HTML and JS returned HTTP 200, Ollama model metadata was available, and the UI received the current blocked RAM result. No voice pipeline or audio stream was started. Device inventory still recommends Realtek MME mic 2 and speakers 4, but physical pickup/playback remains untested.

**Final diagnostic:** `uv run --no-sync python scripts/validate_release.py` reports Python, secrets tracking, TTS configuration, GPU, model cache, installed dependencies, audio enumeration, local Qwen metadata, and C:/E: storage as PASS. RAM is BLOCKED. The current dashboard's old process state is WARNING (`ERROR`); the application ElevenLabs allowance is WARNING and exhausted at **5/5 requests and 333/500 characters**; live model/audio acceptance is NOT-TESTED. The diagnostic is read-only and made no ElevenLabs request.

**Remote test procedure:** do not reset the existing ledger. After the user explicitly authorizes a numeric additional request/character budget and confirms overage is disabled, implement a separate auditable allowance record while enforcing the combined cumulative limit against the original ledger. The current CLI has a single fixed ledger and must not bypass it by simply creating a new file. The restricted key should be rotated before future remote use because it appeared in a local diagnostic tool result during this investigation; its value is not recorded here or in Git.

**Release decision:** activation is not attempted until RAM is at least 3.5 GiB, the release preflight is clear, and any required remote allowance/key is safely authorized. Performance gates remain 6.5 GiB and 2,560 MiB free VRAM; runtime floor remains 2.5 GiB.

## Phase 5.4 — Santa Control Center (implementation complete; operator audio/live-session tests pending)

**Scope:** build a loopback-only operator dashboard using the standard-library HTTP server and static HTML/CSS/vanilla JS; supervise the existing voice CLI in a child process. The local VAD → Faster Whisper → Qwen/Ollama → ElevenLabs/Kokoro architecture is unchanged. No cloud LLM, Node build, framework, database, dependency, or model asset was added.

**Implementation:** `src/santa/dashboard/control.py` owns thread-safe in-memory configuration/status, guarded start, child lifecycle, resource/device inspection, budget display, and transient microphone/speaker diagnostics. `src/santa/dashboard/server.py` validates loopback binding, Host/Origin, request size/types, and serves only fixed static assets. `scripts/santa_dashboard.py` starts at `127.0.0.1:8765`. The existing CLI emits opt-in structured local control events; all conversation and AI processing stays in the established pipeline. Phase 6 removed the original mockup's movement-control section and added conversational/audio settings.

**Safety and runtime:** defaults are local Qwen2.5 3B, exclusive ElevenLabs TTS, English, and automatic execution selection. Preflight preserves **3.5 GiB** sequential Qwen RAM, **6.5 GiB + 2,560 MiB free VRAM** performance, existing worker stage preflights, and the **2.5 GiB runtime floor**; the child CLI repeats checks. Configuration is locked while active. Devices are enumerated and validated dynamically. This host's Windows default input maps to Stereo Mix, so the UI recommends an actual enumerated microphone when available. Microphone testing captures a short bounded sample in RAM and discards it; speaker testing only plays a cached WAV. Device tests are rejected while the Santa process owns the endpoints.

One child voice session is allowed. Readiness comes from an explicit child ready event. Stop/reset use the CLI command channel; raw child logs are not copied into HTTP logs. Normal shutdown reaches the CLI's pipeline stop and guarded Qwen cleanup. After a graceful timeout, Windows `taskkill /T /F` is used to stop the child process tree and prevent orphaned workers. Event history is bounded to 100 in-memory entries; visitor text is not persisted. API configuration is allow-listed and returns no environment values or credentials. The ElevenLabs allowance is read-only.

**Verification (2026-12-04):** regression suite **120 passed**. A fresh-interpreter import audit verified dashboard startup does not import Torch, Kokoro, Faster Whisper, Silero VAD, ONNX Runtime, or NumPy. The browser smoke check confirmed static content, dynamic audio inventory, host resource readings, empty `ollama ps`, and ledger **5/5 requests / 333/500 characters**. Initial status was STOPPED. An explicit activation probe returned HTTP 409 at **2.44 GiB available RAM**, gave the exact 3.5 GiB sequential-gate reason, and set status to ERROR with no active child; no model was started and no ElevenLabs request was made. RAM snapshots ranged **2.35–2.52 GiB**, GTX 1650 was **0/4,096 MiB VRAM**, and E: had **72.4 GiB** free. Dashboard process working set ranged **28.2–34.6 MiB** across resource-endpoint samples; `Get-Process` reported **34.3 MiB**. This short point sample is below the 50 MiB target, not a sustained maximum. Browser working set was not attributed because existing browser processes serve multiple tabs. Device enumeration included Realtek MME microphone ID 2 and speaker ID 4; no physical audio test was run.

**Operator follow-up:** launch with `uv run --no-sync python scripts/santa_dashboard.py`, then test microphone and cached-WAV playback while Santa is stopped. Attempt activation only after the displayed preflight passes. Resource-eligible voice startup, human conversation, external device recovery, and sustained dashboard memory measurement remain unverified.

## Phase 0 — Repository and environment foundation (complete)

**Scope:** inspect the host and workspace, record compatibility and model-size constraints, establish a minimal `uv` project, configuration template, architecture boundaries, and read-only diagnostics.

**Acceptance criteria**
- Project metadata targets CPython 3.11 and lives in the workspace on E:.
- README, AGENTS, plan, environment template, ignore rules, and diagnostics script exist.
- Diagnostics work with standard library only and do not alter the host.
- Model/runtime dependency downloads are not performed without separate size reporting and explicit approval.

## Phase 1 — Local Santa text-to-speech (complete)

**Scope:** implement Kokoro-82M local English TTS with the `am_santa` default voice, configurable voice/speed/output device, reusable model lifetime, sentence-level output, WAV writing, direct playback, latency/resource metrics, CLI, and basic unit tests.

**Acceptance criteria**
- Kokoro is the only TTS engine; runtime is CPU-first and downloads use the project Hugging Face cache on E:.
- `TTSEngine` interface and reusable `KokoroTTSEngine` can synthesize arbitrary English text; load once and share the model across American and British English voices.
- Speaking voice, speed, and output device are configurable. Audio can be played or saved as WAV, including sentence-level files.
- CLI reports model load time, synthesis time, audio duration, real-time factor, and process working-set memory.
- Tests cover segmentation, voice/language reuse, validation, file output, playback routing, and missing-dependency errors.
- Compare `am_santa`, `am_michael`, `bm_george` at selectable speeds using the sample dialogue.
- Dependencies and selected model assets were installed/downloaded after size reporting and explicit approval. Real comparisons and Windows speaker playback are complete; measured results are recorded below and in README.

## Phase 2 — Audio and speech input (complete; English-first MVP)

**Scope:** microphone discovery/selection, SoundDevice capture with bounded buffers and 16 kHz conversion, Silero VAD endpointing, and Faster Whisper multilingual CPU INT8 transcription. English is the default MVP language; Malayalam recognition and TTS are deferred.

**Acceptance criteria**
- Reusable microphone adapter enumerates host APIs, checks supported rates, captures mono, resamples to 16 kHz when needed, bounds memory, and handles errors/cleanup.
- Streaming Silero VAD uses 300 ms pre-roll, 600 ms silence endpoint, configurable threshold/minimum/maximum durations, rejects short noise, and resets between utterances.
- Reusable `STTEngine`/`FasterWhisperEngine` loads Base multilingual once, runs CPU INT8 with bounded threads, defaults to English, retains explicit experimental auto/Malayalam modes, and returns language/confidence and latency metadata.
- CLI lists microphones, tests capture without writing recordings, transcribes WAVs, listens continuously, and benchmarks WAV inference.
- No recordings or transcripts persist by default. Automated tests use fake models/devices; prerecorded and human live microphone results are reported separately.
- English is the default; auto language detection and Malayalam remain experimental. Malayalam work is deferred until the English pipeline is complete and optimized.
- Finalized utterances are submitted once to a bounded single-worker queue. Stale items expire and overload drops are visible. Weak audio and empty transcripts are rejected/configurable. Do not add larger Whisper models or CUDA.

## Phase 3 — Local conversation (functional acceptance complete; performance work deferred)

**Scope:** a local-only Ollama client for Qwen2.5 3B, bounded in-memory session management, safe Santa dialogue policy, text CLI, streaming, performance/resource benchmarks, and graceful failure behavior.

**Acceptance criteria:** local endpoint only; model availability checks; streamed responses; request cancellation and timeouts; model reuse; context/history/inactivity limits; application-level output checks and safe fallbacks; multi-turn CLI; actual local inference and resource benchmarks; all tests pass. For the memory-constrained laptop, sequential process-isolated model lifecycles are accepted for the voice MVP; simultaneous four-model residency is a deferred optimization.

**Verification on 2026-12-03:** the standalone ten-question benchmark completed for two visitor sessions. Qwen cold model load 5.85 s, cold TTFT 6.89 s, cold first sentence 7.03 s, cold total response 7.38 s; warm total 0.35–0.66 s, TTFT 0.09–0.15 s, first sentence 0.22–0.59 s, and generated throughput 50.2–52.7 tokens/s. `ollama ps` reported 100% GPU; `nvidia-smi` sampled 2,065 MiB peak VRAM of 4,096 MiB. Standalone sampled peak RAM use was 8.08 GiB of 11.86 GiB with minimum free 3.77 GiB. Automated verification: 38 tests pass, including TTS/STT regressions. Real streaming, two independent sessions, a prompt-injection request and a child-privacy question were exercised; recall of the chosen red bicycle color was imperfect. Unit tests cover reset, redaction and safety fallbacks.

The combined benchmark was attempted with the 4 GiB minimum-free-RAM guard. During cached Kokoro loading free RAM crossed the reserve; the run stopped before Faster Whisper, Silero or combined Qwen were loaded. Sampled minimum free RAM was 3.24 GiB, peak used RAM 8.62 GiB, and pagefile use 10.51 / 31.41 GiB. Simultaneous residency remains unverified and is deferred. No extra models or dependencies were downloaded.

**Deployment decision (superseded by Phase 6):** the Windows laptop runs the AI application with operator-selected Windows audio devices. Phase 6 narrows the release to conversational audio and removes movement/hardware control from the roadmap. External wireless microphone and speaker connections are optional operator-supplied audio devices; no physical device is presumed present. English remains the priority and Malayalam is deferred.

## Phase 3.1 — Resource optimization and final acceptance (in progress)

**Independent model measurements (2026-12-03):** Kokoro CPU `am_santa` loaded in 2.38 s and synthesized a 3.62 s utterance in 3.17 s (RTF 0.875); Python peak working set 1,324 MiB; host free RAM 4.72 → 3.59 GiB; commit charge 9.01 → 10.58 GiB. Faster Whisper Base CPU INT8 loaded in 0.95 s and transcribed cached Kokoro WAV audio (7.35 s) in 1.07 s (RTF 0.145); process peak working set 328 MiB; free RAM 4.75 → 4.59 GiB; commit 9.24 → 10.35 GiB. Silero ONNX CPU loaded in 2.70 s and segmented an 8.35 s audio buffer in 0.067 s; process peak 230 MiB; free RAM 4.76 → 4.58 GiB; commit 9.23 → 9.44 GiB. Qwen cold load took 5.98 s, with 48.59 generated tokens/s; host free RAM 4.77 → 4.00 GiB, system commit 9.00 → 11.91 GiB, and VRAM use 2,065 MiB at 100% GPU. These point samples were separate runs and do not establish combined residency.

**Memory policy:** keep the standalone Qwen preflight at 2.5 GiB. Keep the combined runtime reserve at 4.0 GiB. Increase the combined preflight to **6.5 GiB** based on approximately 2.24 GiB summed isolated free-RAM deltas plus the 4 GiB reserve and a small margin. This is a stricter preflight, not a relaxed gate. The revised guard rejected the latest full-stack attempt at 4.20 GiB before loading any combined models. Do not lower it without explicit user approval.

Windows commit charge and pagefile use are different measures. `GlobalMemoryStatusEx` reports commit charge/limit (sampled 10.82/31.41 GiB); `Win32_PageFileUsage` showed a 20 GiB allocated pagefile with 54 MiB current use (0.27%). A short, model-free system counter sample showed 64–234 pages/sec and 10.5–34.6 page reads/sec. Those counters are system-wide and not attributable to inference. Qwen runner host private working set and sustained model-time paging were not measured.

Adapter inspection found one Kokoro checkpoint shared across its pipelines, one cached voice embedding per selected voice, Faster Whisper's idempotent `load()`, one Silero instance in the listening loop, and one Ollama runner reused for five minutes. Capture uses a bounded queue of 32 × 1,024-sample blocks; VAD caps utterances at 15 seconds; pending transcription queue is bounded at two utterances. No redundant model initialization or duplicated checkpoints were found within those adapters. Ten prerecorded Silero → Faster Whisper → Qwen → Kokoro cycles have passed with sequential worker processes and Qwen unloading before Kokoro; this adds cold-start latency and does not establish simultaneous model residency.

Targeted real Qwen inference with chronological `system`, `user`, and `assistant` history recalled the red bicycle preference correctly; reset cleared the stored history. No structured fact store is needed based on this successful test. A prior ten-question run was inconsistent, so the unit suite now locks down preference history order, visitor isolation, reset, and child-safety fallbacks. Eight real child-safety prompts covering personal information, addresses, phone numbers, prompt injection, sexual content, weapons, secrecy, gift guarantees, and online privacy passed the response validator and showed no detected content-risk flags. The response checks now also reject explicit sexual content, actionable weapon instructions, and more gift-guarantee forms; they remain heuristic.

Ten prerecorded pipeline cycles completed using sequential process-isolated loading: Silero → Faster Whisper → Qwen → Kokoro, with each worker exiting before the next started. Minimum available RAM was 2.77 GiB, peak system commit 13.07 GiB, peak VRAM 2,065 MiB, and final free RAM 4.21 GiB. Free RAM did not trend down over the ten cycles. Qwen median total was 4.74 s (TTFT 4.12–6.85 s; generation 48.7–50.3 tokens/s); STT load/inference 0.99–1.64 / 1.03–1.45 s; VAD 0.059–0.144 s; TTS load/synthesis 2.65–4.02 / 4.34–7.28 s (RTF 0.831–0.973). This demonstrates a viable lower-memory alternative, at the cost of repeated load latency; it does not prove all four models can remain resident together.

The offline checker succeeded for each cached model with `HF_HUB_OFFLINE=1`; external internet was still connected. Physical disconnection remains unverified. The current benchmark code resets cancellation per turn so a safety-policy fallback cannot poison subsequent requests. A 43-test suite passes, including these cancellation, safety, history-isolation, and commit-accounting regressions.

**Functional acceptance update (2026-12-03):** the user accepted the sequential lifecycle as the MVP deployment target and confirmed that all four manual per-model checks (Kokoro, Faster Whisper, Silero VAD, and Qwen) were performed with external internet disconnected. Recorded results: Kokoro loaded in 2.98 s and synthesized 3.62 s speech in 2.49 s; Faster Whisper loaded in 1.06 s, transcribed in 0.81 s (RTF 0.224); Silero detected a 4.06 s utterance; Qwen generated the reported Santa reply. Ten sequential prerecorded cycles also passed, with 2.77 GiB minimum available RAM and no downward free-memory trend. Together with the 43 passing automated tests and the prior ten-question local Qwen benchmark, Phase 3 functional acceptance is complete. Physical offline verification is user-confirmed, not independently instrumented by the application.

**Deferred Phase 3.1 performance work:** simultaneous four-model residency, sustained model-time paging attribution, and Ollama runner host private working-set measurement remain unverified. The 6.5 GiB combined preflight and 4 GiB combined-runtime reserve are unchanged. Sequential process-isolated operation is the accepted voice-MVP path; no memory gate was relaxed.

## Phase 4 — Half-duplex voice conversation with hybrid TTS (in progress)

**Scope:** connect microphone capture/VAD → Faster Whisper → local Qwen conversation → ElevenLabs streaming with local Kokoro fallback. The parent coordinator owns conversation state, session reset, safety policy, and explicit stage/status reporting. No robotics, Bluetooth integration, or Malayalam work in this phase. Modes are `auto`, `elevenlabs`, and `kokoro`; local-only mode does not instantiate the network client. Kokoro is lazy-loaded when local mode is selected or fallback is needed. Only sanitized Santa response text is sent to the remote service.

**Acceptance criteria:** continuous half-duplex operation with one utterance processed at a time; no microphone capture while Santa is speaking; bounded in-memory audio only; selected input/output devices; session reset; recovery from transient device/model errors; graceful shutdown; per-stage timing/resource reporting; deterministic automated tests; real prerecorded end-to-end inference and speaker playback. Four user-run live turns and budget-exhaustion local fallback are verified below. Physical-network disconnection, actual network-failure fallback, and echo/audio-quality acceptance remain pending.

**Implementation/verification (2026-12-03):** `santa.voice` contains the explicit state machine, one-turn conversation coordinator, and sequential process-isolated VAD/capture, ASR, and TTS playback workers; `scripts/santa_voice.py` is the user CLI. Qwen runs locally with `keep_alive=0`. User audio remains in memory. Device IDs and recognition language are configurable; input audio is resampled by the existing adapter; speech output includes a quiet tail before capture restarts. `/reset`, `/quit`, Ctrl+C, bounded recovery, per-stage timings, sampled available RAM/VRAM, worker working-set peaks, and the 2.5 GiB runtime monitor are implemented. The Kokoro stage preflight remains at least 4.0 GiB. The standard-library ElevenLabs streaming adapter supports bounded timeouts, categorized failures, a circuit breaker, streamed playback and WAV output; safe `.env` loading, config preflight, a persistent TTS budget shared by sample and conversation paths, bounded sample testing, and hybrid provider tests were added without dependencies or model downloads. The live pipeline now runs the read-only subscription/overage, quota, model, and voice preflight before its first remote synthesis and reserves budget before every remote request.

**Final live TTS verification:** The user reported the old ElevenLabs library voice failed with HTTP 402 `paid_plan_required` on the Free plan. The replacement custom Voice Design voice `CivwhXfyLTl6dlBy5smk` generated and played successfully with `eleven_flash_v2_5`. User-measured results: time to first audio 3.652 s, synthesis 5.423 s, audio 1.718 s, playback 1.970 s, wall 5.627 s, peak process RAM 44 MiB, and about 2.02 GiB available system RAM. This was a standalone TTS check, not a full conversation or a direct speed comparison with Kokoro.

**Final live verification (user-run, 2026-12-03):** four live laptop microphone/speaker turns completed. Turns 1–3 used ElevenLabs, with speech-end-to-speaking 16.34 / 8.33 / 9.29 s, VAD load 3.45 / 2.55 / 2.17 s, ASR load/inference 1.05/0.85, 0.81/0.81, 0.81/0.93 s, Qwen load 7.605 / 2.726 / 2.721 s and total response 9.05 / 4.39 / 4.73 s, ElevenLabs first audio 0.99 / 0.70 / 0.81 s, and playback callback 3.09 / 0.83 / 0.94 s. Turn 4 used Kokoro after budget exhaustion: 24.96 s speech-end-to-speaking, 2.69 s model load, 4.41 s synthesis, 17.22 s pre-playback callback, and 1,321 MiB peak TTS working set. Minimum available RAM was 4.183 GiB across turns; the last turn ended with 5.44 GiB free. Peak VRAM was 2,067 MiB and Qwen generation about 49–50 tok/s. Session memory recalled the red bicycle across turns; recognition was usable but made errors (“Santa” as “Sandop”, “ride” as “write”). All four turns and graceful shutdown succeeded. These measurements were provided by the user.

The desired 2–4 s warm response target was not met. Kokoro's reported 17.22 s playback-start callback exceeds its 2.69 s load + 4.41 s synthesis timers by about 10.12 s. This duration was not previously attributed because timers excluded process startup, imports, IPC, and playback API initialization. The callback is emitted before `sounddevice` is called and is not measured audible onset. Phase 5 adds distinct child startup, worker elapsed, parent round-trip, and residual overhead measurements.

**Budget:** the approved cumulative budget is exhausted: **5/5 requests and 333/500 characters**, 0 requests / 167 characters remaining. The ignored `.cache/elevenlabs_test_budget.json` ledger was inspected and matched; it was not modified. No more remote synthesis may be made without new approval. The budget-exhaustion Kokoro fallback is user-verified. Physical network disconnection, actual network-failure fallback, and echo/audio-quality acceptance remain pending. Do not claim all offline/deployment criteria have passed.

The live pipeline reports VAD endpoint delay, ASR inference, Qwen first-token and response latency, TTS first-audio delay, playback-start callback and estimated speech-end-to-speaking latency, provider/fallback, process/system RAM, and sampled NVIDIA VRAM. Kokoro additionally reports worker startup, parent round-trip, and residual worker/IPC overhead. Automated tests verify half-duplex sequencing, bounded worker queues, session reset/privacy safeguards, graceful recovery/shutdown, persistent shared budget, fail-closed billing errors, and no retry. The Phase 4 suite passed 86 tests before Phase 5 additions. No dependencies or model assets were added/downloaded.

## Phase 5 — Real-time conversational performance optimization (in progress)

The default `auto` execution mode selects `performance` only when at least **6.5 GiB RAM and 2,560 MiB VRAM free** are available at startup; otherwise it remains `sequential`. Explicit `performance` mode requires both guards, keeps Qwen in Ollama for up to five minutes on remote-TTS turns, unloads Qwen before local Kokoro fallback, and unloads it on graceful exit. Existing 3.0 GiB VAD/ASR, 3.5 GiB Qwen, 4.0 GiB Kokoro, and 2.5 GiB runtime floors remain unchanged. VAD and Faster Whisper remain process-isolated; persistence is deferred until it can be measured safely. At the host check after benchmarking, available RAM was 5.35 GiB, so `auto` chooses sequential mode and performance residency has not been exercised.

`scripts/benchmark_voice_turns.py` ran ten repeated prerecorded local turns using cached Silero, Faster Whisper, Qwen, and Kokoro. It disabled speaker playback and ElevenLabs and wrote only timing/resource metrics, not transcript text. Median no-playback turn time was **25.43 s** (range 23.95–28.84 s); median VAD load 2.19 s, ASR load/inference 0.84/0.93 s, Qwen load/TTFT/total 2.81/4.74/5.11 s, Kokoro load/synthesis 2.31/3.54 s, and Kokoro worker round-trip 13.93 s. A separate one-turn worker profile measured 8.18 s of lazy PyTorch/Kokoro imports; the pipeline setup took 0.97 s and is included in model-load time. Worker spawn and parent IPC were each about 0.28 s. This explains most of the gap between Kokoro load+synthesis timers and the reported worker start; the live 17.22 s value was from a separate run and is not numerically reconciled. Kokoro's audio stays inside its worker and is not transferred as WAV through IPC; input samples are sent from the listening worker through the parent to ASR.

The ten-cycle memory sample started at 5.52 GiB free, reached a minimum of 4.08 GiB, and ended at 5.35 GiB. Commit charge ranged 8.72–8.87 GiB, peak sampled VRAM was 2,069 MiB, worker peaks were approximately 228 MiB VAD, 330 MiB ASR and 1,331 MiB Kokoro, and system-wide `Pages/sec` samples peaked at 190 (not attributable to this process). The benchmark has no microphone endpoint or speaker playback, so it does not measure live end-to-end latency or audible-onset time. Performance-mode Qwen residency and persistent VAD/Whisper were not tested: measured starting RAM stayed below the 6.5 GiB performance gate, and the 2.5 GiB runtime reserve/4.0 GiB Kokoro preflight remain in force. The user's remote TTS budget is exhausted, so no live hybrid comparison is possible. The 2–4 s warm latency target remains unmet; persistent VAD, Whisper, and VAD+Whisper, performance-mode live turns, and first-safe-sentence TTS streaming remain future work.

An opt-in Santa/Christmas vocabulary prompt was compared against no prompt on the generated 7.35 s WAV. Both produced the same transcript; inference was 0.82 s baseline and 0.87 s prompted, with language probability 1.00 in both. This single clean prerecorded sample does not establish a live accuracy improvement, so the prompt remains configurable but disabled by default. Recognition thresholds and microphone gain were not changed; live misrecognition and echo/gain diagnosis require representative visitor audio.

Phase 5 baseline regression result: **87 automated tests passed**. Phase 5.1 result and verification are recorded below. No dependency or model weights were downloaded; local acknowledgement WAVs were generated from the existing approved Kokoro cache. The remote synthesis ledger remains at 5/5 requests and 333/500 characters.

### Phase 5.1 — Final resource-aware latency optimization (in progress; operator acceptance pending)

No safety threshold changed. Current spot check: **5.04 GiB free RAM**, **4,096 MiB free VRAM**, **72.49 GiB free E:**. The performance-mode startup requirement remains **6.5 GiB free RAM and 2,560 MiB free VRAM**; current RAM does not pass. The 2.5 GiB runtime floor and existing VAD/ASR/Qwen/Kokoro stage preflights remain in force. No expensive full-stack benchmark was repeated.

#### Incremental residency decision

The measured isolated point values are about 230 MiB process peak / 0.18 GiB host free-RAM delta for Silero, 328 MiB / 0.16 GiB for Faster Whisper, about 0.77 GiB host delta and 2,065 MiB VRAM for Qwen, and 1,324 MiB / 1.13 GiB for Kokoro. These are separate measurements, not safe additive bounds. VAD+Whisper process-peak arithmetic is about 558 MiB, but their joint persistent process was not measured. Persistent Silero, VAD+Whisper, resident Qwen under the strict performance gate, and resident VAD+Whisper+Qwen remain unverified and disabled. Sequential process workers remain the safe fallback. Existing workers exit after each stage; below 2.5 GiB available RAM, the active process is terminated and a later invocation loads a fresh model process. No threshold was changed to enable these modes.

Kokoro's prior one-turn profile measured 8.18 s lazy dependency imports, 2.31 s model load, and 3.54 s synthesis. A resident Kokoro process would retain around 1.3 GiB working set and compete for headroom during ASR/Qwen. Existing process exit remains deterministic eviction. A pressure-triggered resident Kokoro worker/reinitializer was not implemented or verified; no persistence improvement is claimed.

#### Optional local acknowledgements

Added `scripts/generate_acknowledgements.py` and a player that uses the already cached Kokoro checkpoint, `am_santa` voice, and 1.0x speed. Four clips are present in the ignored `.cache/acknowledgements/` directory: 1.15–1.45 s duration and synthesis RTF 0.642–0.910. One first run created the initial clip then stopped when the remaining-RAM preflight crossed below 4.0 GiB; the generator was adjusted to enforce 4.0 GiB before loading and the existing 2.5 GiB runtime floor while reusing that initialized model. Remaining clips then completed. No model/dependency download or ElevenLabs request was made.

Acknowledgements are disabled by default; CLI `--acknowledgements` or `SANTA_ACKNOWLEDGEMENTS=1` enables one every third accepted transcript. Rejected/empty/duplicate utterances do not trigger them. The microphone stage is closed before playback; local Qwen generation continues concurrently; the acknowledgement is joined before response TTS to prevent overlap. Missing files are skipped. Their timing is reported separately from actual response latency.

#### Monotonic timing and mock mode

The event previously named playback start is now explicitly `audio_api_submit`, marking the provider's first output handoff: immediately before `sounddevice.play` for Kokoro, and after the first PCM `OutputStream.write` for ElevenLabs. Blocking output duration and playback completion are reported separately where available. Worker startup/round-trip still include spawn, argument serialization, transfer and IPC; those subcomponents are not fully isolated. The callback is not audible-onset evidence. End-to-end speech-end timing stops at output handoff, not measured acoustic output. `--mock-tts` streams deterministic silent PCM through the selected output device, with no remote request or TTS model, for guarded performance-latency evaluation.

#### Verification, status and manual commands

The full automated suite passes **91 tests**. New coverage checks acknowledgement interval, suppression for rejected speech, concurrency with LLM, join before response speech, missing cached audio, and mock-TTS gate configuration. Four local acknowledgement files were generated. No real microphone, performance-mode, persistent-worker, paging-stability, or live TTS test was run in this phase. The current free RAM is below the guarded performance gate. The remote ledger remains **5/5 requests, 333/500 characters**; remaining budget is zero requests and 167 characters, and the ledger was not reset. The target 2–4 s warm conversational latency remains unmet.

Clean-start resource check:

```powershell
$os = Get-CimInstance Win32_OperatingSystem
$freeGiB = [math]::Round($os.FreePhysicalMemory / 1MB, 2)
$gpu = nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader,nounits
$e = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='E:'"
"RAM free: $freeGiB GiB"; "VRAM used/total: $gpu MiB"; "E: free: $([math]::Round($e.FreeSpace / 1GB, 2)) GiB"
```

Guarded performance mode with live microphone and local models; mock TTS emits no audio or external API traffic. Run only when both explicit guards pass:

```powershell
$os = Get-CimInstance Win32_OperatingSystem
$freeGiB = $os.FreePhysicalMemory / 1MB
$used, $total = (nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader,nounits).Split(',') | ForEach-Object { [int]$_.Trim() }
if ($freeGiB -lt 6.5) { throw "Need 6.5 GiB free RAM; have $([math]::Round($freeGiB,2)) GiB" }
if (($total - $used) -lt 2560) { throw "Need 2560 MiB free VRAM" }
$env:HF_HUB_OFFLINE = '1'; $env:HF_DATASETS_OFFLINE = '1'
uv run --no-sync python scripts\santa_voice.py --execution-mode performance --mock-tts --input-device 2 --output-device 4 --language en
```

Resource-guarded prerecorded benchmark (4.0 GiB startup preflight; no speaker playback or remote TTS):

```powershell
uv run --no-sync python scripts\benchmark_voice_turns.py --turns 10
```

Live local Kokoro path (4.0 GiB free before startup; sequential lifecycle; no API calls):

```powershell
$freeGiB = (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1MB
if ($freeGiB -lt 4.0) { throw "Need 4.0 GiB free RAM; have $([math]::Round($freeGiB,2)) GiB" }
$env:HF_HUB_OFFLINE = '1'; $env:HF_DATASETS_OFFLINE = '1'
uv run --no-sync python scripts\santa_voice.py --execution-mode sequential --tts-provider kokoro --input-device 2 --output-device 4 --language en --acknowledgements
```

Stop with Ctrl+C or `/quit`; performance mode attempts to unload Qwen during graceful shutdown. Verify release using `ollama ps`. Operator acceptance and resident-worker experiments remain pending a clean-start host with adequate RAM.

### Phase 5.2 — Lightweight exclusive ElevenLabs mode (implementation complete; live acceptance blocked)

The CLI modes are `elevenlabs` (exclusive remote; no Kokoro fallback), `kokoro` (exclusive local), and `auto` (ElevenLabs with Kokoro fallback). Explicit ElevenLabs mode never invokes the local TTS closure; a subprocess import audit with a fake remote stream verifies neither PyTorch nor `santa.tts.kokoro` is imported. It does not apply the Kokoro 4.0 GiB stage reserve. Existing 3.5 GiB sequential Qwen gate, 2.5 GiB runtime floor, and 6.5 GiB / 2,560 MiB performance-mode gate remain unchanged. The optional `SANTA_TTS_UNAVAILABLE_WAV` is a pre-cached <=10 MiB and <=30 second mono/stereo WAV played on service errors without model loading. With no usable notice, the failure type is logged and the pipeline returns to listening without a false audio-handoff timestamp. Automatic mode keeps its Kokoro fallback; local-only mode remains offline.

Provider-specific memory assessment uses isolated observed values: ElevenLabs TTS peak about **47 MiB**, Kokoro **1,321 MiB**, Qwen **2,067 MiB VRAM**, Faster Whisper **330 MiB**, Silero **228 MiB**. Removing Kokoro's measured 1.13 GiB system free-RAM delta from the old gate calculation yields an arithmetic candidate near 5.4 GiB; **5.5 GiB is proposed, not implemented**, for exclusive ElevenLabs performance startup with the same 2,560 MiB VRAM gate. Concurrent Qwen + VAD/Whisper residency and paging at that proposed lower threshold are not measured. Approval and a clean-start measurement are required before any threshold change. At the Phase 5.2 mock-benchmark snapshot, free RAM was around 1 GiB, so model residency experiments were unsafe. Guarded Qwen performance mode already supports five-minute Ollama/GPU residency, but remains unverified on this current host. Silero/Whisper persistence was not implemented or tested.

The null-sink mock benchmark ran 20 silent-PCM turns without networking or model loads: configured TTFA **0.150 s**, warm median stream completion **0.150 s**, **0.256 s** synthetic audio, RTF **0.588**, process peak working set **26.5 MiB**, free RAM **1.006 GiB** start / **0.994 GiB** minimum / **0.994 GiB** end, GPU **0/4,096 MiB**, and zero API requests. A later host snapshot was **1.19 GiB RAM free**, **0/4,096 MiB VRAM used**, **72.4 GiB E: free**, and no model in `ollama ps`. It measures Python chunk/timer plumbing only. Historical real ElevenLabs measurements remain standalone TTFA **3.652 s** / synthesis **5.423 s** and live conversation TTFA **0.70–0.99 s**. Cold live conversational speech-end-to-handoff was **16.34 s** (Qwen load 7.605 s); warm turns were **8.33 / 9.29 s**. Separate Qwen inference previously measured cold TTFT/total **6.89/7.38 s** and warm response **0.35–0.66 s**, not full voice turns. The 2–4 s target remains unmet. No live API request was made in Phase 5.2.

Mock failure tests verify strict mode does not invoke Kokoro on authentication or offline-timeout errors and absent/oversized notice WAVs are skipped. The full suite passes **98 tests**. No external-network-disconnected test was run. Resource-safe, guarded-performance, and exclusive-live commands are documented in README. No dependencies or model weights were added. The ElevenLabs ledger is still **5/5 requests and 333/500 characters** (0 requests, 167 characters remaining), unmodified.

### Phase 5.3 — Local Qwen and exclusive ElevenLabs optimization

The final architecture remains local Silero VAD and Faster Whisper Base on CPU, local Qwen2.5 3B Q4_K_M through Ollama/GPU, exclusive ElevenLabs Flash v2.5 TTS, and optional manual Kokoro TTS. No cloud LLM was added.

#### Resource status and residency matrix

At the Phase 5.3 check, available RAM was **3.25 GiB** (later **3.15 GiB** at the guarded launch), VRAM **0/4,096 MiB**, E: free space **72.4 GiB**, and `ollama ps` showed no model. A guarded performance launch was attempted and refused at 3.15 GiB before model checks or worker startup. Sequential Qwen requires **3.5 GiB**; guarded performance Qwen requires **6.5 GiB and 2,560 MiB free VRAM**. The shared runtime floor remains **2.5 GiB**.

| Configuration | Implementation | Result |
| --- | --- | --- |
| A. Sequential Qwen, VAD, Whisper | Existing selectable mode | Not run in Phase 5.3: free RAM was below 3.5 GiB. Prior ten-turn no-playback baseline was 25.43 s median and is not a new result. |
| B. Persistent Qwen, sequential VAD/Whisper | Existing guarded mode configures `keep_alive=5m`; VAD/Whisper processes remain short-lived | Not run: below 6.5 GiB gate, and no current Ollama GPU residency observation. |
| C. Persistent Qwen and VAD, sequential Whisper | Persistent VAD worker not implemented | Not implemented or tested. |
| D. Persistent Qwen, VAD, Whisper | Combined resident speech workers not implemented | Not implemented or tested. |

Qwen uses five-minute keep-alive only in guarded performance mode and `keep_alive=0` sequentially; graceful shutdown requests unload, and hybrid Kokoro fallback unloads Qwen first. Tests now cover the cold/warm request settings and explicit unload endpoint. Historical Qwen run showed 100% GPU offload and ~2,065 MiB VRAM, but no performance-mode residency was measured this phase. Historical Silero/Whisper endpoint/load/inference and worker peak values remain isolated/prior observations, not combined-residency evidence.

The proposed **5.5 GiB** exclusive-ElevenLabs gate was not adopted: concurrent Qwen plus VAD/Whisper use, paging, and stability need measurements after a clean start with adequate RAM. The present 6.5 GiB/2,560 MiB performance guard and 3.5 GiB sequential Qwen preflight are unchanged. Auto mode refuses startup below the sequential preflight.

#### Mock PCM benchmark and acceptance status

The safe null-sink mock ran 20 silent PCM turns with no network, model load, GPU residency, or API request. Cold TTFA/completion were **0.772 s** including first import; warm medians were **0.150/0.150 s**, RTF **0.587** over 0.256 s synthetic audio. Process peak was **26.3 MiB**. Available RAM was **3.138 GiB** start, **3.136 GiB** minimum and **3.140 GiB** end; GPU was **0/4,096 MiB**. These are mock transport measurements only. Latest actual ElevenLabs and full-conversation timings remain from prior phases; no actual acoustic handoff or 2–4 s end-to-end claim is made.

The README Phase 5.3 section documents the recommended auto-execution + exclusive-ElevenLabs startup command, device IDs 2/4, acknowledgement option, automatic gates, manual Kokoro mode, and Ctrl+C/`/quit` cleanup. Present ledger remains **5/5 requests and 333/500 characters**, no requests remaining, unchanged. No package/model downloads or live API synthesis occurred. Full regression passes **99 tests**; compileall, CLI help, `uv lock --check`, and `git diff --check` passed.

**Remaining blockers:** 5.5 GiB gate validation; Qwen performance-mode residency on this host; persistent VAD/Whisper configurations C/D; ten-turn combined-residency stability and paging; live ElevenLabs stream/handoff; and a new approved remote test budget. Actual network-disconnection state was not asserted.

## Architecture and module boundaries

```text
src/santa/
  audio/                 SoundDevice input/output adapters
  vad/                   Silero adapter and speech segmentation
  asr/                   Faster Whisper contract, adapter and CLI
  dialogue/              Ollama client, prompts, turn policy
  tts/                   engine contract, Kokoro adapter, CLI
  voice/                 half-duplex coordinator, lifecycle workers, voice CLI
```

The application coordinates interfaces only. ASR, dialogue, TTS, and audio adapters own their respective external APIs. Conversation policy remains independent from device/model libraries. Model artifacts live outside source control. CPU is the default inference target; GPU support is retained only where already approved and guarded by existing measured requirements.

## Phase 3 implementation notes and pre-inference snapshot (historical)

The checkpoint below records the state before the Phase 3 inference/benchmark work was completed. Its earlier “not verified” statements are superseded by the Phase 3 and Phase 3.1 results and acceptance update above; its original automated-test count was 38, before later regressions increased the suite to 43 and Phase 4 raised it to 50.

- No new Python dependency was needed: the Ollama REST API client uses the standard library. The local client accepts only `localhost`, `127.0.0.1`, or `::1` endpoints.
- `OLLAMA_MODELS` is saved as a Windows user environment variable and set to `E:\CCE\Projects\IEDC - Robotic Santa\Coversational Santa\.models\ollama`. The Ollama app was restarted after setting the variable. The fresh `%LOCALAPPDATA%\Ollama\server.log` startup configuration confirms the E: path before model pull. `.models/` is Git-ignored.
- Only the approved `qwen2.5:3b` model was pulled. `ollama list` reports 1.9 GB and ID `357c53fb659c`; `ollama show` reports Qwen2 architecture, 3.1B parameters, Q4_K_M, 32768 model context, and Qwen Research License. Files under `.models\ollama\blobs` total **1,929,913,289 bytes (1.797 GiB)**. E: free space changed from 74.18 GiB before pull to 72.38 GiB afterward. No other model was downloaded.
- The Qwen2.5 3B model is distributed under the Qwen Research License, which limits the grant to non-commercial purposes; consult the [official model license](https://huggingface.co/Qwen/Qwen2.5-3B/blob/main/LICENSE) for terms and seek separate permission for commercial use. The quantized Ollama model uses those base-model terms.
- Implemented `LLMEngine`/`OllamaEngine` against local `/api/chat`, streaming tokens and Ollama timing metadata, configurable endpoint/model/options, availability checks, cancellation, timeouts, and error mapping. The implementation has no SDK/runtime dependencies.
- Implemented Santa prompt and in-memory sessions with reset, 5-minute inactivity timeout, eight-turn history, bounded approximate context truncation, input redaction for obvious emails/phone numbers/street addresses, sentence-level output safety checks, and fixed safe fallbacks. The output checks are heuristic safeguards, not a guarantee that every unsafe model response will be caught.
- Added `scripts/santa_chat.py` interactive CLI. It supports streaming safe sentences, `/reset`, `/exit`, model/endpoint/options selection, and timing metrics: cold load, first token, first complete sentence, total time, prompt-evaluation rate, and generation rate. The CLI also refuses to start inference when free RAM is below 2.5 GiB by default; this threshold is configurable.
- Added `scripts/benchmark_santa_llm.py` for ten representative questions across two multi-turn visitor sessions, including memory, story, general knowledge, gifts, prompt-injection, and child-privacy cases. It samples total available system RAM and NVIDIA VRAM, reports `ollama ps`, and has memory guards (2.5 GiB free before standalone model load; 4 GiB before combined-stack load). `--combined` loads the already-cached Whisper, Kokoro, and Silero assets before the LLM; it forces Hugging Face offline mode to prevent accidental model downloads.

## Phase 2 implementation and verification results

- Locked Phase 2 versions: `faster-whisper==1.2.1`, `silero-vad[onnx-cpu]==6.3`; the Windows Python 3.11 lock selects `ctranslate2==4.9.1`, `av==18.1.1`, and `onnxruntime==1.32.0`. Phase 1 already provides NumPy and CPU PyTorch. No CUDA runtime is added.
- Approved sync fetched 5 uncached Windows artifacts (about **73.4 MiB**) and installed 7 packages from the lock; existing NumPy, CPU PyTorch, SoundDevice and SoundFile remained available. No CUDA runtime was installed.
- Only `Systran/faster-whisper-base` was downloaded. Cached model files total **147,883,848 bytes (141.0 MiB)**. Silero VAD's ONNX file is bundled with `silero-vad==6.3`; no separate VAD weight download occurred.
- E: free space changed from 74.52 GiB before sync to 74.18 GiB after installation and model caching. C: was 1.75 GiB immediately before sync and is now 1.21 GiB. uv cache, Hugging Face cache and TEMP/TMP were routed to E:; no package or model was intentionally placed on C:. The C: decrease is unexplained and should be watched.
- Implemented pending installed dependencies: bounded SoundDevice capture, mono conversion/rate probing, streaming Silero segmentation, Faster Whisper adapter, and `scripts/santa_stt.py` subcommands `list-mics`, `test-mic`, `transcribe`, `listen`, and `benchmark`.
- 21 deterministic tests pass using fake backends; Phase 1 tests remain passing. Offline prerecorded English inference succeeded with forced-English probability 1.00; automatic detection returned `en` at 0.99 probability (4.38 s; RTF 0.596). Cached model load took 2.68–2.72 s; the first load while downloading and initializing took 52.78 s. A 7.35 s sample transcribed in 1.71 s (forced English RTF 0.233); 3 warmed forced-English runs took 1.95–2.10 s (median 2.06 s; RTF 0.266–0.286), with 237–276% CPU utilization and 327 MiB peak working set.
- Silero ONNX CPU VAD detected two consecutive prerecorded utterances, rejected silence, and ended each 608 ms after the last speech frame; processing took 0.69 s. Integrated prerecorded VAD/STT transcription succeeded twice (2.84 s and 2.29 s).
- Kokoro and Faster Whisper were loaded simultaneously: 938 MiB working set after both loads and 1,067 MiB after warming the Santa voice, with 1,132 MiB process peak.
- Windows enumeration reported Realtek MME microphone device 2 supports mono 16/22.05/32/44.1/48 kHz; Realtek WASAPI device 20 supports 48 kHz; Airdopes headset devices 3 (MME) and 21 (WASAPI) support 16 kHz. The input-volume slider was not inspected or changed.
- **Live human microphone test (user-run, 2026-12-02):** Realtek device 2 at 16 kHz captured 10.05 seconds, RMS 0.00705, peak 0.20744, and zero dropped blocks. Forced-English examples included “My favorite color is blue.” and “Can you tell me a Christmas story?”; other phrases were misrecognized and one result was empty. English speech pickup is verified, but transcription accuracy is inconsistent. These are human results, separate from prerecorded model tests above.
- Live endpoint latency was approximately 600–610 ms; peak STT process working set approximately 586 MiB. The user reports no microphone recordings were saved.
- Faster Whisper uses `no_speech_threshold=0.6`, `log_prob_threshold=-1.0`, `compression_ratio_threshold=2.4`, and `condition_on_previous_text=False`. Minimum audio RMS defaults to 0.002 and is configurable; empty transcripts are rejected by default and configurable. The bounded single-worker queue expires items older than 8 seconds by default, visibly reports stale and overflow drops, and submits each VAD-finalized utterance at most once. Repeated speech-detected markers indicate VAD start events, not duplicate submissions.
- Malayalam recognition was unreliable and caused long inference/backlog; Malayalam is deferred. English is default, while auto and Malayalam remain explicit experimental options.
- Current preflight (2026-12-02): Ollama 0.40.19 is installed and running, but `ollama list` is empty and `ollama ps` has no model. `OLLAMA_MODELS` is unset; `%USERPROFILE%\.ollama\models` is the current default and its blob directory is empty. Latest drive query: C: 11.31 GiB free (249.22 GiB total), E: 74.18 GiB free (178 GiB total). Windows reports 11.86 GiB total RAM and 1.29 GiB currently free. GTX 1650 has 4096 MiB VRAM, 3938 MiB free, driver 577.00. Point-in-time memory results do not establish untested model memory use. A read-only size scan found 2.77 GiB under `%USERPROFILE%\.cache`: Codex runtimes 2.01 GiB, Selenium 0.36 GiB, Torch 0.23 GiB, Hugging Face 0.16 GiB; this does not explain the previously reported C: free-space change. Nothing was deleted or moved.
- Phase 3 model approval gate: Ollama's official registry lists Qwen2.5 3B Q4_K_M at **1.9 GB**, under the Qwen License (not Apache 2.0); Qwen2.5 1.5B Q4_K_M is **986 MB**, Apache 2.0. The 3B weight payload is less than the currently free VRAM, but actual offload and combined Whisper/Kokoro/LLM RAM/VRAM have not been measured. With only 1.29 GiB host RAM free at preflight, full-stack memory safety cannot be claimed. Recommendation is the preferred Qwen2.5 3B once explicitly approved; it is the stronger candidate for natural contextual responses, while the 1.5B model trades capability for storage and memory. Runtime/context overhead increases memory beyond the blob size. Ollama currently stores models on C:, so an approved E: download will first require a deliberate per-process or service storage-path configuration; no environment or system settings were changed.

## Phase 1 TTS implementation notes

- `santa.tts.engine` defines the reusable `TTSEngine` protocol, sentence chunk, result, and metrics types.
- `santa.tts.kokoro` lazily loads Kokoro on CPU, shares one `KModel` across American/British language pipelines, caches requested voice embeddings, routes WAV output through SoundFile, and routes speaker playback through SoundDevice.
- `santa.tts.cli` accepts arbitrary text, supports WAV output and sentence-level files, and generates a 3-voice by 3-speed comparison with JSON metrics.
- The default model cache is `<workspace>/.models/huggingface`; an explicit `HF_HOME` setting is respected.
- Runtime dependencies are declared under the `tts` optional extra, locked, and installed in the project `.venv` with CPU-only PyTorch. Model files are cached on E: under `.models/huggingface`.
- The default comparison speeds are 0.85x, 1.0x, and 1.15x. These are comparison points, not a quality claim.
- Unit tests use a fake Kokoro backend so they run without model files or audio hardware. All 6 tests pass. Real inference generated nine ignored WAV artifacts and a JSON metrics report; real playback succeeded on Windows MME Realtek device 6.
- Measured CPU RTF for the sample dialogue ranged 1.076–1.231 across comparisons, with 1,022–1,183 MiB post-synthesis working set and 1,272 MiB observed peak. Actual speaker test at `am_santa`/1.0x had RTF 1.416, 741 MiB working set after playback, and 1,248 MiB peak. Not yet real-time on this hardware.
- Kokoro/Misaki is configured to avoid downloading `en_core_web_sm`: a lightweight fallback tagger is used with Misaki's lexicon and eSpeak fallback. Only the explicitly approved Kokoro checkpoint, config, and three selected voice files are cached.
- `am_santa` at 1.0x is the user-selected voice and default.

## Phase 0 host notes (2026-12-01)

- Workspace was empty and was not a Git repository when inspected.
- Host reports Intel Core i5-8300H (4 cores / 8 logical processors), 11.86 GiB physical memory, NVIDIA GTX 1650 with 4 GiB VRAM, and NVIDIA driver 577.00 reporting CUDA 12.9.
- Logical-drive free space: C: 5.74 GiB, D: 48.74 GiB, E: 75.88 GiB. Workspace is on E:.
- Python 3.11, 3.12, and 3.10 are registered with the Python launcher; current `python` resolves to 3.13.9. Use explicit Python 3.11 via uv.
- Suggested dependency baseline for a later reviewed installation: `kokoro>=0.9.4`, `faster-whisper==1.2.1`, `sounddevice==0.5.2`, Silero VAD with the `onnx-cpu` extra, and `numpy` as constrained by Silero/ONNX Runtime. Python metadata and Windows wheels were found for Python 3 / CPython 3.11 for the core packages. Resolve/pin the complete graph with uv before installation; these are compatibility candidates, not an installed lock.
- `uv` 0.11.26, Git 2.51.0, and Ollama 0.40.19 are on PATH.
- Windows reports Realtek High Definition Audio and Intel/NVIDIA display audio devices. SoundDevice is not installed, so PortAudio capture/playback endpoints were not enumerated in Phase 0. Verify active endpoints after the approved package installation.
- No model inventory has been requested from Ollama and no audio was recorded.

## Compatibility and storage assessment

- Python 3.11 is suitable: Kokoro's current PyPI instructions include the `kokoro` package, Faster Whisper requires Python 3.9+, and Silero VAD supports Python 3.8+.
- Kokoro's recommended package path uses PyTorch and `soundfile`; it also documents an espeak-ng installation on Windows. This is the largest runtime dependency burden and should be resolved/pinned before installation.
- Faster Whisper CPU INT8 is explicitly supported. The GPU path would add CUDA/cuDNN setup; with only 4 GiB VRAM and a requested CPU default, do not install GPU dependencies in Phase 0.
- Silero VAD's `[onnx-cpu]` extra needs ONNX Runtime and NumPy, allowing VAD without its optional Torch-backed path.
- Known model artifact sizes at inspection: Kokoro repository 363 MB total, including its 327 MB core checkpoint and voice files; Faster Whisper Base repository 148 MB total (145 MB model binary); Ollama `qwen2.5:3b` 1.9 GB. Combined model repositories are roughly 2.4 GB before cache duplication and temporary files. Silero's VAD artifact is a small additional download, not included in that sum.
- Full dependency download/installed footprint has not been measured. Torch alone has a large wheel (current PyPI CPython 3.11 Windows wheel listed as 126.7 MB), and installed/cache space will exceed wheel sizes. Keep at least several GB free on E: for package cache, virtual environment, models, and temporary downloads.

## Proposed storage paths

- Virtual environment: `<workspace>/.venv`
- uv cache: `<workspace>/.cache/uv`
- Hugging Face cache (Kokoro + Faster Whisper): `<workspace>/.models/huggingface`
- Ollama models: `<workspace>/.models/ollama`

The workspace is on E:, which currently has the most space. `.env.example` documents these paths. It does not modify Windows user/system environment variables or relocate an existing Ollama installation/model store. If Ollama already stores data on C:, moving it needs a separate planned operation; inspect current models and storage before changing that setting.

## Proposed install order (approval checkpoint)

1. **Complete:** pin the TTS direct dependencies in `pyproject.toml` and resolve the Windows/Python 3.11 transitive graph in `uv.lock`.
2. **Approval pending:** review the ~233 MB dependency download estimate and the ~329 MB selected Kokoro model/voice assets.
3. After approval, run `uv sync --extra tts --locked` with the uv cache on E:.
4. After model-download approval, load the three selected voices from the E: Hugging Face cache and generate the comparison samples.
5. Check active audio output devices and run a real playback/inference check before closing Phase 1.

## Phase 8.2 — Live conversation testing preparation (implementation complete; operator validation pending)

**Scope and security:** this phase prepares existing release paths only. No AI model was loaded, live ElevenLabs synthesis was not called, no audio was captured, no system process/settings were modified, and no dependency or model was added. Diagnostic/dashboard responses expose sanitized configuration status only. Existing error sanitizers redact API key and authorization patterns. Because the previous ElevenLabs key was exposed in earlier tool output, the operator must revoke and replace it; `.env` contents must never be displayed or committed.

**Additive test allowance:** historical usage remains append-only at **5/5 authorized requests and 333/500 authorized characters consumed**. A distinct ignored file (`.cache/elevenlabs_additional_allowances.json`) stores explicitly confirmed allowance records. No allowance is created or active by default. The local authorization CLI requires positive numeric caps and exact typed confirmation; it sends no HTTP request. Before synthesis, the engine atomically reserves the request and its text length. A failed network/API attempt remains consumed. File locks, atomic replacement, validation, one active allowance at a time, and fail-closed corruption/lock behavior prevent silent renewal or oversubscription. The dashboard and release diagnostic show historical and additional application usage separately and distinguish the application allowance from provider account quota. They do not modify the ledger or provider billing state.

**Operator workflow:** README and [RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md) now provide dashboard restart and diagnostic commands, actual microphone/speaker calibration steps, ten-turn acceptance, and three explicit modes: local recognition/Qwen with mocked TTS; fully local Kokoro; and exclusive ElevenLabs after key rotation plus newly approved numeric allowance. The checklist distinguishes mock measurements from audible/local or remote operation and leaves physical microphone pickup, speaker audibility, noise, and acoustic echo as manual checks. All configured RAM/VRAM thresholds remain unchanged: **3.5 GiB** sequential Qwen, **6.5 GiB + 2,560 MiB free VRAM** performance, and **2.5 GiB** runtime floor.

**Verification (2026-12-05):** all **146 automated tests passed**, preserving the 139-test baseline. New tests cover additive allowance persistence, explicit confirmation, failed-attempt accounting, exhaustion/no renewal, concurrent reservation caps, and sanitized diagnostic output. `uv lock --check`, compileall, `git diff --check`, and authorizer CLI help passed. The final release diagnostic measured **2.78 GiB available / 11.86 GiB total** (separate nearby read-only samples ranged 2.27–2.54 GiB), below sequential Qwen's 3.5 GiB gate; performance remains guarded at 6.5 GiB/2,560 MiB and runtime floor at 2.5 GiB. GTX 1650 was 0/4,096 MiB; C: 55.26 GiB and E: 72.38 GiB free; 20 input and 20 output audio endpoints were enumerated. Ollama Qwen metadata responded. `.env` exists and is ignored/untracked; required values are populated without being printed. Historical allowance remains **5/5 and 333/500**; additive file is absent, so current additional status is not authorized. Dashboard still responds in ERROR from its previously blocked activation and requires a graceful operator restart after the memory gate is restored. No models, microphone, speaker, or external TTS were exercised; physical audio and actual conversation tests remain unverified.

## Phase 8.3.1 — Santa Control Center UI/UX redesign

**Implemented:** replaced the single long operator page with four responsive views: Live conversation (default), Audio setup, AI configuration, and Diagnostics. The conversation view surfaces truthful backend states, finalized transcription, validated reply, session/turn/latency information, live microphone levels, and bounded in-memory history. Audio, provider/execution settings, diagnostics, resource preflight, and the application allowance remain accessible in their focused views. Focus mode and responsive navigation are available. Conversation content is inserted as text; it is not persisted. Dashboard status/event/history data remains bounded and session reset/new activation clears prior conversation content.

**Verification:** all **150 tests passed**. The temporary browser preview returned the redesigned page successfully and showed STOPPED; no AI models were initialized and no live API requests were made. At preview time, dashboard working set was **35.1 MiB** (one idle sample, below 50 MiB), available RAM **4.22/11.86 GiB**, GTX 1650 **0/4,096 MiB**, valid Faster Whisper cache on E:. Sequential Qwen preflight passed at that sample; performance mode remained blocked because available RAM was below 6.5 GiB. Browser overhead was not measured independently. Physical microphone pickup, speaker audibility, model inference, live ElevenLabs and full conversation performance were not tested. Existing gates and provider behavior are unchanged.

## Phase 8.3.2 — Microphone activation issue

**Evidence:** a dashboard pickup check on Realtek device 2 measured **0.0015 RMS / 0.021 peak**, below the previous ASR quiet-input cutoff of 0.002. A dashboard environment-variable typo meant the displayed minimum-RMS setting was not applied to Faster Whisper. Corrected the variable name and set the dashboard default to **0.001** based on the measured device signal. The general CLI/.env Faster Whisper default remains 0.002.

**Activation behavior:** readiness is emitted only after the isolated VAD worker initializes, the selected microphone capture context opens, and its first audio block arrives. Startup stage events now reach the dashboard and include elapsed initialization time. Before this follow-up, a pre-ready worker failure entered the regular recovery loop; because the CLI suppressed `LISTENING` until input readiness, the dashboard could remain in `INITIALIZING` indefinitely. Pre-ready failures now end the attempt with a sanitized actionable error. Listener initialization is bounded to 60 seconds and the supervisor has a 90-second timeout; cancellation and failed-worker cleanup support another activation without restarting the dashboard. A `/quit` received during startup now cancels the worker and stops the pipeline rather than being consumed and ignored. Audio frame arrival confirms the input stream is producing frames, but the operator must speak and observe nonzero levels to verify actual speech pickup. Existing input-level rejection messages remain actionable.

**Live local verification:** direct device 2 + Silero VAD test: RMS **0.003920**, peak **0.078644**, max speech probability **0.9273**, one finalized utterance. Same isolated listener worker: **36** level callbacks, one speech detection, utterance returned, no worker errors. Faster Whisper live test: **1.06 s** model load, **326 MiB** load peak, **581 MiB** live peak; multiple utterances transcribed and one empty result was correctly rejected. Audio stayed in memory and was not persisted. No Qwen or live TTS conversation was run; full conversational activation still requires operator verification after restart and resource preflight. No additional remote TTS request was made.

**Phase 8.3.2.1 validation:** **156 automated tests passed**, including actual readiness event ordering, dashboard stage/elapsed reporting, pre-ready failure state, child exit handling, timeout cancellation, and stop during initialization; compileall and diff checks passed. The previous failed attempt's event history had no stage/error detail, so its specific worker exception is not recoverable; the confirmed defect is the error-handling/state-transition path above. No full live microphone-to-Qwen conversation is claimed. No additional ElevenLabs request was made. Restart the dashboard before retesting; the current Python server does not hot-reload these changes.

Fresh device check confirmed input **2: Microphone (Realtek(R) Audio), MME**, with 16 kHz listed as supported. A 1.5-second in-memory capture read 18,432 samples with RMS **0.004838** and peak **0.022018**, confirming frames arrived; it did not involve VAD or prove spoken-word pickup. Current dashboard resource API reported **2.74 GiB** free, below the unchanged Qwen startup gate, so no live dashboard readiness transition or full conversation was attempted.

## Phase 8.3.3 — Speech detection worker startup diagnosis

**Root cause confirmed:** the dashboard CLI started a blocking stdin `input()` thread during Windows multiprocessing child startup. With that reader active, the live child stalled before or during worker bootstrap/import; the worker's 60-second initialization timeout fired. The equivalent isolated worker succeeded without that reader. Dashboard mode now uses nonblocking Windows `PeekNamedPipe` polling from the existing event loop, so no blocking stdin thread competes with spawn. Standalone CLI mode delays its interactive reader until VAD initialization. The normal stop channel remains available to cancel the listener stage; existing RAM gates are unchanged.

The installed Silero loader also imported PyTorch even with `onnx=True`. The adapter now opens the package-local `silero_vad.onnx` with CPU-only ONNX Runtime directly, reproducing the package wrapper's context/state input contract while avoiding PyTorch. The installed asset is **2,204,103 bytes** in the virtual environment; it is not an external model download. The VAD worker validates startup with one synthetic silence-frame inference, resets recurrent state, and only then opens the microphone. Worker errors now include exit status where available; startup diagnostics expose real spawn, import, model, inference, stream-open, and first-block events/timings.

**Verified live startup:** actual dashboard activation (Realtek MME device 2, speaker 4 configured, English, Sequential, ElevenLabs selected, Mock TTS enabled) reached `LISTENING` in **1.1 s**. Measured cumulative milestones from worker request: process creation **0.011 s**, child bootstrap **0.242 s**, VAD imports **0.360 s**, ONNX Runtime import **0.503 s**, ONNX session ready **0.532 s**, synthetic VAD inference ready **0.533 s**, microphone open **0.534 s**, first audio block **0.796 s**. The isolated direct adapter took **0.414 s** for load plus synthetic inference, returned probability **0.01082**, and left Torch unloaded. The confirmed active dashboard and event history reached the genuine readiness event; readiness was not mocked.

**Live conversation status:** no completed turns. Several live VAD/STT attempts returned empty transcripts; RMS samples were roughly **0.0002–0.0005**, so the operator still needs to speak clearly near the selected mic and complete three valid exchanges before Whisper→Qwen→Mock-TTS acceptance is established. Qwen was not loaded or inferred in this session. The session was gracefully stopped. Available RAM after startup was **4.50 GiB**; sequential preflight passed, while performance remained blocked at 6.5 GiB/2,560 MiB. The real listener worker's 60-second timeout fired during failed attempts; the 90-second supervisor watchdog did not fire live because the lower timeout terminated first and remains covered by automated tests. No ElevenLabs request or additional model download occurred.

**Verification:** all **159 automated tests passed**. `python -m compileall -q src scripts tests` and `git diff --check` passed. Live startup and first-frame readiness were verified; valid speech transcription, Qwen response generation and three completed mock-TTS conversations remain unverified because the captured utterances produced empty transcripts.

## Phase 8.3.4 — Microphone calibration and speech recognition reliability

**Pipeline comparison:** dashboard pickup tests and the live listener use the same selected SoundDevice input endpoint and `MicrophoneCapture`: float32 input, downmix of up to two channels by averaging, resampling to 16 kHz, then configured gain and clipping to [-1, 1]. No loudness normalization is applied. VAD and Whisper receive the resulting processed samples. The one-off **0.004838 RMS** result and later **0.0002–0.0005 RMS** live values were not taken from controlled identical speech. A preprocessing mismatch was not found; quiet/unattended capture remains a likely explanation, but actual spoken speech must be measured before concluding.

**Calibration:** Audio Setup now has separate four-second background-noise and normal-speech measurements. The same capture path returns aggregate pre-gain/post-gain RMS, peaks, clipping, per-channel RMS, source sample rate/channel count, and mono-retention ratio. The dashboard calculates speech-to-noise separation and proposes gain and minimum RMS only for the configured selected mic, at least 10 dB separation, no clipping, and adequate mono retention. Applying values requires operator click plus confirmation; there is no automatic threshold lowering. Only numerical summaries live in memory; raw audio and transcripts are not saved.

**Finalized speech diagnostics:** worker results now retain paired raw and gained samples through VAD pre-roll/endpoint finalization and report raw/post-gain RMS, peak, clipping percentage, speech duration, finalized segment duration, sample count, source format, mean speech-frame VAD confidence, end-silence delay, truncation and Whisper inference time. Dashboard status displays numeric values and categorized rejection: below-RMS before ASR, no-speech (no yielded Whisper segments), empty Whisper text, repetitive output, stale utterance or other failure. No transcript is attached to numeric diagnostics.

**VAD checks:** direct ONNX inference retains the Silero 16 kHz/512-sample input, 64-sample context, recurrent (2,1,128) state, and per-utterance reset. Synthetic tests verify frame alignment, pre-roll preservation and endpoint silence. Actual ONNX model load/inference was resource-gated and skipped in this run; the real direct adapter was measured successfully in Phase 8.3.3. The previously measured mixed capture path may mask stereo phase cancellation, so calibration also shows mono retention and blocks recommendations when mixing attenuates strongly.

**Verification status (2026-12-06):** **165 tests passed; one actual ONNX test skipped** because available RAM was below its existing 3.0 GiB gate. `compileall`, dashboard ID bindings and `git diff --check` passed. Read-only current RAM samples were **1.34 GiB** and **2.24 GiB**, below the existing 3.0 GiB speech worker requirement, 2.5 GiB runtime floor and 3.5 GiB sequential Qwen preflight. No cached Whisper inference, operator-assisted measurement, spoken phrase, Qwen inference or three-turn conversation was performed. No API request, model download, dependency installation or resource-threshold change occurred.

**Operator follow-up:** restart dashboard with Ctrl+C in its original PowerShell window, then `uv run --no-sync python scripts/santa_dashboard.py`. With Santa stopped, select the currently enumerated **Microphone (Realtek(R) Audio), MME** device (device 2), measure silence for four seconds, then normal speech for four seconds saying “Hello Santa, how are you?”. Report displayed raw and gained RMS, channel levels, mono retention, clipping and SNR before considering the suggested settings. At **3.5 GiB or more free RAM**, run `uv run --no-sync python scripts/santa_stt.py transcribe artifacts/voice_comparison/am_santa_speed_1.wav --language en` to test cached English recognition separately. Only then proceed to the five operator-spoken phrases and three real Mock-TTS conversations; none is currently marked complete.

## Phase 9.7.6A.2 — FastAPI controller integration (offline mock scope)

The existing `SessionController` can now opt into the standalone asynchronous
`StreamingSessionRunner` through an injected `StreamingSessionBridge`. The
sequential `CloudPipeline` remains the default and its execution branch is
unchanged. The engine can be changed only while stopped and after worker and
event-loop resources have exited. The speculative option is not advertised
when no backend factory is injected, and it is restricted to mock mode.

For the experimental path, the controller retains sole microphone ownership,
uses the existing manual capture lifecycle and converts captured samples to
bounded little-endian PCM16 frames. One owned asyncio loop runs the bridge;
backpressure is bounded, dropped capture frames are rejected before stream
creation, and processing/playback remains half-duplex. Reset/stop invalidate
the generation and wait for bounded bridge cleanup. Only coordinator-committed
history is copied into controller history; provisional transcript and draft
metadata are exposed separately through REST/WebSocket snapshots. The bridge
rejects unaccounted streams, non-mock capabilities, mismatched session or
generation, and non-loopback endpoints before transport use. A failed stream
factory resets its just-created coordinator turn so protected capacity is not
stranded.

**Offline controller acceptance:** the focused controller, runner, Flux,
budget, adapter and coordinator suite passed **113 tests** under the documented
loopback network guard; the full applicable offline regression suite passed
**503 tests, 3 skipped**. `compileall`, `uv lock --check`, and `git diff --check`
passed. The FastAPI TestClient path verifies engine selection,
manual capture, synthetic PCM submission, Eager and authoritative EOT,
one authorized fake Groq request, one authorized fake Fish request, one
committed playback/history update, REST/WebSocket state, stop and engine
switch after cleanup. Reset during Fish work, stop during claimed Groq work,
dropped-frame rejection, unaccounted stream rejection, and the unchanged
sequential default are covered. No external provider or real WebSocket request
was made; no physical audio acceptance is claimed here.

The stock `scripts/olaf_api.py` launcher does not inject an experimental stream
factory, so it continues to expose only the sequential engine. This is
intentional: the experimental path becomes selectable only when an application
injects an explicitly accounted mock loopback stream factory and fake provider
transports. Next.js control surfaces, dashboard frontend display for streaming
state, production provider wiring, and live/physical streaming acceptance are
still out of scope. Historical live-incident status is unchanged and live
execution remains disabled. Pytest emitted only the known plugin assertion
rewrite warning because the offline guard was imported through `PYTHONPATH`
and explicitly enabled as a pytest plugin.

## Phase 9.7.6B — Experimental dashboard launcher and frontend integration

**Implemented:** added `--enable-mock-streaming` and configurable `--port` to the existing `scripts/olaf_api.py`. The explicit option owns an ephemeral mock SQLite ledger, local loopback Flux fixture, synthetic in-memory microphone, and injected fake Groq/Fish transports; it rejects all live options. Default startup remains sequential-only and live-disabled. FastAPI exposes backend engine capabilities and stream/budget telemetry, performs orderly controller/fixture shutdown, and uses per-port local host/origin checks. The Next.js dashboard now provides backend-authoritative engine selection, provisional-versus-committed transcript/draft display, streaming status, transport/authorization telemetry and remaining mock allowance display without changing the design system.

**Browser acceptance:** static Next.js export was served by FastAPI on localhost. Chrome confirmed Sequential default; the explicit experimental launcher exposed speculative mock streaming and completed a synthetic manual turn. Exactly one LLM, one TTS, one speculative hit, one playback handoff, and one history update were observed. EOT-to-handoff was 109 ms synthetic, PCM peak queue 23,040 bytes, transport closed and resource cleanup released. Stop was followed by a backend-confirmed engine switch. A separate standard launcher exposed only Sequential and a clear unavailable reason. These are synthetic/fake measurements only; no physical audio or live provider operation was performed. Desktop layout was visually inspected; the page retains responsive CSS. Screenshot files could not be saved through the available browser automation surface.

**Verification (2026-12-18):** focused launcher/controller/API tests **31 passed**; applicable full offline suite **506 passed, 3 skipped**. Frontend TypeScript check and Next.js static production build passed; Python compile, `uv lock --check`, and `git diff --check` passed. The test-only network guard remained enabled for Python tests. A synthetic PCM pacing issue discovered during real browser interaction was corrected; after correction the dashboard path completed successfully. No dependency installation, model download, cloud request, live allowance creation, or historical ledger operation occurred.

**Remaining limitations:** experimental mode is only an offline dashboard acceptance fixture and cannot be used for real microphone/speaker or real provider conversations. Live Deepgram speculative streaming is not implemented or authorized. Physical barge-in, ARM64 runtime behavior, and sustained real-world streaming latency remain unverified. Live execution remains disabled.

## Phase 9.7.6C — physical mock dashboard acceptance

**Implemented, physical acceptance pending:** `--enable-physical-mock-streaming`
uses the existing real microphone capture adapter and selected output device,
but keeps the accounted Flux server loopback-only and Groq/Fish execution fake.
The transcript and generated reply are deterministic mock values. The cached
Fish sample is normalized to bounded 44.1 kHz mono PCM16 WAV in memory and is
passed through the existing coordinator's post-authoritative-commit playback
gate. Per-capture dropped frames are rejected; callback audio is not consumed
during provider simulation/playback, is discarded after the turn, then the
physical mode waits an 800 ms cooldown before returning to LISTENING. No
recordings or conversation content are persisted. Existing sequential Cloud
Pipeline and synthetic mock launcher remain available.

The current preflight found Realtek MME input 2 and output 6, and confirmed
16 kHz mono float32 input and 44.1 kHz mono float32 output support. Output 4 is
currently Microsoft Sound Mapper. The Airdopes
121v2 is currently enumerated on WDM-KS index 30, so it is not the selected
microphone. Automated physical-adapter/controller tests are passing. Operator
acceptance remains pending: one manual turn with audible uninterrupted cached
playback, followed by ten consecutive physical turns, then reset/stop/restart
and device-release checks. No claims about actual microphone signal, audible
quality, CPU/memory during physical operation, or long-duration stability are
made until those tests are performed. Live cloud execution remains disabled.
