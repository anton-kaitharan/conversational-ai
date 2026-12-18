# Cloud dashboard live-readiness checklist

## Cloud wake controller — offline mock verification complete

- [x] Mock-only controller routes candidate speech to a separately budgeted,
  accounted loopback Flux stream before the response coordinator. Final wake
  text is required before a greeting or question response can be generated.
- [x] Offline tests cover accepted and rejected candidates, immediate question
  preservation, reset/stop, dropped audio, disconnect, overflow, inactivity,
  duplicate/stale events, and wake allowance exhaustion. Full suite after
  dashboard integration: **544 passed, 1 skipped**.
- [x] Dashboard exposes an offline fixture selector while stopped, mirrors
  controller state over REST/WebSocket, displays numeric wake and allowance
  diagnostics, and prevents manual-capture or simulated-wake endpoint bypass.
- [x] UI warns that future live wake recognition may transmit candidate speech
  to Deepgram before the wake phrase is confirmed.
- [ ] Real cloud wake execution, its privacy disclosure, physical wake accuracy,
  event-site privacy review and live authorization remain outstanding.

Phase 9.7.8.2B remains offline-only. No physical wake accuracy is claimed.

## Phase 9.7.8.2C — privacy/security review

- [x] Verified the deployed cloud-wake dashboard path is mock-only,
  loopback-only, one listener per controller, and rejects live mode for
  `cloud_wake_mock` even when a generic live response factory is injected.
- [x] Verified the isolated wake candidate accepts only accounted mock-scope
  streams, requires `mip_opt_out=true`, and fails before transport if scope is
  live. Rejected candidates cannot reach response providers or history.
- [x] Documented transmitted-data scope, bystander risk, in-memory handling,
  dashboard/log boundaries, current bounded candidate/connection/queue and
  mock allowance limits, and provider retention disclosures.
- [x] Prepared a consented prerecorded-audio live Deepgram runbook with one
  request, 5-second / 160,000-byte audio limit, 30-second connection limit,
  no retries, and an estimated maximum $0.00065 at current published rates.
- [ ] Live wake is blocked: no live wake controller/runner, no purpose- and
  destination-bound authorization, no consent expiry/revocation, no emergency
  stop/revocation workflow, and no physical false-trigger or echo validation.
- [ ] Do not use `scripts/olaf_api.py --enable-live` for wake-only testing; it
  configures the general Groq/Fish response pipeline. Do not authorize or
  execute live wake until blockers above are resolved and separate approval is
  given.

See `docs/cloud-wake-privacy-security-review.md` and
`docs/live-deepgram-wake-validation-runbook.md`.

## Hands-free lifecycle — offline mock only (2026-12-18)

- [x] Manual capture remains default; automatic mode is unavailable without an
  explicitly injected wake driver and mock streaming backend.
- [x] Mock-only simulated `Hi Olaf`/`Hey Olaf` starts ten scripted automatic
  turns without per-turn capture controls.
- [x] Accounted loopback Flux and existing mock Groq/Fish coordinator commit
  one response per turn; playback handoff count is exposed separately from
  physical playback.
- [x] Inactivity reset clears bounded in-memory history and returns to wake
  mode; reset generation blocks another scripted turn; stop cleans up.
- [x] Mock dashboard live status is `live_enabled=false`; no provider requests,
  live allowances, or historical ledger records were used.
- [ ] Real local detector, capture pre-roll, actual EOT, acoustic false/missed
  wake rates, playback suppression, and physical hands-free testing are not
  verified. Do not enable real automatic mode based on the simulated control.
- [x] Frontend typecheck and static production build pass. Browser controls
  confirmed activation, ten turns, inactivity clearing, and Stop.
- [x] Full guarded offline suite: **517 passed, 1 skipped**. `uv lock --check`,
  Python compilation, and `git diff --check` pass.
- [x] Mock server working set sampled at 52.74 MiB idle and 58.39 MiB maximum
  across 61.79 seconds, with 6.75 process CPU seconds. Browser memory was not measured.
- [ ] No live cloud run is authorized by this checkpoint.

See `docs/hands-free-conversation.md` for options and the implementation
boundary. Recommended candidate: assess Porcupine after account, licensing,
privacy, phrase-quality, and target-device review. Do not install a wake
dependency or model until separately approved.

## Phase 9.7.5 — offline Flux transport acceptance

- [x] Concrete asyncio WebSocket transport uses the existing locked
  `websockets==17.4`; no package or lockfile change.
- [x] Durable streaming capability is claimed once at the connection boundary;
  mock scope is loopback-only and live scope is canonical Deepgram WSS only.
- [x] TLS verification remains enabled; proxy discovery, redirects, retries,
  and automatic reconnection are disabled. Connection, reads, writes and close
  have bounded deadlines and cleanup.
- [x] Actual client exercised against local loopback fixtures for handshake,
  binary PCM, Flux event mapping, cancellation, timeout, disconnect, redirect,
  accounting and coordinator commitment-gate behavior.
- [x] Guarded full suite: **490 passed, 3 skipped**; focused transport,
  stream-budget, adapter and integration set: **59 passed**; compilation passed.
- [x] Dashboard reports STOPPED/mock, `live_enabled=false`, manual capture,
  buffered playback, input 2, output 4 and gain 4.0. No allowances are attached.
- [ ] No external Deepgram connection was made. Live account behavior, provider
  billing, live cancellation semantics and actual audio recognition remain
  unverified; the historical Phase 9.6.3.1 incident is unresolved.
- [ ] Raspberry Pi ARM64 is compatible by pure-Python wheel metadata but has
  not been tested on hardware.

Local synthetic benchmark (10 iterations): transport construction median
**0.039 ms**, handshake **26.998 ms**, receive plus adapter mapping **1.967 ms**,
close **12.923 ms**, cancellation to reader/socket cleanup **12.540 ms**;
event delivery to coordinator dispatch **0.094525 ms** median (20 events);
Python allocation peak **364,782 bytes**; process peak working set since start
**35,540,992 bytes**; buffered PCM high water **2,560 bytes**. These do not
measure cloud or audible latency.

## Phases 9.7.4.3B / 9.7.4.4 — offline integrated acceptance

- [x] Accounted Flux fixture, exact Groq/Fish requests, durable mock claims and
  commitment gate were exercised together on disposable SQLite ledgers.
- [x] Hit: 1 LLM / 1 TTS / 1 playback. Divergence after synthesis: 2 / 2 / 1.
  Divergence before TTS: 2 / 1 / 1. Resumed and constrained-capacity final
  fallback, oversized final requests and pre-commit stream failures were tested.
- [x] Mock dashboard reported STOPPED, mock mode and `live_enabled=false`;
  historical ledger read-only table counts matched the previous snapshot.
- [x] Guarded synthetic benchmark measured fake handoff, not audible latency.
- [x] Full applicable offline regression suite: 475 passed, 3 skipped;
  Python compilation and `git diff --check` passed.
- [ ] The Python socket guard is not an OS firewall. Native bypass and
  subprocesses that remove its environment remain outside its coverage.
- [ ] A prior loopback regression accidentally reached Groq with a test-only
  credential and received HTTP 401; the endpoint default was corrected.
- [ ] Real-provider integration, bounded transport shutdown, production
  telemetry retention and the historical live-turn incident remain open.

## Phase 9.7.4.3A — durable mock authorization

- [x] Disposable mock reservations can be bound to exact request bytes and
  session/draft/provider metadata with a durable one-use HMAC capability.
- [x] Atomic invalidation competes with claim; failed fake submissions remain
  consumed. Live claim and mock claim retain distinct scope checks.
- [ ] This isolated boundary is not integrated with speculative Groq/Fish
  providers. Session owners must synchronize cancellation and invalidation.
- [ ] The historical live-turn incident is unresolved; live execution remains
  disabled. Trusted Python code is not sandboxed by this boundary.

## Phase 9.7.4.2B — offline accounted session

- [x] Mock session requires an accounted Flux stream bound to the active turn
  and generation; plain Flux is rejected at this integration boundary.
- [x] Fake stream failures before EOT invalidate speculative work and release
  unused holds; EOT/failure ordering is serialized.
- [x] Fake blocked writes cover cancellation, stop, reset and deadline.
- [ ] Real WebSocket cleanup, transport cancellation and provider billing are
  not verified; arbitrary injected transport close is not time bounded.
- [ ] Historical live incident remains unresolved; live execution stays off.

## Phase 9.7.4.2 — mock streaming accounting

- [x] Disposable mock STT allowances reserve bounded audio and connection
  duration before a one-use session-bound fake connection claim.
- [x] Accounted fake transport checks PCM bytes, generation and monotonic
  deadline and retains conservative accepted/handed metadata.
- [ ] The unwrapped fixture adapter is not a production security boundary.
  Real network transport, live scope, provider billing and crash recovery are
  not enabled or verified. The historical live incident remains unresolved.

## Phase 9.7.4.1B — offline capacity integration

- [x] Isolated coordinator uses disposable mock-scope durable holds; it does
  not authorize live transport or access the historical ledger.
- [x] Speculation cannot consume held final capacity; final fallback converts
  its held slots. Commit, stop, reset and terminal failures release unused holds.
- [ ] Crash recovery is an explicit operator procedure after verifying the
  original owner has stopped; uncertain ownership leaves the hold in place.
- [ ] Actual provider transport integration and the historical live incident
  remain unresolved. Live execution remains disabled.

## Phase 9.7.3 — mocked Flux protocol checkpoint

- [x] Dashboard process was gracefully stopped from its owning terminal
  session and restarted without live-enablement arguments.
- [x] Backend reports STOPPED, mock mode, `live_enabled=false`, microphone 2,
  speaker 4, gain 4.0. Mock mode is the only execution mode used for this
  checkpoint.
- [x] Read-only SQLite aggregate snapshot matched before and after restart:
  3 allowances, 7 reservations, 7 claims, 2 usage rows. Historical data was
  not changed.
- [x] Deepgram Flux protocol adapter runs only against an injected fake
  transport; no real WebSocket implementation or provider connection exists.
- [x] Synthetic PCM16 framing, ordering, buffer ceiling, backpressure,
  cancellation and close are covered offline.
- [x] Coordinator fails closed on unexpected pre-EOT stream closure and
  cancels private draft work; no fallback or history mutation occurs.
- [ ] Phase 9.6.3.1 incident remains unresolved; live requests remain blocked.
- [ ] Production transport, account privacy configuration, ARM64 behavior,
  live billing duration and provider-side cancellation remain unverified.

## Phase 9.6.3.1 unexpected live turn: NOT CLEARED

- [x] Preserved and inspected historical SQLite data read-only.
- [x] STT: 3 reservations / 3 claimed; LLM: 2 / 2; Fish: 2 / 2.
- [x] The second STT claim (05:26:05Z, 3,328 ms, 10 billed seconds) has no
  later LLM/TTS reservation. The ledger proves a claimed transport attempt,
  not provider completion.
- [x] Third STT claim (05:27:25Z, 10,176 ms) is followed by LLM at 05:27:27Z
  and Fish at 05:27:28Z, aligned with the alternate one-turn UI snapshot.
- [ ] Cause of the extra capture and unmatched STT attempt remains unknown:
  ledger lacks HTTP result, turn/capture correlation, generation and failure/
  cancellation reason. Operator action versus stale/duplicate UI action is
  not proven.
- [x] Offline capture guard now requires explicit generation-bound start and
  one-use finish ID; stale/duplicate actions are rejected; reconnect does not
  initiate recording; reset/stop invalidate queued capture work.
- [ ] Historical incident is not proven fixed. Keep live mode disabled.
- [x] Safe state: STOPPED, mock mode, input 2, output 4, gain 4.0.
- [ ] STT allowance exhausted (3/3); no additional request is permitted under
  the historical authorization.

Historical reservation and claim records remain unmodified. Future operational
events are bounded in-memory metadata only; transcripts, audio and response
text are never put in this event stream. Offline regression: **321 passed, 3
skipped**; frontend typecheck, static build, compileall and whitespace check
passed. No physical retest or cloud request was made.

## Phase 9.6.3 bounded live acceptance: PARTIAL PASS

- [x] One approved greeting completed across Groq STT, Groq LLM and Fish Audio.
- [x] Operator confirmed the spoken reply was audible and answered
  appropriately.
- [ ] Strict STT acceptance: the proper name was misrecognized.
- [ ] Purple detail and memory-recall turns: not validated.
- [ ] Turn/allowance accounting: unresolved extra dashboard turn and one
  unmatched STT reservation observed; source unknown.
- [x] Stopped the session and restored mock mode; microphone 2, speaker 4,
  gain 4.0 preserved.
- [ ] Live mode must remain disabled until this accounting/session transition
  is investigated and any new allowance is explicitly authorized.

Recorded ledger: STT **3/3** requests, 18,880 ms input and 31 estimated
billable seconds (no requests remain); LLM **2/3** with 1,975 request bytes,
1,024 reserved completion tokens and reported 426 input / 83 output / 15
reasoning tokens; Fish **2/3** with 199 characters / 201 UTF-8 bytes. These are
application accounting figures, not a provider invoice. One STT reservation is
not paired with a visible completed downstream pipeline. No transcript or
audio is persisted in this checklist.

Greeting metrics: capture 5.376 s; STT startup/IPC 0.533 s, STT API 1.264 s,
total STT 1.797 s; LLM API 0.781 s, total 1.141 s; Fish first audio 1.022 s,
total 2.937 s; playback handoff 0.360 s; capture-end-to-handoff 6.328 s;
total turn 13.437 s; sampled combined peak 75.57 MiB. No clipping, dropped
frames, or underruns. Operator confirmed audible/appropriate reply. STT proper
name mismatch means strict transcription acceptance failed. Handoff is not
audible onset.

## Phase 9.7.6A.1 — standalone speculative runner: offline acceptance

- [x] Matching authoritative EOT awaited the coordinator's pending commit
  task; exactly one authorized Groq attempt, one Fish attempt, one playback,
  and one history update were observed.
- [x] Cancellation during active Groq and active Fish work completed locally
  within the one-second test deadline. No uncommitted audio/history escaped;
  submitted reservations stayed consumed, unused final holds were released,
  and late fake-provider results were discarded.
- [x] Stop while the runner awaited authoritative EOT commitment was bounded;
  pending coordinator tasks and runner reader/writer tasks terminated and the
  accounted loopback socket and queued PCM were cleaned up.
- [x] A disconnect after eager EOT and before authoritative EOT failed the
  turn, invalidated speculative work, performed no fallback, and produced no
  playback/history update. No CloseStream was required after disconnect.
- [x] Pending commit failure propagates through `wait_complete`; the runner
  cleans resources and releases unused holds. Existing duplicate-EOT
  integration coverage prevents duplicate playback/history.
- [x] **85 focused** runner/Flux/budget/adapter/coordinator tests passed under
  the offline loopback network guard; full offline suite: **497 passed, 3
  skipped**. `uv lock --check`, Python compileall and `git diff --check` passed.
- [ ] FastAPI controller and Next.js engine integration remain pending.
- [ ] No live or physical speculative acceptance is claimed; the historical
  Phase 9.6.3.1 incident remains unresolved and live execution stays disabled.

Already-submitted provider operations are not remotely cancelled or unbilled
by local stop. Their committed reservations remain consumed. The offline
network guard covers Python socket APIs and is not an OS-level sandbox.

## Offline preparation: PASS

- [x] Mock-only server is the default; live mode requires `--enable-live`, a
  durable ledger, and provider-specific STT/LLM/TTS live allowance IDs.
- [x] Operator consent is explicit and interactive when each allowance is
  created. Session reset and server restart do not replenish allowances.
- [x] Each supported Groq/Fish submission reserves first and consumes a
  one-use payload-bound capability in the actual transport.
- [x] Exact provider, destination, method, model and serialized payload checks
  are enforced; redirects are refused and unsupported openers remain
  loopback-only.
- [x] STT, LLM, buffered Fish WAV and experimental Fish PCM paths are covered
  by local loopback tests. Mock allowances cannot authorize remote calls.
- [x] Session memory/reset, stale generation, cancellation, worker cleanup,
  exhaustion, and sanitized errors have offline regression coverage.
- [x] Dashboard defaults remain manual capture and buffered playback; no local
  neural models are initialized by the cloud path.
- [x] Existing physical mock acceptance remains recorded separately. It does
  not verify live recognition, responses, or provider playback.
- [x] Applicable offline regression suite: **317 passed**, with one local
  Silero inference test excluded by the test wrapper. Frontend typecheck and
  static build passed.

## Before any live session: operator authorization required

- [ ] Review and explicitly approve a fresh three-turn allowance:
  - Groq STT: 3 requests, 45,000 ms captured audio, 45 billable seconds.
  - Groq LLM: 3 requests, 9,000 serialized request bytes, 1,536 completion
    tokens reserved (512 per call).
  - Fish Audio: 3 requests, 600 validated characters, 2,400 UTF-8 bytes;
    `s3-pro-free`, configured Olaf voice.
- [ ] Create each allowance by running `scripts/olaf_authorize_live.py` in an
  interactive terminal and typing the exact consent phrase. Do not create
  allowances before approval.
- [ ] Confirm `.env` credential presence without printing values and verify
  Groq/Fish provider settings; verify server `/api/config` exposes only
  credential-presence booleans.
- [ ] Re-enumerate and select current microphone and speaker IDs. Do not assume
  old Realtek/Airdopes IDs; retain approved gain 4.0 only if that is still the
  selected/calibrated microphone.
- [ ] Start with `scripts/olaf_api.py --enable-live` plus the exact approved
  ledger and allowance IDs. Verify API reports `live_enabled=true` while
  session remains STOPPED and mode remains mock until changed in the UI.
- [ ] In dashboard settings, explicitly choose Live mode, confirm the warning,
  then manually capture one prompt at a time. Confirm before proceeding to
  subsequent turns; stop immediately on provider error, unexpected request,
  budget exhaustion, or unclear playback.
- [ ] Measure actual per-provider request counts, submitted STT duration,
  complete LLM request bytes and token usage, Fish characters/UTF-8 bytes,
  latency, and operator-confirmed audibility. Distinguish audio handoff from
  audible onset and estimates from provider billing.
- [ ] Gracefully stop after the approved test and verify allowance usage.

No live allowance has been created and no live provider request was made by
Phase 9.6.2. Application caps do not guarantee provider billing caps or
provider-side cancellation. No visitor audio or conversation text is stored in
the ledger. The trusted Python process boundary is not a sandbox against
arbitrary malicious code executing inside that process.

## Phase 9.7.0 / 9.7.2 — offline provider assessment and contract prototype

- [x] Compared Deepgram Flux, AssemblyAI, Google Cloud STT V2, and Azure
  stable Speech using the approved weighted criteria, without assigning
  unsupported numeric performance scores.
- [x] Deepgram Flux selected only as the primary candidate for future mocked
  protocol work; Azure stable Speech is the documented alternative. This is
  not a production provider selection or live adapter authorization.
- [x] Added isolated interfaces/fakes/coordinator under
  `src/santa/speculation/`; production dashboard, provider clients, audio
  adapters, and live ledger do not import or call this package.
- [x] Offline tests cover exact EOT commitment, transcript/negation divergence,
  prefix and final-segment handling, duplicate/stale events, absent stability
  metadata, explicit Flux eager-EOT/resumed-turn mapping, cancellation/reset/stop,
  buffer limits, response validation, playback/history isolation, fake provider
  failures, and atomic one-use mock-scope budget reservations for STT/LLM/TTS
  units. The fake allowance explicitly rejects live scope.
- [x] Synthetic ready-buffer handoff benchmark only. It is not conversational
  latency, audible onset, provider performance, or live acceptance.
- [x] Offline verification: **350 passed, 3 skipped**; **29** focused
  speculative contract tests; compilation passed. Latest 200-iteration fake
  handoff benchmark p50 **0.0163 ms**, p95 **0.0326 ms**, max **0.0917 ms**.
- [ ] Historical Phase 9.6.3.1 turn/STT incident remains unresolved.
- [ ] No provider adapter, dependency install, provider account authorization,
  allowance creation, or external provider call is authorized.
- [ ] Keep live execution disabled; keep sequential Groq STT and manual capture
  unchanged. Any live adapter/pilot requires separate approval after prior
  incident and release gates are cleared.

No audio, transcript, response, key, or provider data was persisted by this
prototype. Synthetic test strings and PCM are process-memory test fixtures.

**Phase 9.7.3 follow-up verification:** 367 tests passed, 3 skipped; 46
focused speculation/Flux tests passed. These are mocked protocol and coordinator
tests only. Production remains mock-only; the historical live-turn incident
still blocks live execution.

## Phase 9.7.6A.2 — controller mock acceptance

- [x] FastAPI controller can opt into the existing asynchronous runner/bridge;
  sequential remains the default and production CloudPipeline remains intact.
- [x] Engine changes require a stopped controller and released worker/loop.
  The experimental engine is unavailable unless a backend factory is injected
  and provider mode is mock.
- [x] Accounted stream validation requires mock scope, matching turn and
  generation, and a literal loopback Flux endpoint. Invalid factory output
  fails before PCM/provider submission and releases the turn's unused hold.
- [x] TestClient verifies manual captured PCM through loopback Flux, authorized
  fake Groq/Fish, authoritative EOT, exactly one playback/history commit,
  REST/WebSocket state, stop and post-cleanup engine switching.
- [x] Reset during Fish synthesis, stop during claimed Groq work, dropped
  capture rejection and unaccounted stream rejection are covered. Sequential
  mode remains the default.
- [x] Focused controller/runner/Flux/budget/coordinator suite: **113 passed**;
  full applicable offline suite: **503 passed, 3 skipped**. Compileall,
  `uv lock --check`, and `git diff --check` passed under the loopback guard.
- [ ] Frontend controls/display, stock launcher factory injection, live
  provider integration and physical streaming acceptance remain separate work.

No live provider request, allowance creation, historical ledger modification,
model load or dependency installation occurred. The loopback test guard is not
an OS firewall or a sandbox for arbitrary trusted Python code.

## Phase 9.7.6B — experimental dashboard (offline only)

- [x] Explicit `--enable-mock-streaming` launcher injects the existing bridge, local Flux fixture and fake Groq/Fish transports; standard launch remains sequential-only.
- [x] Both modes verified `live_enabled=false`; experimental fixture rejects all live options and uses an ephemeral disposable mock ledger.
- [x] Backend capability API drives selector availability. Sequential remains default; engine switch requires STOPPED and released resources; backend rejects active-session switching.
- [x] Browser acceptance against the exported frontend served by FastAPI: experimental mode selected; synthetic capture produced matching interim/authoritative text; exactly one committed history turn and playback callback; stop/resource release and switch back verified.
- [x] Standard launcher reports speculative streaming unavailable with an actionable reason.
- [x] Mock turn counts: one STT session, one LLM attempt, one TTS attempt; one speculation hit; one history update/playback. Synthetic handoff 109 ms, PCM peak queue 23,040 bytes; not representative of real conversation latency or audible onset.
- [x] Focused tests **31 passed**; full offline regression **506 passed, 3 skipped**; frontend typecheck/build, compile, lock check and diff check passed.
- [ ] Phase 9.7.6C physical mock acceptance: one physical manual turn with operator-confirmed playback followed by ten consecutive turns and lifecycle checks. Launcher is `--enable-physical-mock-streaming`; it uses fake providers and cannot authorize cloud requests. Current preflight: Realtek MME input 2/output 6 and 16 kHz mono input/44.1 kHz mono output supported; gain 4.0 retained. Output 4 is Microsoft Sound Mapper. Await operator acceptance.
- [ ] All real-provider execution, ARM64, sustained performance and physical barge-in remain unverified/out of scope. No live execution is enabled.

Chrome screenshots were inspected live; the available browser automation cannot save them as files. The local test network guard is not an OS-level firewall or a sandbox for arbitrary trusted Python/native code.
