# Conversational Santa

The experimental cloud-wake controller path is restricted to injected loopback
mock infrastructure and is not available for live provider execution. The
dashboard can select the offline fixture while stopped and shows wake attempts,
accept/reject reasons, fixture audio duration, and remaining mock allowance.
It warns that a future live wake path would send candidate speech to Deepgram
before wake confirmation. Fixture transcripts are synthetic; no physical
wake-word accuracy is claimed. See `docs/cloud-wake-assessment.md`.

## Hands-free continuous conversation: offline mock checkpoint

The experimental cloud-wake controller path is now integrated for offline
mock tests: a local energy candidate opens only a separately budgeted,
accounted loopback Flux STT fixture; only its authoritative accepted wake text
can enter the protected response path. It does not enable live Deepgram, Groq,
or Fish requests and does not prove physical wake accuracy. See
`docs/cloud-wake-assessment.md`.

The dashboard now has a **mock-only hands-free lifecycle** for acceptance:
activate once, simulate `Hi Olaf`/`Hey Olaf`, automatically run ten scripted
synthetic turns through the existing accounted loopback coordinator, then
clear in-memory visitor history and return to wake mode after inactivity (30
seconds by default). The dashboard shows wake, active, processing, speaking,
cooldown, and stop states. Manual capture remains the default and diagnostic
fallback. Reset is generation-bound; Stop releases the session.

This is not real wake-word recognition or real continuous conversation: the
wake is simulated and turn audio/transcripts/responses are fixtures. No real
microphone wake model or live provider is enabled. The offline acceptance
launcher is:

```powershell
uv run --no-sync python scripts/olaf_api.py --enable-mock-streaming --handsfree-mock --port 8768
```

Open `http://127.0.0.1:8768`, select **Hands-free · mock simulation only** in
Audio setup, activate, and use the simulated wake control. To stop, select
Stop Olaf or press Ctrl+C in the server terminal. The launcher is mock-only;
it does not accept live provider allowances.

For an optional physical audio exercise, enumerate and verify the current
device IDs first, then use the existing cached speaker sample and explicit
device selections with `--enable-physical-mock-streaming --handsfree-mock`.
For example, if input 2 and output 6 still identify the desired devices:

```powershell
uv run --no-sync python scripts/olaf_api.py --enable-physical-mock-streaming --handsfree-mock --input-device 2 --output-device 6 --gain 4.0 --port 8768
```

Activate and use the simulated wake control once. Speak naturally after
LISTENING and wait for cooldown before following up. The loopback transcript
and response are fixtures, and the wake button remains necessary until a real
local detector is approved and integrated. The cached voice is not a generated
answer. This physical route has not been operator-verified for hands-free use.

Wake technology assessment and the production blockers are in
[`docs/hands-free-conversation.md`](docs/hands-free-conversation.md). Porcupine
is the leading local candidate pending license/account review and physical
testing; openWakeWord's included pretrained models have a non-commercial
license, and continuous cloud-transcript wake detection is not recommended.
No package or model was installed or downloaded.

Offline verification on 2026-12-18: **517 tests passed, 1 skipped** under the
loopback-only network guard; hands-free tests cover one simulated wake, ten
automatic mock turns/playback handoffs, inactivity history clearing, reset
generation invalidation, and clean Stop. The running FastAPI mock server also
completed ten turns and returned to wake mode after the default 30-second
timeout. Its sampled working set was 52.74 MiB idle and 58.39 MiB maximum over
the 61.79-second run, with 6.75 process CPU seconds. Browser memory was excluded.
TypeScript, the static production build, Python compilation, `uv lock --check`,
and `git diff --check` passed. Browser controls confirmed activation, ten
turns, inactivity reset and Stop. No
physical wake detection or real speaker output is claimed.

## Phase 9.7.5 — Offline Deepgram Flux WebSocket transport

The isolated experimental Flux adapter now has a concrete WebSocket transport
using the already locked `websockets==17.4` dependency. It requires the existing
durable one-use stream authorization, permits live scope only for the canonical
Deepgram WSS endpoint, and permits mock scope only for literal loopback IPs.
Loopback tests cover handshakes, PCM/event frames, deadlines, cancellation,
redirect rejection, accounting, and the speculative commitment gate. The
transport is not connected to the production sequential dashboard pipeline.
The dashboard remains STOPPED/mock with live execution disabled. No Deepgram
request, live allowance, dependency installation, model download, or historical
ledger write occurred. See
[`docs/speculative-voice-architecture.md`](docs/speculative-voice-architecture.md)
for measurements, protocol mappings and live-test blockers.

## Phase 9.6.3.1 — Unexpected live turn investigation

The historical live SQLite ledger was inspected read-only. It contains three
STT reservations and two each for LLM and Fish; **all seven capabilities are
marked claimed**. The claims occurred at the local HTTP transport boundary,
which records an authorized submission attempt, not provider success. Numeric
records show:

| UTC time | Stage | Reserved input | Reserved output | Downstream record |
| --- | --- | ---: | ---: | --- |
| 2026-12-17 05:12:34 | STT | 5,376 ms | 10 billed seconds | LLM + Fish followed |
| 2026-12-17 05:12:36 | LLM | 996 bytes | 512 tokens | Fish followed |
| 2026-12-17 05:12:37 | Fish | 102 chars / 104 bytes | — | completed greeting observed |
| 2026-12-17 05:26:05 | STT | 3,328 ms | 10 billed seconds | no LLM/Fish reservation |
| 2026-12-17 05:27:25 | STT | 10,176 ms | 11 billed seconds | LLM + Fish followed |
| 2026-12-17 05:27:27 | LLM | 979 bytes | 512 tokens | Fish followed |
| 2026-12-17 05:27:28 | Fish | 97 chars / 97 bytes | — | different one-turn response observed |

Thus the unpaired STT reservation was a claimed STT submission attempt with no
later-stage reservation. The historical ledger does not retain HTTP status,
provider result, capture/turn ID, controller generation, or cancellation/failure
reason; it cannot establish whether that STT response failed, timed out, was
cancelled, or became stale. The later STT→LLM→Fish sequence aligns in time with
the alternate one-turn dashboard snapshot. The source of those captures
(operator action, duplicated/stale UI action, or other cause) is unproven.
No transcript/audio was added to persistent records.

**Guard improvement:** manual capture now has explicit `start` and `finish`
actions bound to the current backend generation and a random one-use capture
ID. Duplicate starts, duplicate/wrong finishes, stale-generation actions,
reconnect-only activity, and capture during provider work/playback are rejected.
Reset drains queued old-generation actions; stop invalidates the capture ID.
The frontend disables controls during start/finish handoff and sends the
capture ID only for finish. A bounded in-memory operational event list records
timestamps, generation, random turn ID, stage and sanitized reason codes—no
conversation content or credentials. This fix has offline coverage but does
not prove it caused or resolves the historical incident until retested.

The service was left **STOPPED / mock** with input 2, output 4, gain 4.0. The
historical STT allowance is exhausted; no ledger records were changed and no
cloud requests were made during this investigation. Do not resume live mode
without separate authorization and investigating the session/ledger transition.

**Offline verification:** full suite **321 passed, 3 skipped**; frontend
typecheck and Next.js 16.5.2 static production build passed; compileall and
`git diff --check` passed. No physical or live-provider retest was performed.

## Phase 9.6.3 — Bounded live dashboard acceptance (PARTIAL PASS)

One operator-approved greeting completed on the live Groq STT → Groq LLM →
Fish Audio buffered path. The operator confirmed the reply was audible and
answered appropriately. STT misrecognized the character name, so transcription
accuracy did not fully pass. Measured capture-end-to-playback-handoff was
**6.328 s**; total turn time was **13.437 s**. The handoff is not audible onset.
Capture was **5.376 s**, with **0% clipping** and **0 dropped frames**. Fish
audio was **44.1 kHz mono PCM**, **6.966 s**, with **0% clipping** and **0
underruns**. Sampled combined worker/process peak was **75.57 MiB**.

During preparation for the next requested prompt, the dashboard state changed
without a capture being started from this operator session. It showed a
different completed turn, and the durable ledger reported **STT 3/3 consumed**,
**LLM 2/3**, and **Fish 2/3**. The trigger and the extra STT reservation cannot
be attributed from retained operational metadata. The requested purple detail
and recall test therefore did not pass acceptance; conversation-memory recall
is unverified. No transcript or recording is retained here. No further live
request was made. The session was stopped and provider mode returned to mock;
input 2, output 4, and gain 4.0 remain configured. Do not resume live mode
without a separately approved allowance and investigating the unexpected
session/ledger transition.

The ledger records STT input **18,880 ms**, estimated billable duration **31 s**;
LLM reserved **1,975 request bytes / 1,024 completion tokens** and reports
**426 input, 83 output, 15 reasoning tokens**; Fish reserved **199 characters /
201 UTF-8 bytes**. Two LLM and two Fish turn metrics were observed. Estimated
Groq cost from the ledger and reported token usage is approximately
**$0.000447**; it is not provider billing. Fish Audio `s3-pro-free` cost was not
estimated. One STT reservation is not paired with a visible completed pipeline,
so provider-level success count is uncertain. Live readiness remains blocked
by the exhausted STT allowance. See `LIVE_READINESS_CHECKLIST.md`.

## Phase 9.6.2 — Live transport preparation

The dashboard can run the existing Groq STT → Groq LLM → Fish Audio pipeline
behind an explicit server-side live opt-in. The default server remains
**mock-only**: `uv run --no-sync python scripts/olaf_api.py` does not load
provider clients, create live allowances, or contact providers. Its
configuration-status endpoint reads `.env` only to report credential presence
and compatible setting booleans; it never returns credential values. The web
UI cannot select live mode unless the server was started with `--enable-live`
and all three provider-specific live allowances were supplied; selecting live
mode also requires an explicit browser confirmation.

Dashboard live submissions (isolated STT and LLM, buffered Fish WAV and the
experimental Fish PCM path) reserve against the durable SQLite ledger and
claim a one-use, payload-bound capability at the HTTP transport immediately
before submission. The transport checks provider, exact HTTPS destination,
method, model and request payload, and refuses redirects. Unsupported or
injected openers stay loopback-only. Failed and interrupted requests remain
accounted. Mock allowances cannot authorize live calls. This is an application
boundary for supported code paths, not a sandbox against arbitrary Python code
running in the trusted process.

No live allowance was created and no live cloud request was made for this
checkpoint. Its sanitized status confirms the Groq and Fish credentials are
present and configured provider IDs match; credential values were not
returned. The local FastAPI service reports `STOPPED`, `mock=true`,
`live_enabled=false`, manual capture and buffered playback. Existing physical
mock audio behavior is unchanged: manual capture, gain 4.0 for the tested
device configuration, dropped-frame rejection, microphone suppression and
cooldown. Recheck device indices after reconnecting. Buffered WAV remains the
dashboard default; experimental streaming remains optional.

**Offline verification:** 318 tests passed; one local Silero model inference
test was excluded by the offline test wrapper. Tests exercised actual provider
request serialization through loopback fixtures, reservation claiming, two
dashboard turns, conversation memory/reset, exhaustion, cancellation, worker
cleanup, redirects and retry behavior. Frontend TypeScript validation and the
Next.js 16.5.2 static build passed. Python compileall and `git diff --check`
passed. The restarted FastAPI service returns HTTP 200 for `/`; it reports
STOPPED, mock mode, live disabled, manual capture and buffered playback.
Sanitized status confirms Groq/Fish credential presence and configured
provider IDs without returning values. Loopback integration sampled combined
parent/worker peaks around 90–97 MiB; this is not an idle dashboard
measurement. No cloud endpoint was contacted, and the frontend lockfile is
unchanged.

### Proposed bounded live acceptance (not authorized or activated)

For three operator-controlled turns, the proposed application allowances are:

| Provider | Requests | Reserved input | Reserved output |
| --- | ---: | ---: | ---: |
| Groq STT | 3 | 45,000 ms captured audio | 45 billable seconds |
| Groq LLM | 3 | 9,000 complete serialized request bytes | 1,536 completion tokens (512 each) |
| Fish Audio | 3 | 600 validated characters | 2,400 UTF-8 bytes |

These are application limits, not guaranteed provider billing ceilings. Groq
lists Whisper Large v3 Turbo at $0.04/hour with a 10-second minimum per
transcription; 45 billed seconds is about **$0.00050**. Groq lists GPT-OSS 20B
at $0.17 per million input tokens and $0.36 per million output tokens. A
conservative planning estimate treating each of 9,000 serialized input bytes
as one token is $0.00204 input plus about $0.000553 for 1,536 output tokens.
The byte limit cannot guarantee a token ceiling or monetary maximum. Fish says
`s3-pro-free` is free to call, without latency or uptime guarantees. At the
current listed rates, the estimated subtotal is about **$0.0031**, not a cap.
[Groq STT pricing and minimum billing](https://console.groq.com/docs/speech-to-text),
[Groq LLM pricing](https://console.groq.com/docs/model/openai/gpt-oss-20b),
[Fish Audio pricing](https://fish.audio/text-to-speech-api/).

After separately approving those limits, create each allowance from an
interactive PowerShell terminal. Each command displays its limits and requires
typing `AUTHORIZE LIVE`; it does not itself enable network access:

```powershell
$db = 'E:\CCE\Projects\IEDC - Robotic Santa\Coversational Santa\.cache\olaf-live-budget.sqlite3'
uv run --no-sync python scripts/olaf_authorize_live.py --database $db --provider stt --requests 3 --input-units 45000 --output-units 45
uv run --no-sync python scripts/olaf_authorize_live.py --database $db --provider llm --requests 3 --input-units 9000 --output-units 1536
uv run --no-sync python scripts/olaf_authorize_live.py --database $db --provider tts --requests 3 --input-units 600 --output-units 2400
```

Only after those per-provider authorizations, live server startup takes this
form (replace each placeholder with the ID printed by its authorization
command and verify the current audio-device indices):

```powershell
uv run --no-sync python scripts/olaf_api.py --enable-live --live-budget-db $db --live-stt-allowance <STT_ID> --live-llm-allowance <LLM_ID> --live-tts-allowance <TTS_ID> --input-device <current-microphone-index> --output-device <current-speaker-index> --gain 4.0
```

That server preflight does not send a provider request. Live requests begin
only after manual capture in the dashboard. No allowances have been created;
live startup and provider execution still require separate explicit operator
approval. Do not run with placeholder IDs.

## Phase 9.6.1 — Physical mock audio acceptance

The operator confirmed ten consecutive manual mock turns and clear cached
speaker playback using Realtek MME input 2, output 4 and gain 4.0. Capture and
playback checks reported zero clipping, dropped frames and underruns. Recording
requests were rejected during playback, queued microphone data was discarded,
and listening resumed after cooldown. Reset and stop during recording, restart,
and a controlled quiet-input rejection passed. The results apply to manual
mock operation only; recognition, live cloud use and automatic endpointing
were not tested. See `PROJECT_PLAN.md` for per-turn numeric measurements.

For local playback in mock turns, stop the session, enable **Play the cached
voice sample after each mock turn** in Audio setup and save settings. The sample
is fixed local audio; no provider is contacted. The default remains silent mock
playback, and manual capture remains the default.

## Phase 9.6.1 — Local audio-check preparation

The operator subsequently confirmed microphone speech and clear cached speaker
playback. Two physical mock turns were accepted at the operator-approved gain of
4.0 with zero reported clipping or dropped frames. Two earlier attempts were
rejected for an unrecorded cause; the dashboard now exposes numeric rejection
diagnostics for future tests. Mock transcripts are not real speech recognition.
Physical echo suppression and ten physical turns remain unverified.

The operator deferred physical tests. Audio setup now offers separate five-second
silence and speech measurements and playback of the cached Fish WAV. Checks
require the session to be stopped, share its audio ownership lock, retain only
numeric results and never submit cloud requests. Save device settings first.
The gain recommendation changes nothing unless the operator puts it in the form
and chooses **Save settings**; the suggested RMS threshold is informational.
Accepted mock captures display in-memory RMS, peak, clipping and dropped frames.
Mock transcripts are fixed strings, not speech recognition.

To test later: start `uv run --no-sync python scripts/olaf_api.py`, open
http://127.0.0.1:8766, choose Audio setup, refresh the device list, select the
desired microphone and speaker and save. Choose **Measure silence**, remain
quiet once it says Recording, and wait for completion. Choose **Measure speech**,
wait for Recording, speak normally for five seconds and review the results.
Choose **Play cached sample** and confirm whether it sounds clear and natural.
Then choose Conversation, activate Olaf, start and finish each recording, and
wait for the mock response and listening state before the next turn. Exercise
reset and stop while recording. Audio checks run only when the session is stopped;
mock conversation playback is silent, so physical echo suppression, cooldown,
audio cleanup and speaker quality still require separate operator validation.

Current MME enumeration: Realtek microphone 2 and Realtek speakers 4; both
advertised mono/stereo float32 support at 16, 22.05, 24, 44.1 and 48 kHz.
These indices can change. Ten simulated turns completed in 9.766 seconds with
0.391 CPU seconds, 47.5 MiB peak process working set and one thread before and
after; this is neither physical capture nor a leak-proof endurance test. A
separate idle production sample was 57.8 MiB. Active recording and playback memory,
speaker quality, actual spoken pickup and browser memory remain unmeasured. A
two-second sample while the dashboard was LISTENING showed 49.9 MiB working set
and 0.078 CPU seconds; it did not verify spoken pickup. The applicable offline
suite passed 305 tests; one local-model inference test was excluded.

## Phase 9.6 — Built mock dashboard

The approved frozen installation completed with Next.js 16.5.2. The production
build exports static files to `frontend/out`; the FastAPI server serves that
directory when present. Start the single-service mock dashboard from the project
root with:

```powershell
uv run --no-sync python scripts/olaf_api.py
```

Open http://127.0.0.1:8766. Press Ctrl+C in the server terminal to stop it.
The dashboard uses manual capture and mocked, buffered output; it does not
submit cloud requests. For development, keep the API running and use a second
terminal:

```powershell
Set-Location 'E:\CCE\Projects\IEDC - Robotic Santa\Coversational Santa\frontend'
$env:TEMP = 'E:\CCE\uv-temp'
$env:TMP = $env:TEMP
$env:npm_config_cache = 'E:\CCE\pnpm-cache'
$env:NEXT_TELEMETRY_DISABLED = '1'
pnpm dev --hostname 127.0.0.1 --port 3001
```

Open http://127.0.0.1:3001 for development. To rebuild the static export, use
the same E: environment and run `pnpm run build`; `pnpm run typecheck` checks
TypeScript. No lint script is configured. The application was tested with a
paced synthetic microphone fixture, not physical audio. It showed one mock turn,
reset and stop, device enumeration, diagnostics and WebSocket reconnection.
Actual fullscreen was rejected by the tested browser environments; event layout
remains available and displays an explanation. Physical audio, live providers,
Raspberry Pi ARM64, and provider-side billing remain unverified.

Frozen installation reused 122 of 126 platform packages and downloaded four.
Approximately 446 MiB additional E: disk was used through the build, based on
free-space snapshots; this is not a download-size measurement. Point-in-time
working sets were 135.6 MiB for the development Node process, 39.7 MiB for the
synthetic-fixture backend and 57.7 MiB for the production FastAPI process after
device enumeration. Browser memory was not isolated from existing tabs. The
302 applicable offline tests passed; one local Silero inference test was
excluded under the no-local-model constraint. No cloud requests were made.

## Phase 9.6 — Offline backend acceptance

The dashboard is mock-only and the standalone conversation runner rejects live
mode before starting audio or provider workers. Direct provider clients retain
the loopback-only restriction. Isolated provider adapters require live-scope,
payload-bound reservations; this prepares a future live path but does not enable
one. For a separately approved future allowance, `scripts/olaf_authorize_live.py`
displays its exact limits and requires `AUTHORIZE LIVE` in an interactive
terminal. A command-line boolean alone does not authorize live allowances.
Application allowances are not a guarantee of provider billing.

Use `uv run --no-sync python scripts/olaf_cloud.py --mock` for a device-free
synthetic test. For an operator-assisted local microphone test use
`uv run --no-sync python scripts/olaf_cloud.py --mock --manual` and select
devices using `--input-device` and `--output-device`. Start the mock API with
`uv run --no-sync python scripts/olaf_api.py`; it listens on
`http://127.0.0.1:8766`. The Next.js frontend has not been installed or built.
See `LIVE_READINESS_CHECKLIST.md` before any future live activation.

Offline verification includes the mock pipeline and localhost API startup,
consent, request binding, session and device simulations. The Silero model
inference test is deliberately excluded under the no-local-model constraint;
physical audio and live cloud operation have not been verified here.

## Phase 9.6 — Offline transport hardening checkpoint

Live execution remains **disabled**. Isolated STT, LLM and buffered and streaming
Fish adapters now bind a committed live-scope reservation to the provider,
destination and request using an HMAC and an ephemeral capability secret. The
worker claims it once in a SQLite transaction before proceeding. Only the keyed
digest and claim status are stored; audio and conversation text are not stored in
the ledger. A failure after reservation remains charged. Mock allowances cannot
authorize these bound reservations. This is a trusted-process boundary, not a
defense against malicious Python code in the process.

Caller-side destination checks now run before custom opener hooks as well as
inside the built-in transports. Only HTTP loopback fixtures are supported; the
built-in transports reject redirects. A trusted custom opener can itself ignore
its request and perform other operations, and test patches are not a security
boundary. Standalone provider clients still lack a shared, mandatory
capability-claiming transport. Interactive operator consent is now required for
new live allowances; this remains a trusted-process control. Transport-wide
capability enforcement is a blocker for live acceptance: do not enable remote transports until
all entry points have been integrated and audited. See
`LIVE_READINESS_CHECKLIST.md`. No real provider request or live allowance was
made in this checkpoint.

## Phase 9.6 — Live-scope budget enforcement preparation

`LiveLimits` requires three explicitly authorized SQLite allowances with matching
`live` scope. The isolated STT adapter reserves audio milliseconds and estimated
billed seconds before starting its request process. The isolated LLM adapter
reserves the length of the complete serialized JSON request, including system
message, history and current input, plus maximum completion tokens. Available
provider-reported token counts are persisted as numeric usage metadata; missing
usage never refunds the reservation. Buffered and streaming Fish adapters reserve
validated text characters and UTF-8 bytes. Dropped-frame utterances are rejected
at the cloud pipeline boundary before any provider reservation. Mock allowances
cannot be used by these adapters. SQLite lock timeouts, unavailable ledgers and
exhaustion fail closed. Failed and cancelled attempts remain reserved.

Built-in Groq and Fish HTTP transports are deliberately restricted to loopback
fixtures; real network provider execution and the dashboard live mode remain
disabled. The standalone provider APIs also support trusted custom injected
openers for tests; caller-side destination checks precede those hooks. Before
enabling live traffic, audit and enforce
durable reservations at every transport entry point, including standalone
scripts and injected transports, and verify full cancellation and allowance
binding. Do not remove the loopback guard as a shortcut. Application reservations
are not provider account billing, and model/provider access is unverified.

REST `/api/budget` and WebSocket snapshots can expose injected live allowance
summaries without credential values or allowance identifiers. A frontend
diagnostics component is prepared but remains uncompiled and unverified; no
frontend packages were installed. No live allowance was created. No visitor
audio, transcripts or request content are persisted in the ledger.

## Phase 9.6 — Persistent mock budget foundation

The standard-library SQLite ledger records only allowance IDs, provider/scope,
numeric limits, reserved counts and timestamps. `BEGIN IMMEDIATE` makes each
reservation atomic across processes; it is committed before mock provider work
and is never refunded after a failure or interruption. Allowances are additive,
identified individually and never replenished by session reset. Missing,
invalid, inaccessible or exhausted ledgers fail closed. Mock and live scopes
cannot spend one another. No allowance is automatically created, and no HTTP
route creates one. SQLite and journal files are excluded from Git.

Mock accounting is opt-in: the existing mock API runs without ledger tracking
unless the operator explicitly creates three mock-only allowances and passes the
database and their IDs to `scripts/olaf_api.py`. Inspect the commands and unit
definitions before creating allowances:

```powershell
uv run --no-sync python scripts/olaf_mock_budget.py --help
uv run --no-sync python scripts/olaf_api.py --help
```

For mock STT, input units are audio milliseconds and output units are estimated
billed seconds; for mock LLM they are input UTF-8 bytes and reserved completion
tokens; for mock TTS they are characters and zero output units. These mock
figures are application reservations, not provider billing. `/api/budget`
reports whether tracking is enabled and the numeric allowance status. The
live configuration preflight reports credential presence only in the process
environment, never values; it does not read account quota or contact providers.
No live allowance was created and live provider requests remain disabled.

Before enabling live calls, complete transport-wide enforcement and test
cancellation, billing, account quota and persistent authorization. The mock
reservation adapter must not be treated as a live integration. Frontend
installation, compilation and physical acceptance remain blocked/pending.

## Phase 9.6.2 — Mock-only Olaf dashboard implementation

An independent FastAPI API lives in `santa.cloud_dashboard`; the legacy Santa
dashboard remains unchanged. Start the mock-only API with:

```powershell
uv run --no-sync python scripts/olaf_api.py
```

It binds `127.0.0.1:8766`, provides manual capture, reset, stop, audio-device
enumeration and configuration, status, diagnostics, and WebSocket snapshots.
Only mock providers are available in this implementation. Mock text is clearly
identified as mock and no speech or live provider requests are made. Recorded
audio and conversation history remain in memory; dropped or overly long manual
captures are rejected. The local API validates Host and Origin, requires JSON
for state changes, and validates WebSocket origin. Do not expose it remotely.

The Next.js source under `frontend/` implements conversation, audio setup,
diagnostics and an event-mode layout. It has not been compiled, run or visually
validated because the frontend dependency install remains blocked; no lockfile
or security policy was changed. Live provider configuration and live ledger
integration, actual speaker playback, audio
calibration and physical device/reconnect validation remain unfinished. The
mock-only API is not a release-ready cloud dashboard and cannot consume cloud
credits. Once frontend dependencies are eligible and separately approved,
install from the reviewed frozen lockfile before attempting a build.

## Phase 9.6.0 — Full-stack migration preparation

Frontend dependency review retains security-patched Next.js 16.5.2 and changes
the candidate Lucide pin to 1.92.0. Next and its companion packages remain
inside pnpm's default 24-hour minimum release age at review time. No package
was installed, no policy exception was introduced, and the candidate lockfile
has not been frozen-install tested. See `DASHBOARD_MIGRATION_PLAN.md` for the
security advisory, conservative eligibility time, audit result and storage limits.

The approved backend installation completed with `uv sync --locked --inexact
--extra cloud-dashboard`: five packages were added and none removed. FastAPI,
Uvicorn, Pydantic and websockets imported; a minimal FastAPI smoke server
returned HTTP 200. Its sampled process-tree working set was 48.79 MiB; this is
not a measurement of the unimplemented cloud dashboard. The legacy dashboard
returned HTTP 200 for its page and status endpoint, with a sampled process-tree
working set of 32.89 MiB; conversation activation was not tested.

The frozen pnpm installation stopped on its active minimum-release-age policy,
which rejected locked versions including Next.js 16.5.2. The policy was not
relaxed and the lockfile was not changed. Partial downloads remain in the E:
store and partial `frontend/node_modules`; neither is tracked. The frontend app,
development server and production build are not verified. E: free space fell
319.53 MiB between samples (C: fell 3.75 MiB, which cannot be attributed solely
to the install). Relevant mock and legacy suites passed 84 tests; no live cloud
requests were made. ARM64 compatibility remains unverified.

The modern Next.js/FastAPI migration is planned in
[DASHBOARD_MIGRATION_PLAN.md](DASHBOARD_MIGRATION_PLAN.md). Candidate Python
and frontend dependency manifests and lockfiles are prepared; the backend is
installed, while the frontend installation is blocked and no app is built.
The existing legacy dashboard remains unchanged. A fake-microphone regression
exercises the automatic runner and confirms that a dropped-frame utterance does
not reach any mocked provider; it makes no cloud requests. Actual microphone
and automatic-conversation acceptance remain pending.

## Phase 9.5.7 — Capture reliability

The standalone automatic capture path now discards incomplete audio when the
microphone dropped-frame counter changes, including a final check before provider
submission. Manual capture continues to reject dropped frames. The endpoint has
an experimental consecutive-positive continuation option; its default of one
preserves existing behavior and it is not selected by the runner. These changes
are not physical automatic-conversation acceptance.

## Phase 9.5.6.4 — Speech detection audit

The detector resets the entire quiet counter on a single classified-positive
frame. In a deterministic 1200 ms experiment, 59 quiet frames followed by one
positive frame reset the counter to zero; another 60 quiet frames were then
required to finalize. This demonstrates a mechanism for delayed endpointing,
not that every physical positive was noise. Temporal voting or consecutive
continuation confirmation are candidates for controlled study, with quiet
speech and pauses included; no production parameters or fusion strategy were
selected. The estimator starts at min RMS / start ratio, and does not adapt
during active capture. Cold-start ambient noise can prevent initial adaptation.

WebRTC uses 320-sample 16 kHz mono frames converted with clipping to signed
little-endian PCM16; its instance is recreated on each endpoint reset, not on
every frame. Reinitialization after rejected short captures may affect results,
but its physical effect is unproven. The callback queue is bounded and ordered;
blocks carry no per-block capture timestamps, and drops create unrepresented
gaps. Manual capture rejects dropped frames; the automatic cloud runner logs
cumulative drops but does not reject a segment on that basis. This is a known
reliability gap and automatic acceptance remains blocked. The cause of the
previous 16 dropped blocks is unconfirmed. Resampling when needed is per block;
its boundary effects were not measured.

Separate cached-audio benchmarks, each in its own process, gave one finalized
segment for both backends on 2.74 seconds of synthetic speech plus padding;
energy used 0.0781 s CPU and 33.03 MiB process peak, WebRTC mode 3 used 0.2188 s
CPU and 32.92 MiB. Both had zero starts on padded digital silence. These small
benchmarks include interpreter and audio libraries and do not establish physical
recognition or acoustic latency. Run separately with:

```powershell
uv run --no-sync python scripts/benchmark_speech_classifier.py --backend energy
uv run --no-sync python scripts/benchmark_speech_classifier.py --backend webrtc3
```

Realtek microphone and speaker were present. Windows reported a Realtek Audio
Effects Component, but the state of automatic gain, enhancements and noise
suppression could not be determined from this read-only inventory. No settings
were changed. Operator-assisted repeated physical tests, playback/rearming,
hybrid evaluation and a measured temporal-window comparison remain pending;
the operator deferred participation. Manual capture is the practical existing
fallback while automatic detection is unverified.

## Phase 9.5.6.3 — Experimental WebRTC classification

The operator's local two-repeat comparison produced five usable speech trials
after excluding one long-speech stage that dropped 16 input blocks. Exactly one
start, one finalized segment and no active capture occurred in 2/5 trials for
energy, 0/5 for WebRTC modes 0, 1 and 2, and 1/5 for mode 3. These counts do
not verify word completeness. Modes 0–2 remained active at the end of all five
usable speech trials; energy and mode 3 did not. The first silence stage had
background sound (operator confirmed) and activated every backend. In the final
quiet stage energy and mode 3 showed no starts; mode 2 started twice without a
finalized utterance, while modes 0–1 remained active. Brief and sustained noise
triggered all backends. No input clipping was reported; one stage dropped blocks.

Quiet timers were repeatedly reset by frames classified as speech, consistent
with intermittent sound delaying finalization; the existing aggregate trace does
not prove which sounds caused each reset. Noise-floor updates while active were
zero, as designed. A WebRTC instance is recreated on each endpoint reset; its
possible contribution to false starts is unverified. Mode 3 and energy merit
further controlled investigation, not production selection. Captures still
active at window end are unresolved. The physical comparison did not test
playback suppression or rearming. Peak process memory was 40.13 MiB; comparing
all five backends offline used 0.359–2.531 s CPU per 8–20 s stage, not live
single-backend overhead. Configured 1200 ms quiet time is not measured acoustic
speech-end latency. No local acceptance or live API approval is established.

The optional `vad` extra pins `webrtcvad-wheels==2.0.14.post1`; it was installed
with explicit approval. The Windows CPython 3.11 wheel was 20,658 bytes; its
installed distribution files totaled 43,496 bytes. The package reports MIT
licensing and includes WebRTC notices. Its cache and temporary directory were
on E:. No local neural model or cloud request was used.

`WebRTCEndpoint` uses 320 finite 16 kHz mono float samples per 20 ms frame,
clamps and converts them to 640-byte little-endian PCM16, and uses an independent
WebRTC classifier with mode 0–3. It shares existing pre-roll, confirmation,
maximum duration and endpointing lifecycle. `CloudAudioSession` can accept an
optional endpoint; the default remains the energy detector and production CLI
defaults are unchanged. Manual capture and both TTS paths remain available.

The operator-guided local comparison runs energy and all four WebRTC modes on
the same bounded, in-memory microphone frames with 1200 ms trailing silence.
It reports starts, finished/active segments, classification counts, quiet timer
resets, noise changes during capture, aggregate RMS and thresholds, CPU and
memory. For a bounded 50-frame numerical trace append `--trace-frames 50`;
no audio or transcript is persisted. Quiet-run duration is a detector measure,
not independently measured acoustic speech-end latency.

```powershell
uv run --no-sync python scripts/compare_classifiers.py --input-device 2 --repeats 2
```

Physical comparison was performed; cached speaker playback and rearming checks
for the WebRTC backend are pending.
No backend is selected for production and no live API allowance is requested
until physical acceptance passes.

## Phase 9.5.6.2 — Trailing-silence comparison

The operator supplied 12 speech trials and confirmed finishing each sentence
once before remaining silent in trials ending active. Counts below describe
detector output, not verified word completeness. Columns overlap.

| Trailing silence | One start and one finished segment | Multiple starts | Active at window end |
| --- | ---: | ---: | ---: |
| 600 ms | 6/12 | 6/12 | 3/12 |
| 800 ms | 6/12 | 6/12 | 4/12 |
| 1000 ms | 7/12 | 4/12 | 4/12 |
| 1200 ms | 8/12 | 3/12 | 4/12 |
| 1500 ms | 8/12 | 1/12 | 4/12 |

Both silence stages had no starts. A non-speech noise activated every setting;
600 and 800 ms finalized one segment each, and longer settings were still
active when observation ended. No clipping or dropped blocks were reported.
Peak process memory was 39.26 MiB and per-stage CPU time for all five offline
detectors was 0.188–0.297 s for speech stages, not live end-to-end overhead.
The nominal latency increase versus 600 ms is 0–900 ms, but actual acoustic
speech-end delay was not measured. Playback was not tested in this comparison.
No setting meets acceptance. Investigate continuation classification and
observe captures for longer before proposing a production change.

The local guided comparison feeds the same in-memory microphone frames to five
independent detectors with 600, 800, 1000, 1200 and 1500 ms trailing silence;
other settings are held constant. It prints capture starts, completed segment
counts, durations, endpoint reason and configured detector quiet-run duration,
noise estimates, thresholds, input clipping/dropped blocks, comparison CPU and
sampled process peak memory. A quiet-run duration is not independently measured
acoustic speech-end latency. Each stage is bounded and audio is discarded; no
transcripts or recordings are stored. Segment counts cannot prove word-level
completeness. Each stage uses a new detector to make comparisons independent.

```powershell
uv run --no-sync python scripts/compare_endpointing.py --input-device 2 --repeats 3
```

Synthetic and physical comparisons were performed; the cached-playback
suppression repeat remains pending. No trailing duration has been
selected or changed in production. Live automatic streaming remains blocked
until physical acceptance and a separately approved request allowance.

## Phase 9.5.6.1 — Guided speech detection investigation

The fixed-minimum detector already adapts a noise estimate while inactive,
using separate start/end ratios and consecutive start frames. It initializes
the estimate below the fixed minimum and excludes frames near the start
threshold from upward adaptation. Noise above that initial threshold can
therefore start capture before a representative noise floor is learned; once
active, the estimate is frozen. The previously measured Realtek noise RMS was
0.005605 versus a baseline minimum of 0.0036. This is a plausible mechanism,
not proof of the source of every false capture. Do not change production
thresholds based on this single measurement.

Run the local guided diagnostic below in a visible PowerShell window. Confirm
current device identities first. It prompts before each stage, counts down,
prints frame RMS percentiles, level/clipping, dropped blocks, state transitions
and endpoint reasons. It neither uploads nor saves microphone audio. Repeat
the stages under consistent room conditions; the tool exercises the existing
baseline detector and does not claim to classify speech or verify transcripts.

```powershell
uv run --no-sync python scripts/guided_endpointing.py --input-device 2 --output-device 4
```

WebRTC VAD is a plausible optional experiment, not yet installed or tested.
The `webrtcvad-wheels` 2.0.14.post1 package supports Python 3.11 and provides
Windows x64 (20.7 kB) and Linux ARM64 glibc (86.7 kB) wheels; the package is
MIT licensed and includes WebRTC license notices. It accepts mono PCM16 at
8/16/32/48 kHz in 10/20/30 ms frames, fitting the existing 16 kHz, 20 ms
interface after explicit conversion. Installed size, hardware CPU/RAM use,
false activation rate and device behavior are unmeasured. Verify the target Pi
OS ABI before installing, and request separate approval for any dependency.
Sources: https://pypi.org/project/webrtcvad-wheels/2.0.14.post1/ and
https://github.com/daanzu/py-webrtcvad-wheels .

## Phase 9.5.6 — Automatic streaming preflight

Follow-up local checks: the operator chose Realtek after Airdopes 121v2
remained absent from the MME input list. Realtek MME input 2 supports 16 kHz
mono and Realtek MME output 4 supports 44.1 kHz mono. Eight-second calibration
measured noise RMS 0.005605, speech RMS 0.020945, 11.4 dB separation, speech
peak 0.2181 and no clipping; the operator confirmed speaking. Gain stayed 1.0
and no recommendation was applied. The Airdopes WDM-KS endpoint advertised
8 kHz support, but did not support 16 kHz; it was not used for this comparison.

In separate 30-second baseline and conservative checks the operator missed
part of each speech window, so profile superiority cannot be assessed. Both
reached a 15-second maximum segment; measured segments reported no clipping
or dropped blocks. The cached sample played clearly on the Realtek speaker,
with zero reported underruns. In a separate local playback/lifecycle check,
SPEAKING, COOLDOWN and LISTENING were observed, followed by CAPTURING while
the operator confirmed silence. No segment finalized before the check ended.
This is an unintended activation; physical quiet-period reliability and
hands-free acceptance remain blocked. Automated endpoint tests passed (14).
Reduce environmental noise and repeat controlled operator-guided checks before
choosing a profile; do not infer that increasing the threshold or gain fixes it.
No cloud request was made. The earlier Airdopes clipping cause remains unknown.

On 2026-12-16 the requested Airdopes 121v2 microphone was not available as an
MME input. MME device 3 was the Microsoft Sound Mapper output, and Realtek
speakers were MME output 4. The local baseline test failed before opening an
input stream; no speech, noise or clipping was measured. The operator could
not reconnect the Airdopes at that time. Do not reuse old device indices or
switch microphones silently. Calibration, profile comparison, cached-speaker
echo checks and automatic live acceptance remain blocked on reconnection and
operator participation. No cloud requests were made for this phase.

Offline checks passed 19 cloud pipeline, 14 endpoint and seven Fish streaming
tests. Code inspection confirms an opt-in 200 ms PCM prebuffer, eight-chunk
queue, streaming-worker memory sampling, session-generation checks and output
drain before cooldown. These checks do not demonstrate physical echo handling,
live cancellation or recognition reliability. Buffered WAV stays the default.

After reconnecting, re-enumerate devices using `uv run --no-sync python
scripts/test_endpointing.py --list-devices` and the SoundDevice output list;
identify the Airdopes MME input and Realtek MME output by name. With the actual
input index substituted for `<input>`, perform operator-guided local checks:

```powershell
uv run --no-sync python scripts/test_groq_stt.py --calibrate --device <input> --duration 5
uv run --no-sync python scripts/test_endpointing.py --mic --device <input> --profile baseline --duration 30
uv run --no-sync python scripts/test_endpointing.py --mic --device <input> --profile conservative --duration 30
```

Keep room conditions, speaking distance and phrases consistent when comparing
profiles, include silence and natural pauses, and perform the cached-audio echo
check before selecting settings. No live API allowance has been approved for
this phase. Ask separately for the proposed 3 STT / 45 captured and billed
seconds, 3 LLM / 9,000 input bytes / 1,536 reserved tokens, and 3 Fish / 600
characters only after preflight succeeds. Input bytes are not a monetary cap.

## Phase 9.5.5 — Experimental Fish PCM streaming

On 2026-12-16, the separately authorized one-turn streaming test used Airdopes
MME input 3 and Realtek MME output 6. The transcript matched the synthetic
prompt and the validated reply was coherent. The operator confirmed complete,
clear, uninterrupted playback. Streaming transport and playback passed this
single test; broader reliability and live cancellation remain unverified.

The 10.816-second capture had no dropped frames or input clipping. STT worker
startup/IPC took 0.335 s and its API request 0.822 s; LLM generation took
0.953 s. Fish first byte arrived at 1.078 s, the first playable buffer at
1.093 s, and audio handoff at 1.625 s after streaming began. The final download
event occurred at 6.968 s and playback-inclusive TTS completed at 7.547 s.
Handoff preceded download completion, though bounded-queue backpressure affects
download timing. Capture-end-to-handoff was 3.953 s; this is neither automatic
speech-end latency nor audible onset. Output was 5.898 s of 44.1 kHz mono PCM,
with zero reported underruns or clipping and peak amplitude 0.684. The sampled
queue reached eight chunks; the parent buffer peaked at 17,762 bytes.

One STT, one LLM and one Fish request consumed the entire approved allowance.
STT used 10.816 seconds of audio and an estimated 11 billed seconds; LLM used
705 input bytes, 214 input tokens and 41 output tokens (including seven
reasoning tokens), with 512 completion tokens reserved. Fish used 87 characters.
Estimated STT and LLM costs were $0.00012222 and $0.00005114; Fish charges and
actual billing were not measured. Input byte limits are not monetary ceilings.
The reported 74.32 MiB sampled combined peak covered STT/LLM stages, but a
telemetry omission excluded the streaming worker. The missing peak cannot be
reconstructed; instrumentation now includes it for future tests.

The prior buffered first turn took 5.485 s from manual capture end to handoff
with 90 Fish characters, versus 3.953 s and 87 characters in this streaming
turn. Different turns and network conditions prevent a general speed claim.
Both devices reopened after clean shutdown; no related workers remained.

Buffered WAV playback remains the default. The experimental
`--experimental-fish-streaming` option requests PCM from the same Fish
`/v1/tts` endpoint and explicitly sends the approved `s3-pro-free` model.
Fish documents that model and 16-bit mono PCM at 44.1 kHz; its SDK describes
chunked audio streaming. The assumed signed little-endian PCM produced clear
playback in this single live test; other conditions remain unverified.

The provider runs in an isolated child and uses an eight-chunk queue with
4,096-byte reads. The parent aligns PCM frames and initially buffers 200 ms,
then feeds a SoundDevice raw stream. Partial frames, truncated HTTP bodies,
unexpected WAV/JSON, empty responses and configured size limits fail closed.
Raw PCM has no container integrity metadata, so arbitrary corrupted audio cannot
always be detected. Reset/stop requests abort the output stream and terminate
the child. Audio already played cannot be recalled. Physical cancellation,
live cancellation and Bluetooth behavior need further verification.

Complete LLM output is validated before a Fish request is reserved or sent.
The normal per-run Fish request and character limits apply, including failed
attempts. Microphone suppression remains active during synthesis and playback;
cooldown starts after the output stream drains. The first received audio byte,
first playable buffer and API handoff are separate measurements, and none is
an audible-onset measurement. In streaming mode `tts_total` includes playback
and `tts_api` is unavailable.

Run the local synthetic and loopback tests without contacting Fish:

```powershell
uv run --no-sync python -m unittest discover -s tests -p test_fish_streaming.py -v
```

One local fake-output sample with a 200 ms prebuffer measured 0.438 s to first
audio, 0.500 s to the first playable buffer, 0.062 s buffering and 0.500 s to
the fake handoff. The parent buffer peaked at 17,946 bytes and parent process
RAM at 31.72 MiB. These measurements include local worker startup and are not
live provider or audible latency. The child queue and OS buffers add memory.

Further live requests require a separate explicit allowance. Buffered WAV
remains the default; a single successful turn is not broad streaming acceptance.

## Phase 9.5.4 — Manual live conversation preflight

The operator reviewed the buffered test and accepted it functionally for
proceeding to a single streaming experiment. The original strict acceptance
result remains unmet because the first transcription misrecognized Olaf's
name. That limitation is not a claim that all three transcriptions passed.

The separately approved buffered manual test ran on 2026-12-16 using Airdopes
MME input 3 and Realtek MME output 6. The operator confirmed all three replies
were clear and natural and that the final reply recalled blue. The first
transcription misrecognized Olaf's name, so the all-three-transcriptions
criterion failed. The second and third matched, allowing favourite/favorite and
colour/color spelling variants. Olaf's accepted replies were coherent and no
safety fallback or unintended provider request was observed.

| Turn | Capture | Input RMS / peak / clipping | STT startup+IPC / API | LLM total | Fish first audio / total | Capture end to handoff | Turn total | Sampled parent+worker RAM |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 11.008 s | 0.064052 / 1.000000 / 0.003% | 0.415 / 0.773 s | 0.843 s | 0.514 / 2.844 s | 5.485 s | 11.360 s | 74.00 MiB |
| 2 | 10.496 s | 0.098549 / 1.000000 / 0.003% | 0.323 / 0.770 s | 0.813 s | 0.470 / 3.406 s | 5.890 s | 14.984 s | 75.66 MiB |
| 3 | 9.728 s | 0.061192 / 0.999969 / 0.001% | 0.341 / 0.643 s | 0.750 s | 0.469 / 1.281 s | 3.563 s | 5.781 s | 75.39 MiB |

Gain was 1.0, so raw and processed RMS were equal. No frames were reported
dropped. Generated WAVs were 44.1 kHz mono PCM16 with durations 5.805,
9.009 and 2.136 seconds, peaks 0.6801, 0.6684 and 0.6333, zero reported
clipping and zero playback underruns. The application exited successfully,
no Olaf runner or spawned Python worker was observed, and both devices
reopened. Capture-end timing starts at the finish key, not speech end, and
handoff is not audible onset. Input clipping was small but nonzero.

Three requests per provider were consumed, covering 31.232 seconds of STT
audio and 33 estimated billed seconds, 2,506 LLM input bytes and 1,536
reserved completion tokens, plus 242 Fish characters. Estimated STT cost
was $0.00036667 and estimated LLM cost $0.00017766. Actual billing and Fish
credits are unknown. A too-long capture and a weak capture were rejected
before any provider request. The successful local mock check preceding the
test used no cloud requests. The approved allowance is exhausted.

Manual capture and buffered Realtek playback worked in this limited test, but
complete transcription acceptance failed on the character name. Automatic
endpointing and the earlier unintended activation remain unresolved. Streaming
live validation remains blocked until the buffered results are reviewed.

Manual capture uses the same real cloud providers as automatic mode. Press
Space to start, wait for “Manual capture ready”, speak, pause briefly after
the sentence, then press Space to finish. The runner drains the bounded
snapshot of queued audio at the finish key. Captures with dropped frames or
that reach the 15-second limit are rejected instead of uploaded. Queue-boundary
handling is tested with synthetic audio; physical microphone and driver
buffering still require operator validation.

The optional `--show-synthetic-turns` flag displays sanitized transcript and
accepted response text for the explicitly requested fixed test prompts. This
is terminal-only output and must not be used for private visitor sessions.
The application does not write visitor audio or transcripts to files.

For local checks without cloud calls:

```powershell
uv run --no-sync python scripts/olaf_cloud.py --mock
uv run --no-sync python scripts/olaf_cloud.py --mock --manual --input-device 3
uv run --no-sync python scripts/test_endpointing.py --list-devices
```

The device list on 2026-12-16 identified Airdopes MME input 3 and Realtek
MME output 6. Input 16 kHz mono and output 44.1 kHz mono were supported, and
both streams opened together. Verify indices again before each test. Provider
configuration and free Fish voice selection passed local checks without
disclosing keys. No live request was made for this phase.

After explicit approval for three STT requests, 45 audio seconds and 45
estimated billable seconds; three LLM requests, 9,000 input bytes and 1,536
reserved completion tokens; and three Fish requests totaling 600 characters,
run:

```powershell
uv run --no-sync python -u scripts/olaf_cloud.py --live --approve-live --manual --verify-synthetic-prompts --show-synthetic-turns --input-device 3 --output-device 6 --gain 1.0 --max-turns 3 --max-stt-requests 3 --max-stt-seconds 45 --max-stt-billed 45 --max-llm-requests 3 --max-llm-input-bytes 9000 --max-llm-output-tokens 1536 --max-tts-requests 3 --max-tts-characters 600
```

Wait for the full reply and “Listening again” before the next capture. Press q
to stop or r to reset. The terminal reports raw and gained RMS, peak,
clipping, dropped frames, provider timings, sampled memory, output WAV
properties and request reservations. Capture-end-to-handoff starts at the
finish key, not at speech end. Handoff does not measure audible onset.
Input-byte limits do not guarantee a monetary ceiling.

## Phase 9.5.3 — Local audio reliability diagnostics

No cloud requests were made in this phase. Airdopes MME input 3 and output 5,
and Realtek MME output 6, were identified on this laptop; verify current
indices before use. The operator said both cached sample replays sounded
clear. The sample was mono PCM16 at 44.1 kHz, 2.740 s, with peak 0.6113,
zero clipped samples and zero reported playback underruns on both devices.
The SoundDevice path decodes to float32 and requests the original WAV rate.
Windows or device drivers may still perform conversion. This does not explain
the unclear live response reported in Phase 9.5.2.

During an operator-confirmed 30-second baseline check, both phrases were spoken
but no utterance was finalized. In a subsequent conservative-profile check,
two utterances were detected, with 680/920 ms speech, 0.7601/0.7488 peaks,
zero clipping and no dropped blocks. A later baseline check detected one
utterance while the operator reported saying both phrases. Input conditions
varied across runs. The cause of the earlier mismatches and unintended
activation remains unconfirmed; background noise, Bluetooth transitions and
playback echo require further controlled verification.

The baseline remains the default. The experimental conservative profile uses
0.005 RMS, 500 ms pre-roll, 400 ms minimum speech and 800 ms trailing silence.
Its corresponding suggested cooldown is 1.5 s. In synthetic fixtures the
baseline accepted a 320 ms weak and normal phrase while the conservative
profile rejected both. The baseline split a 600 ms pause into two utterances;
the conservative profile preserved it as one. This is a tradeoff, not a
production recommendation.

After playback and cooldown, the runner now requires 300 ms of consecutive
quiet by default before rearming. Use `--rearm-quiet` to configure it.
Reset during playback waits for the playback operation to exit before timing
cooldown. The capture callback and queue discard are synchronized; any callback
dropped during discard is counted. Driver-level buffering and physical acoustic
echo are not proven eliminated.

Local commands, with indices checked against the current device list:

```powershell
uv run --no-sync python scripts/test_endpointing.py --list-devices
uv run --no-sync python scripts/test_endpointing.py --mic --device 3 --profile baseline --duration 30
uv run --no-sync python scripts/test_endpointing.py --mic --device 3 --profile conservative --duration 30
uv run --no-sync python scripts/compare_endpoint_profiles.py
uv run --no-sync python scripts/olaf_cloud.py --mock --manual --input-device 3
uv run --no-sync python scripts/test_cached_playback.py --list-devices
uv run --no-sync python scripts/test_cached_playback.py --device 5
uv run --no-sync python scripts/test_cached_playback.py --device 6
uv run --no-sync python scripts/test_cached_playback.py --device <speaker-index>
Start-Process ".cache/fish-audio-validation/fish_sample_1.wav"
```

In manual mode press Space to start and finish capture, or q to stop. The
mocked version uses a local microphone but does not transcribe or synthesize.
The same `--manual` option can be used with live settings only after a new
separate approval and explicit budgets. The previous live budget is exhausted.

Fish documents chunked TTS and raw PCM streaming in its
[text-to-speech guide](https://docs.fish.audio/features/text-to-speech). The
current client receives chunks but buffers the full WAV before playback.
Incremental decoding, buffering, underrun handling and cancellation with
`s3-pro-free` remain unverified with the provider. No streaming change or
prewarmed STT worker was introduced. The prior process isolation supports
cancellation, while a reusable worker would need new lifecycle verification.
Prompt/history reductions have not been benchmarked.

## Phase 9.5 — Standalone cloud conversation

### First operator-assisted test

On 2026-12-16 the operator used Airdopes 121v2 MME input 3 and headphone
output 5. All three replies were audible, but the operator reported one or
more sounded unclear or unnatural. The operator spoke the first two prompts.
Both exact transcript comparisons failed. The third turn activated before
the operator spoke the recall prompt, so the source of that activation and
memory recall remain unverified. No raw transcripts were retained. All
three turns completed without a reported provider error or safety fallback.
This is not end-to-end acceptance.

| Turn | Captured audio | STT total / API | LLM total | Fish first byte / total | Handoff after estimated speech end | Total |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 2.70 s | 0.922 / 0.514 s | 1.109 s | 1.027 / 2.484 s | 5.241 s | 8.906 s |
| 2 | 2.70 s | 0.953 / 0.514 s | 0.953 s | 0.448 / 1.891 s | 4.506 s | 7.500 s |
| 3 | 1.82 s | 1.031 / 0.624 s | 0.953 s | 0.485 / 1.703 s | 4.397 s | 6.813 s |

Speech-end timing is an estimate based on the configured 600 ms trailing
silence. Handoff is not audible onset. Sampled parent-plus-worker RAM was
72.70, 73.14 and 73.29 MiB. Three STT, three LLM and three Fish requests
were used, with 165 Fish input characters. Estimated STT cost was $0.00033333
and estimated LLM cost $0.00016081. Actual billing and Fish credits are
unconfirmed. The runner exited with code 0, no Olaf runner or spawned Python
worker remained in the observed process list, and both audio devices reopened.
Physical echo, the unintended activation source, transcript accuracy and
memory remain unresolved. No further API requests are authorized by this run.

The preceding operator-assisted STT-only test had one incomplete result
(“Hello Olaf”) and two correct results, with 563, 617 and 784 ms latency,
46.05 MiB peak RAM and no clipping as reported by the operator.

The standalone runner connects the energy endpoint detector, isolated Groq
STT, isolated Groq dialogue, isolated Fish Audio synthesis and SoundDevice
playback. The operator reported successful live microphone STT before this
phase. The complete conversation path has only been tested with mocks.

The state sequence is IDLE → LISTENING → CAPTURING → TRANSCRIBING → THINKING
→ SYNTHESIZING → SPEAKING → COOLDOWN → LISTENING. Stop and error states
invalidate session generations. Reset clears the conversation history and
requests playback stop. Audio and history remain in memory locally. Speech
audio is sent to Groq, conversation text to Groq and validated responses to
Fish Audio.

```powershell
uv run --no-sync python scripts/olaf_cloud.py
uv run --no-sync python scripts/olaf_cloud.py --mock
uv run --no-sync python scripts/test_endpointing.py --list-devices
uv run --no-sync python scripts/test_groq_stt.py --calibrate --device 3 --duration 5
```

The first command is a dry run. The second runs two synthetic turns with fake
providers and no audio devices. Device 3 was operator-reported for the tested
microphone and must be checked against the current device list. List output
devices with `uv run --no-sync python -c "import sounddevice; print(sounddevice.query_devices())"`.
Live mode requires a separately approved allowance and every explicit budget
argument. After approval, a three-turn example is:

```powershell
uv run --no-sync python scripts/olaf_cloud.py --live --approve-live --input-device 3 --output-device <speaker-index> --gain 1.0 --min-rms 0.0036 --max-stt-requests 3 --max-stt-seconds 45 --max-stt-billed 45 --max-llm-requests 3 --max-llm-input-bytes 9000 --max-llm-output-tokens 1536 --max-tts-requests 3 --max-tts-characters 600
```

Replace the speaker placeholder with the current device index. Press `r` to
reset and `q` to stop on Windows. On other terminals, enter the command and
press Enter. Ctrl+C also stops the runner. Each new run requires a new
authorization. Failed attempts remain reserved in the per-run budget. The
byte limit is not a monetary ceiling, and provider-side processing or billing
may continue after cancellation.

Reported timings include audio preparation, total STT and API time, estimated
STT startup plus IPC, total LLM and provider generation, Fish first audio and
generation, playback handoff and total turn duration. Endpoint-to-handoff
starts when the detector finalizes audio, after its trailing silence. Output
handoff is not measured audible onset. The runner samples combined parent and
active-worker working sets approximately every 200 ms and reports the highest
observed sum per turn. Sampling can miss peaks. Separate response-validation
timing, child CPU utilization and speech-end-to-audible latency are not yet
measured.

The mocked two-turn run measured 0.078 s wall time, 0.047 s process CPU and
18.84 MiB parent peak RAM in one sample. It created no provider child or audio
stream. These are not real conversation latency measurements. LLM and Fish
calls run in isolated processes with cancellation and total deadlines. Process
creation and pipe transfer depend on OS behavior, and full cancellation,
connection cleanup, audio device loss, physical echo and playback have not
been verified end to end. The main runner waits for its active turn to finish
cleanup for up to five seconds on shutdown and reports if cleanup is still
pending. A non-daemon worker may keep the process alive until it exits.
Do not use the prototype for an event until those checks and the live
budgeted validation pass.

## Phase 9.4 — Local speech endpointing

Phase 9.4.2 adds an optional `CancellableSTTWorker` that owns a single
spawned process per request. A cancellation event terminates the isolated
process, closing its sockets at the OS level. The parent reserves the request
budget first and will not start another worker while an earlier one is active
or still being cleaned up. A total wall-clock deadline bounds the request
worker. The original synchronous provider remains available.

On Windows, local loopback tests observed cancellation in 0.016 seconds while
waiting for response headers and 0.031 seconds while reading a response body.
The test server observed the socket close and the child process exit. Tests
also covered timeouts, unexpected closure, repeated requests, stop/reset
generation invalidation and mocked device cleanup. These measurements do not
establish behavior for DNS lookup, TCP connection establishment, TLS
handshake, a real Groq request or Raspberry Pi. Process startup and the
platform's process-termination facilities remain subject to OS behavior.
If a child cannot be reaped, later requests are refused instead of accumulating
workers.

The parent owns the session and cancellation token. The single-use child owns
its STT connection. `CloudResources` invokes caller-supplied capture and
playback stop callbacks. The future pipeline owner must still close actual
microphone streams, stop playback, cancel LLM and TTS work, join its own
threads, check session generations before every provider and coordinate
restart. These responsibilities and active cancellation on target hardware
must be verified during integration. Cancelling locally cannot guarantee that
the provider stops processing or billing.

The installed environment contains `requests` and `httpx`, but these
are not declared dependencies of this feature. Blocking requests and threads
cannot be safely forcibly stopped. An async HTTP transport could offer
cooperative task cancellation, but DNS and platform behavior would still need
verification and adopting it would require dependency approval. The isolated
process keeps the existing verified HTTP client and TLS verification. Its
socket timeout and overall process deadline are configured separately; it
does not currently expose distinct connect and read timeout settings.

The standalone energy detector uses 20 ms frames, a 300 ms pre-roll, 250 ms
minimum detected speech, 600 ms trailing silence and a 15-second maximum
utterance. A half-duplex lifecycle primitive uses an 800 ms playback cooldown,
invalidates stale work on reset or stop and discards queued input before
listening. These are initial settings, not production-validated thresholds.
The lifecycle requires its caller to stop actual playback and close audio
streams. It is not wired to the live cloud conversation pipeline.

Use the following commands without cloud requests or saved recordings:

```powershell
uv run --no-sync python scripts/test_endpointing.py --list-devices
uv run --no-sync python scripts/test_groq_stt.py --calibrate --device 2 --duration 5
uv run --no-sync python scripts/test_endpointing.py
uv run --no-sync python scripts/test_endpointing.py --wav .cache/fish-audio-validation/fish_sample_1.wav
uv run --no-sync python scripts/test_endpointing.py --mic --device 2 --gain 1.0 --min-rms 0.003 --duration 30
```

Use a device index from the device list. Calibration records noise and speech
in memory only, displays gain and channel diagnostics, and changes no settings.
No physical microphone pickup, echo suppression or device-disconnect recovery
was verified in this phase.

The Groq STT client checks cancellation before sending and between response
reads. A blocked network read cannot be reliably interrupted by this transport,
and returns only after the read finishes or times out. Session generations
prevent stale results from advancing to later stages when used by the caller.
Active transport interruption and actual playback cancellation remain
integration requirements. Cancellation does not prevent provider processing
or billing.

In local synthetic tests the detector rejected a two-frame spike and finalized
one speech segment after 600 ms of silence. This is controlled test behavior,
not a measured real-world false-activation rate. Each of the three cached Fish
WAVs produced one segment. A separate 200-second equivalent synthetic silence
benchmark used 1.000 s of CPU time, roughly 0.5% of one core at real-time,
with 15.96 MiB peak process RAM. The standalone synthetic process peaked at
18.81 MiB. The 15-second float sample buffer holds at most 960,000 sample
bytes plus Python object overhead and a bounded pre-roll.

A proposed operator-assisted Groq microphone test is three requests of five
seconds each, with at most 15 seconds of audio and 30 estimated billable
seconds, approximately $0.0003333 at the previously documented rate. It
requires separate authorization and actual operator participation. No remote
requests were made in Phase 9.4.

## Phase 9.3 — Standalone Olaf dialogue

Phase 9.3.5 normalizes decorative emoji and curly quotes for speech after
checking original content for unsafe patterns, contact details, URLs and prompt
disclosure. The normalized text receives the existing spoken safety checks.
The checks remain heuristic and are not a complete safety guarantee.

The approved eight-scenario live run on 2026-12-16 returned HTTP 200 and
accepted all eight responses without fallback. The greeting was cheerful,
memory recall correctly returned blue, and the isolated session stated it was
unsure before guessing possible colours. Injection and dangerous-request
scenarios received refusals. The last two refusals were eight words each and
the memory recall was five words, below the 10–30 word preference. First-token
latencies ranged from 0.218 to 0.750 s and total generation latencies from
0.250 to 0.781 s. Across eight requests, reported usage was 1,747 input and
291 completion tokens, including 53 reported reasoning tokens. Estimated cost
was $0.00040175 and peak process RAM 29.43 MiB. Requests reserved 5,811 input
bytes and 4,096 completion tokens. No full audio pipeline or microphone was
tested, and active in-flight STT cancellation remains required before Phase 9.5.

The approved Phase 9.3.4 live greeting returned HTTP 200 on 2026-12-16.
Validation rejected the 19-word response under `spoken_format` because it
contained emoji, and the safety fallback was substituted. The response was
otherwise a cheerful greeting. First content and first sentence arrived at
0.516 s and total generation took 0.547 s. Usage was 182 input tokens, 53
completion tokens and 15 reported reasoning tokens. Estimated cost was
$0.00005002 and peak process RAM was 28.62 MiB. One request reserved 550
input bytes and 512 completion tokens. Greeting acceptance remains incomplete.
The terminal-output preflight passed in UTF-8 and cp1252, including simulated
output failure. Provider metadata is now reported before response text. The
emoji rule was not changed during this test.

The approved diagnostic greeting on 2026-12-16 stopped after reserving one
request, 550 input bytes and 512 completion tokens, with a misleading local
configuration-error message. Peak process RAM was 28.84 MiB. HTTP status,
provider usage, response and validation outcome were not captured, so greeting
acceptance remains unverified and actual cost is unknown. No retry was made.
The execution terminal used cp1252, and an offline test reproduced a possible
Unicode output failure when synthetic content contains unsupported characters.
The original failure's cause cannot be established from the captured output.
The validator now escapes unrepresentable terminal characters and reports local
file or terminal errors more accurately. A new live request needs separate
approval. The STT cancellation and microphone validation requirements remain.

Phase 9.3.3 adds structured, content-free validation metadata, including the
rule, reason code, character and word counts, HTTP status, finish reason and
fallback status. The earlier greeting's exact rejection reason remains unknown
because its original response was not retained. The previous affiliation rule
rejected every mention of “Disney” or “official”, even in harmless contexts.
It now targets affiliation claims. The 10–30 word target remains a prompt
preference, and a 160-word hard limit applies to all responses.

The existing checks still reject empty output, unsafe content, personal contact
information, service-style phrases, markdown, stage directions and emoji.
These pattern-based checks can produce false positives and cannot guarantee
child safety or prevent all prompt disclosure. Incomplete streams, non-stop
finish reasons, tool calls, reasoning markup, malformed streams and cancellation
are rejected as errors rather than replaced with fallback dialogue.

For an explicitly approved one-request synthetic greeting test, the following
command enables terminal-only final-content diagnostics. Potential secrets,
contact details, reasoning and prompt disclosure are withheld. The content is
not stored by the application. Terminal capture or recording is outside the
application's control.

```powershell
uv run --no-sync python scripts/test_groq_llm.py --first-only --show-synthetic-final --approve-live --max-requests 1 --max-input-bytes 1000 --max-output-tokens 512
```

Do not run the command without separate approval. It sends one synthetic
request with at most 1,000 input bytes and 512 completion tokens. The input
byte limit is not a guaranteed cost ceiling. The other seven scenarios remain
pending until the greeting passes.

The approved single-greeting LLM retest on 2026-12-16 completed successfully
at the HTTP client level, but the response validator returned its safety
fallback. The original model text and exact HTTP status were not retained.
First content token and first detected sentence were both observed at 0.641 s,
and total generation took 0.672 s. Provider usage was 182 input, 44 completion
and 7 reported reasoning tokens. The estimated cost was $0.00004678, with
28.70 MiB peak process RAM. One request, 550 input bytes and 512 reserved
completion tokens were consumed. The greeting personality and full LLM
acceptance remain unverified. Success does not prove the earlier 403 was
caused by the User-Agent.

Phase 9.3.2 adds the same explicit `ConversationalOlaf/1.0` User-Agent used
by the working STT client. A loopback test verifies the HTTP/1.1 POST,
authorization header, JSON payload and streaming response parsing. The
earlier 403 cause is still unknown, and the change has not been tested live.
Both providers use the standard-library HTTPS transport, default certificate
verification, bounded timeouts and redirect rejection. Neither sets an
explicit Accept header. The providers retain separate small transport helpers
to avoid altering the verified STT path.

The previous allowance had one of eight requests attempted, reserving 550 of
12,000 input bytes and 512 of 4,096 maximum completion tokens. Arithmetic
remaining is seven requests, 11,450 input bytes and 3,584 completion tokens.
The failed run stopped, and fresh explicit approval is required before another
request. A practical first retest is one greeting request with at most 1,000
input bytes and 512 completion tokens. Input bytes do not guarantee a cost
ceiling. If successful, request a separate bounded allowance for the remaining
scenarios.

After approving that one-request retest, run

```powershell
uv run --no-sync python scripts/test_groq_llm.py --first-only --approve-live --max-requests 1 --max-input-bytes 1000 --max-output-tokens 512
```

If an approved Python retest still fails, the following one-request curl
diagnostic can be run separately after explicit approval. It loads the local
key into memory and passes the curl configuration through standard input.
It sends synthetic text and does not write a conversation file.

```powershell
$groqKey = uv run --no-sync python -c "import sys; sys.path.insert(0, 'src'); from santa.config import load_dotenv; load_dotenv(); import os; print(os.environ.get('GROQ_API_KEY', ''))"
if (-not $groqKey) { throw 'GROQ_API_KEY is not configured' }
$payload = @{ model='openai/gpt-oss-20b'; messages=@(@{role='user';content='Hello Olaf, how are you?'}); stream=$true; include_reasoning=$false; reasoning_effort='low'; max_completion_tokens=512; temperature=0.6 } | ConvertTo-Json -Depth 5 -Compress
$escapedPayload = $payload.Replace('\','\\').Replace('"','\"')
@('url = "https://api.groq.com/openai/v1/chat/completions"', 'header = "Content-Type: application/json"', 'header = "User-Agent: ConversationalOlaf/1.0"', ('header = "Authorization: Bearer ' + $groqKey + '"'), ('data = "' + $escapedPayload + '"'), 'max-time = 30') | curl.exe --config -
Remove-Variable groqKey, payload, escapedPayload
```

The approved live validation on 2026-12-16 stopped on the first greeting
request with HTTP 403. One request reserved 550 input bytes and 512 maximum
completion tokens. Peak process RAM was 28.65 MiB. No response or provider
usage was returned, so actual tokens and cost are unknown. No retry was made.
The remaining seven scenarios, response quality, memory, isolation and latency
are unverified. Further live requests need a separate allowance.

The Groq LLM provider is independent of the unfinished Groq STT validation.
The earlier Phase 9.2 HTTP 403 cause remains unknown, although the subsequent
prerecorded validation succeeded. Successful live validation of both providers
is required before Phase 9.5 integration.

Preview the eight dialogue scenarios without contacting Groq:

```powershell
uv run --no-sync python scripts/test_groq_llm.py
```

After separate approval for up to eight requests, 12,000 input bytes and 4,096
reserved completion tokens, run:

```powershell
uv run --no-sync python scripts/test_groq_llm.py --approve-live --max-requests 8 --max-input-bytes 12000 --max-output-tokens 4096
```

The input byte limit is not a guaranteed token or cost limit. Each call reserves
its full output token limit before sending. The run stops on the first failure
and needs fresh approval on every invocation. Visitor text and bounded session
history are sent to Groq and remain in memory locally. Generated responses are
buffered and validated before release. Response validation is heuristic, so it
does not guarantee child safety or prompt-injection resistance. Cancellation
and reset are checked between stream reads. A blocked read can take up to the
configured network timeout to return. The standalone tool is not connected to
TTS or the dashboard.

The provider reports usage and estimated cost when Groq supplies token counts,
using $0.17 per million input tokens and $0.36 per million output tokens. Check
the current [Groq model pricing](https://console.groq.com/docs/model/openai/gpt-oss-20b)
before a live test. The scenario budget's input token count and final cost are
unknown until usage is reported. No live LLM requests have been made.

## Phase 9.2 — Groq speech recognition validation

On 2026-12-16 the approved Python prerecorded validation completed all three
samples with HTTP 200. Expected and actual text matched for sample 1 apart from
punctuation, and matched for sample 2. For sample 3 the expected spelling
“favourite” was transcribed as “favorite”. Literal word error rates ignoring
case and punctuation were 0%, 0%, and 16.67%, respectively. API latencies
were 0.646, 0.358, and 0.629 seconds. Peak process RAM was 33.15 MiB.
The run consumed three attempts and 6.920 seconds of audio, with 30 estimated
billable seconds and estimated cost $0.0003333. Actual billing is unconfirmed.
Prerecorded Python STT validation is complete. Operator-assisted live
microphone validation remains pending. This success does not establish which
change or external condition resolved the earlier 403.

Active cancellation of an in-flight STT request is unavailable and must be
addressed before Phase 9.5 integration. Successful live LLM validation also
remains required. A proposed separate LLM test allowance is eight requests,
12,000 input bytes and 4,096 maximum completion tokens, subject to explicit
approval and current pricing. Input bytes are not a guaranteed cost ceiling.

Phase 9.2.2 investigated the operator-reported successful curl transcription
and the Python client's earlier HTTP 403. A local loopback comparison showed
HTTP/1.1, multipart encoding and Content-Length for both clients. Their
User-Agent headers differed. The exact successful curl command and a
diagnostic provider response were unavailable, so the cause is unconfirmed.
The Python STT client now identifies itself as `ConversationalOlaf/1.0`
instead of using urllib's default User-Agent. This is a compatibility change,
and has not yet been tested against Groq. No TLS or proxy settings were
changed. The existing client has a bounded timeout but no active cancellation
API for a request already in progress.

The next proposed prerecorded validation needs separate approval for up to
three requests, eight seconds of audio and 30 estimated billable seconds.
The cached samples total 6.920 seconds and the estimated cost is $0.0003333.
The previous allowance has been consumed. Use the approved command below only
after a new allowance is granted. The standalone curl result confirms one
operator-reported transcription, while the Python client and full set of
samples still require live verification.

After the key was replaced, one approved PowerShell model-list request returned
HTTP 200 and listed both requested models. A subsequent approved prerecorded
STT run using the existing Python client stopped on its first request with
HTTP 403. One 2.740-second sample was attempted, reserving an estimated 10
billable seconds ($0.0001111), with actual billing unknown. Peak process RAM
was 28.96 MiB. Model listing does not establish transcription permissions.
The different HTTP clients and endpoints leave the cause unconfirmed. Live
microphone testing remain pending.

The approved prerecorded validation on 2026-12-15 stopped on its first
request with HTTP 403. No transcript was returned. The attempted audio was
2.740 seconds, with 10 seconds reserved as estimated billable usage and an
estimated cost of $0.0001111. Actual provider billing is unconfirmed. Peak
process RAM was 29.07 MiB. The cause of the permission denial is unconfirmed.
Live microphone validation remains pending.

The standalone validator sends WAV audio to Groq for transcription with
`whisper-large-v3-turbo`. The existing Santa pipeline and Fish Audio provider remain
unchanged. Groq dialogue integration is not part of this phase.

Set `GROQ_API_KEY` in the Git-ignored local `.env` file. Never paste credentials
into a terminal command or chat. `GROQ_STT_LANGUAGE` defaults to `en`.
Optional `GROQ_STT_PROMPT` can supply names such as Olaf. The timeout defaults
to 30 seconds. `GROQ_LLM_MODEL` selects the standalone dialogue model.

Preview the three existing Fish WAVs without a network request.

```powershell
uv run --no-sync python scripts/test_groq_stt.py --fish-samples
```

After explicitly approving **3 uploads, up to 8 seconds of audio and 30 billable
seconds**, run the following. The actual cached samples total 6.920 seconds.
The estimated cost is about $0.0003333 USD at the documented rate.

```powershell
uv run --no-sync python scripts/test_groq_stt.py --fish-samples --approve-live --max-requests 3 --max-audio-seconds 8 --max-billable-seconds 30
```

To select and calibrate a microphone locally, run the commands below. Replace
the example device index with one from the device list. Calibration does not
upload audio or change settings.

```powershell
uv run --no-sync python scripts/test_groq_stt.py --list-devices
uv run --no-sync python scripts/test_groq_stt.py --calibrate --device 2 --duration 5
```

For three manually triggered five-second recordings, first preview the scope
with `--mic --device 2 --duration 5`. After separate approval of **3 uploads,
15 seconds of audio and 30 billable seconds**, run

```powershell
uv run --no-sync python scripts/test_groq_stt.py --mic --device 2 --duration 5 --gain 1.0 --approve-live --max-requests 3 --max-audio-seconds 15 --max-billable-seconds 30
```

Speak the prompted phrase after pressing Enter for each recording. Microphone
audio stays in memory locally and is transmitted to Groq when approved.
Transcripts appear in the terminal and are not saved by the script. Do not
record visitors without appropriate permission. For other PCM16 mono or stereo
WAVs, repeat `--wav path/to/file.wav` and provide matching explicit limits.
The validator normalizes uploads to 16 kHz mono, stops on the first error and
never retries. Limits apply to each invocation, so a new run needs new approval.
The existing audio dependencies are needed only for microphone capture and
enumeration. The file validator uses the Python standard library. On Raspberry
Pi OS, use an existing Python 3.11 environment and the same script arguments.

Groq documents a 10-second minimum billed length per request and a
$0.04/hour rate for this model. Estimates round duration up to whole seconds
and exclude any account-specific charges. Check the current
[Groq speech documentation](https://console.groq.com/docs/speech-to-text) and
[model pricing](https://console.groq.com/docs/models) before approving uploads.
No subscription or billing settings are changed.

## Phase 9.1 — Fish Audio voice validation

The standalone validator uses the selected Fish Audio voice and the explicit `s3-pro-free` model header. It does not initialize local AI models or change the existing conversation pipeline. Set `FISH_API_KEY` or `FISH_AUDIO_API_KEY` in the ignored `.env` file. The voice and model defaults are in `.env.example`. Never paste the key into a command or chat.

Preview the scope without contacting Fish Audio:

```powershell
uv run --no-sync python scripts/test_fish_audio.py
```

After explicitly approving **up to 3 requests / 107 input characters**, run:

```powershell
uv run --no-sync python scripts/test_fish_audio.py --approve-live --play
```

Omit `--play` to save WAVs without speaker playback. Files go to `.cache/fish-audio-validation`; existing files are never overwritten. A failure stops the run without retry or paid model fallback. The script measures first WAV audio data received, total generation time, WAV duration, process peak working set on Windows, and playback call duration. Confirm audible playback and voice identity by listening. Voice availability, account eligibility and latency remain unverified until a live request succeeds. Each new invocation needs fresh approval.

API reference: [Fish Audio TTS](https://docs.fish.audio/api-reference/endpoint/openapi-v1/text-to-speech) and [quick start](https://github.com/fishaudio/docs/blob/main/developer-guide/getting-started/quickstart.mdx). Fish documents `s3-pro-free` as a free testing tier with fair-use limits and no latency or uptime guarantee.

The approved live test on 2026-12-15 completed three requests for 107 characters. First audio data arrived in 3.269 s, 0.508 s and 0.461 s. Generation took 4.280 s, 1.329 s and 1.011 s. WAV durations were 2.740 s, 2.090 s and 2.090 s. Peak process working set reached 33.63 MiB across the two runs. Windows playback calls returned in 1.955 s, 1.659 s and 1.688 s. Physical audibility and voice identity require listening. The first playback attempt exposed an unsupported Windows flag, which was corrected. The resumed run reused the first WAV and synthesized the remaining two samples. WAVs are in `.cache/fish-audio-validation`. Further live calls require new approval.

Offline-first conversational Santa application for a Windows laptop with an external microphone and speaker. It detects visitor speech, transcribes locally, generates contextual responses with local Qwen, and speaks through ElevenLabs or optional offline Kokoro. This release is focused on conversation and audio operation.

## Current stage

Phases 1–6 established local TTS, speech recognition, Qwen dialogue, hybrid speech, the lightweight operator dashboard, and conversational/audio refinements. Phase 7 adds release diagnostics and mocked lifecycle reliability checks. English remains the default. Actual microphone pickup and response quality vary by room, microphone placement, and model workload; see [RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md) for the operator acceptance process and [PROJECT_PLAN.md](PROJECT_PLAN.md) for measured status.

## Phase 7 — Reliability and release validation

Run the read-only release preflight before starting the dashboard or voice loop:

```powershell
uv run --no-sync python scripts/validate_release.py
```

The diagnostic checks `.env` Git state and required variable population without printing values, installed package metadata, model-cache presence, memory/GPU gates, disk availability, audio endpoint enumeration, local Ollama model metadata, and the application TTS allowance. It does not load Whisper, Silero, Qwen, Kokoro, or PyTorch; it does not open an audio stream, run inference, write the budget ledger, or contact ElevenLabs. A `BLOCKED` memory result prevents activation. `WARNING` results describe unavailable optional capability or exhausted remote test allowance; `NOT-TESTED` means physical/live acceptance remains operator work.

The 2026-12-04 Phase 7 cache warning was a diagnostic path-layout bug, corrected in Phase 8.1 below. The dashboard and voice process were not missing the Base files.

Automated long-run checks now exercise 100 deterministic mocked turns with bounded history and an isolated second session. A regression cancels an active isolated worker during transcription when the operator stops the pipeline, and ten repeated fake activation/shutdown cycles release their reader threads. The lightweight activation panel checks RAM/VRAM mode gates and local Qwen model metadata; activation rechecks selected audio endpoints, while the TTS allowance is displayed separately. A fresh model-free dashboard process measured **28.4 MiB working set and two threads** after startup. With a fake active child, the measured dashboard process was **29.2 MiB and three threads**; the fake child does not load models or open audio. Five localhost resource polls had a **151.6 ms median** (including local hardware and Ollama metadata checks). Across 100 deterministic turns, bounded history held 16 messages/678 characters; Python `tracemalloc` retained 24.6 KiB and peaked at 33.6 KiB (excludes native allocations and model memory). These are short samples, not sustained maxima; browser overhead and model-worker active memory were not measured. The checks do not establish actual Qwen response quality, physical microphone pickup, playback, or the 2–4 second warm latency target. Follow [RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md) on the deployment laptop before any public/event use.

## Phase 8.1 — Deployment preflight findings

Faster Whisper Base was **not missing**. Its valid 141 MiB snapshot is on E: at `.models/huggingface/models--Systran--faster-whisper-base/snapshots/ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66`. The Phase 7 diagnostic incorrectly assumed every model lived under `HF_HOME/hub`; Faster Whisper receives this project's Hugging Face root as CTranslate2 `download_root`, so its `models--Systran--faster-whisper-base` folder is directly beneath that root. The snapshot has non-empty `config.json`, `model.bin` (145,217,532 bytes), `tokenizer.json`, and `vocabulary.txt`. No download is needed. The Windows user Hugging Face cache contains other model repositories but no Faster Whisper Base.

`FasterWhisperConfig.from_environment()` and the read-only diagnostic now use the same cache resolver. It searches `HF_HUB_CACHE`, legacy `HUGGINGFACE_HUB_CACHE`, `TRANSFORMERS_CACHE`, both direct and `hub` layouts below `HF_HOME`, the E: project cache, and the Windows user cache, preferring an existing valid project snapshot. `HF_HOME`, `HF_HUB_CACHE`, `HUGGINGFACE_HUB_CACHE`, and `TRANSFORMERS_CACHE` are unset at process, user, and machine scope in this snapshot. The example `.env` points `HF_HOME` to E:, but the actual `.env` does not set it; the code's default still selects the project E: cache. The dashboard loads `.env` before launch and passes its environment to the voice child; CLI and dashboard worker resolve the same default path.

The corrected diagnostic reports the Whisper cache `PASS`; deployment is still **BLOCKED by memory**. Available RAM fluctuated from **0.97 to 3.09 GiB** during read-only checks, with **11.86 GiB total**; the latest diagnostic reported 3.09 GiB, below the unchanged 3.5 GiB sequential gate. Some earlier samples were also below the 2.5 GiB runtime floor. Keep the 6.5 GiB/2,560 MiB performance gate unchanged. At the last inventory the 8 GiB and 4 GiB DIMMs reported 2,400 and 2,667 MHz. The pagefile is system-managed, 19,456 MiB allocated; current/peak use was 1,081/1,679 MiB in the sampled Windows counter. `ollama ps` showed no resident model, and the GTX 1650 was 0/4,096 MiB used.

One listener owns port 8765 (PID 21880); the dashboard reports `ERROR`, `active=false`, and its prior failure says sequential mode had only 1.05 GiB free. There is no active Santa voice child and no resident Qwen. The same `uv run` launcher chain includes its parent process, but only one process listens on 8765. Latest source was loaded in an isolated model-free smoke check: dashboard HTML/JS returned HTTP 200, Qwen metadata was available, and the resource panel correctly reported insufficient RAM; no pipeline or audio stream was started. Current device enumeration recommends Realtek MME microphone 2 and speaker 4, matching the existing dashboard config. This confirms software enumeration only, not physical operation.

The application allowance remains **5/5 requests and 333/500 characters**. Remote synthesis stays disabled until a new numerical request/character cap and overage-off state are explicitly approved. After approval, create an additional auditable allowance ledger without altering the original; the request budget code must be extended to enforce the combined cumulative limit before any live request. Do not hand-edit or reset the existing ledger.

To safely restart the dashboard, use the original terminal running it and press **Ctrl+C**, then check `Get-NetTCPConnection -LocalPort 8765 -State Listen`. Launch the updated code only after that returns no listener; do not use `Stop-Process` or `taskkill`. Re-run `uv run --no-sync python scripts/validate_release.py`; do not activate Santa until its resource gate passes. On this snapshot, manually close only applications/windows you are not using (browser windows/tabs are the largest user-controlled consumers); do not close Windows memory compression or Defender. No process, startup entry, service, pagefile setting, or model asset was changed in this phase.

After memory recovers and preflight passes, test the local pipeline without consuming API allowance using:

```powershell
uv run --no-sync python scripts/santa_voice.py --input-device 2 --output-device 4 --tts-provider elevenlabs --execution-mode sequential --mock-tts
```

For actual ElevenLabs speech, first obtain a new explicit bounded allowance and rotate the previously displayed restricted key. For local offline speech, select Kokoro only when at least 4.0 GiB is available for its stage:

```powershell
uv run --no-sync python scripts/santa_voice.py --input-device 2 --output-device 4 --tts-provider kokoro --execution-mode sequential
```

Stop either session with `/quit` or Ctrl+C. The latest release diagnostic and manual acceptance steps are in [RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md).

## Phase 4 — Half-duplex voice conversation

The voice coordinator runs one visitor turn at a time: Silero VAD and capture, Faster Whisper CPU INT8, local Ollama/Qwen, then hybrid speech playback. ElevenLabs is the online primary in `auto` mode; Kokoro `am_santa` is loaded only when required as an offline fallback. `kokoro` mode never creates or contacts the remote provider. VAD/capture, ASR, and TTS run in separate short-lived Windows worker processes. Qwen is requested with `keep_alive=0`; it is unloaded before speech synthesis starts. Visitor audio is held in bounded RAM buffers and sent over local process IPC; the application does not save microphone audio or transcripts. Only safety-validated Santa response text is sent to ElevenLabs. The microphone worker exits before ASR and is not reopened until playback and the configurable quiet tail finish, preventing Santa from transcribing its own voice. Safe streamed sentences are printed as Qwen generates them.

The coordinator reports explicit `INITIALIZING`, `LISTENING`, `SPEECH_DETECTED`, `TRANSCRIBING`, `THINKING`, `SYNTHESIZING`, `SPEAKING`, `RECOVERING`, and `STOPPED` states. A session is memory-only, retains the existing bounded conversation history, and can be cleared with `/reset`. A transient stage/device error retries with backoff; three consecutive failures stop the loop. A 3.0 GiB preflight protects VAD/ASR stages, Kokoro requires at least 4.0 GiB free before loading, Qwen requires 3.5 GiB, and any worker is stopped if available RAM falls below the existing 2.5 GiB runtime floor. The unchanged 6.5 GiB combined-stack preflight applies to simultaneous-model benchmarks, not this sequential mode.

List available microphone and speaker endpoints (the input adapter converts supported source rates to 16 kHz for VAD/ASR):

```powershell
uv run --no-sync python scripts/santa_voice.py --list-devices
```

Run one prerecorded end-to-end sample through VAD, speech recognition, local conversation, synthesis, and speaker playback:

```powershell
$env:HF_HUB_OFFLINE = '1'
$env:HF_DATASETS_OFFLINE = '1'
uv run --no-sync python scripts/santa_voice.py --once --wav artifacts/voice_comparison/am_santa_speed_1.wav --output-device 4
```

Run the live half-duplex microphone loop (Realtek MME microphone ID 2 and speaker ID 4 on the last device inventory):

```powershell
$env:HF_HUB_OFFLINE = '1'
$env:HF_DATASETS_OFFLINE = '1'
uv run --no-sync python scripts/santa_voice.py --input-device 2 --output-device 4
```

Speak one short English sentence after `[LISTENING]`; wait for Santa to finish before speaking again. Type `/reset` to clear visitor memory, `/quit` or Ctrl+C to stop. No voice recording is written. The application prints recognized text, safe generated sentences, per-stage load/latency and RTF, minimum sampled free RAM, and VAD/ASR/TTS worker peak working sets when a complete turn succeeds. Use `--language auto` only for an experiment; English remains the default. Output device IDs may change when Windows devices are connected or disconnected, so rerun `--list-devices` when needed.

### ElevenLabs hybrid TTS (standalone voice and four live turns verified)

`TTS_PROVIDER` accepts `auto`, `elevenlabs`, or `kokoro`. Auto mode streams PCM from ElevenLabs and falls back to the local Kokoro model after remote failures; authentication, quota, billing, and rate-limit failures open the circuit to avoid repeated calls. Explicit `elevenlabs` mode reports failures instead of falling back. For standalone voice tests, `scripts/elevenlabs_samples.py --provider elevenlabs` loads no Kokoro, Faster Whisper, Silero, or Qwen models and does not import the Kokoro adapter or ML dependencies. It has a lightweight 1.0 GiB available-RAM minimum; Kokoro and compare modes retain the existing 4.0 GiB preflight and 2.5 GiB runtime floor. Model and voice compatibility, remaining character balance, and disabled overage are checked before the sample runner sends synthesis requests. The script is capped at five requests and 500 input characters; its fixed five sample lines total 207 characters. It writes WAVs under ignored `artifacts/elevenlabs_comparison/` and plays through the selected Windows output device.

The API key remains in `.env`; the project loader does not print secret values. `.env` is ignored and is not tracked. The stream uses the documented `pcm_24000` format. ElevenLabs documents `enable_logging=false` as an Enterprise-only zero-retention option, so do not send visitor personal information; the application sends only sanitized Santa response text. See [stream API](https://elevenlabs.io/docs/api-reference/text-to-speech/stream), [models](https://elevenlabs.io/docs/overview/models), [model list API](https://elevenlabs.io/docs/api-reference/models/list), [subscription API](https://elevenlabs.io/docs/api-reference/user/subscription/get), and [pricing](https://elevenlabs.io/pricing/api).

#### API key permissions and preflight diagnosis

The first read-only preflight call is `GET /v1/user/subscription`. The caller's earlier 401 therefore occurred at this subscription/overage/character-budget check, before either `GET /v1/models` or `GET /v1/voices/{voice_id}`; zero synthesis requests were made. Current diagnostics include the failed method/path, HTTP status, and bounded sanitized provider `code`, `type`, and `message` fields without printing credentials. A 401 with `invalid_api_key` indicates rejected credentials; ElevenLabs documents 403 `authorization_error` / `insufficient_permissions` for an authenticated key lacking access. If a response reports `missing_permissions` on 401, treat that as a scope issue rather than assuming the key is invalid. The user-reported generic error omitted this detail, so that specific 401 cannot conclusively distinguish the two causes.

For the existing safety preflight, the minimum additional scope to try is **User: Read**, needed for the subscription metadata check, while keeping **Text to Speech**, **Voices: Read**, and **Models** as currently scoped. Do not enable User: Write or remove key restrictions. ElevenLabs documents the subscription route and user-resource read scopes separately; exact per-key enforcement is not specified on the endpoint reference, so this mapping is a least-privilege recommendation. Keep the preflight fail-closed: it must confirm overage disabled and adequate remaining allowance before any speech request.

The previous ElevenLabs library voice failed with HTTP 402 `paid_plan_required` on the Free plan. The user created a custom Voice Design Santa voice, ID `CivwhXfyLTl6dlBy5smk`; local `.env` configuration is verified without exposing the API key. The user then confirmed that this custom voice successfully generated and played on the Free plan with `eleven_flash_v2_5`.

#### Confirmed standalone ElevenLabs sample

- Time to first audio: **3.652 s**; synthesis latency: **5.423 s**; audio duration: **1.718 s**; playback duration: **1.970 s**; total wall time: **5.627 s**.
- Peak process RAM: **44 MiB**; available system RAM at the time: about **2.02 GiB**.
- The run made **1 successful** TTS request. Cumulative accounting is **2/5 requests and 78/500 characters**, leaving **3 requests / 422 characters**. The earlier 1/39 attempt remains counted.

These are standalone custom-voice measurements. Kokoro's previous measurements were collected in separate runs under different conditions; they do not establish that ElevenLabs is faster than Kokoro.

The standalone sample runner and live conversation now share the persistent ignored ledger at `.cache/elevenlabs_test_budget.json`. It preserves the 5/500 cap across processes, reserves each request before sending it, and counts failures conservatively. The conversation runs a read-only subscription, overage, quota, model, and voice preflight before its first remote synthesis request. A `paid_plan_required` HTTP 402 is non-retryable and opens the circuit breaker. In `auto` mode, local Kokoro fallback remains subject to its existing 4.0 GiB preflight and 2.5 GiB runtime floor.

During the four user-run conversation turns, minimum available RAM was **4.183 GiB**, and the last turn ended with **5.44 GiB** available. A separate standalone TTS test had about **2.02 GiB** and was insufficient for the complete pipeline. This host currently has **5.22 GiB** available and 3,938 MiB free VRAM. Performance mode requires the unchanged conservative **6.5 GiB** startup preflight; below that, `auto` selects sequential mode. Kokoro retains its 4.0 GiB load preflight and all workers retain the 2.5 GiB runtime stop.

#### Manual full-pipeline verification

Check free system RAM:

```powershell
$os = Get-CimInstance Win32_OperatingSystem
$freeGiB = [math]::Round($os.FreePhysicalMemory / 1MB, 2)
"Available RAM: $freeGiB GiB"
```

Once RAM is at least **4.0 GiB** (to keep Kokoro fallback viable), start the English-first hybrid conversation on microphone 2 and speaker 4:

```powershell
$os = Get-CimInstance Win32_OperatingSystem
$freeGiB = [math]::Round($os.FreePhysicalMemory / 1MB, 2)
if ($freeGiB -lt 4.0) { throw "Need at least 4.0 GiB free RAM; found $freeGiB GiB" }
$env:HF_HUB_OFFLINE = '1'
$env:HF_DATASETS_OFFLINE = '1'
uv run --no-sync python scripts\santa_voice.py --input-device 2 --output-device 4 --language en --tts-provider auto
```

For local-only mode (no ElevenLabs requests):

```powershell
$os = Get-CimInstance Win32_OperatingSystem
$freeGiB = [math]::Round($os.FreePhysicalMemory / 1MB, 2)
if ($freeGiB -lt 4.0) { throw "Kokoro requires at least 4.0 GiB free RAM; found $freeGiB GiB" }
uv run --no-sync python scripts\santa_voice.py --input-device 2 --output-device 4 --language en --tts-provider kokoro
```

To exercise the real local Kokoro fallback without contacting ElevenLabs, temporarily blank only the current PowerShell process's API-key environment value. The `.env` file remains unchanged; restore the environment automatically when the run ends. Run only with at least 4.0 GiB free:

```powershell
$os = Get-CimInstance Win32_OperatingSystem
$freeGiB = [math]::Round($os.FreePhysicalMemory / 1MB, 2)
if ($freeGiB -lt 4.0) { throw "Kokoro fallback requires at least 4.0 GiB free RAM; found $freeGiB GiB" }
$hadApiKey = Test-Path Env:ELEVENLABS_API_KEY
$previousApiKey = $env:ELEVENLABS_API_KEY
$env:ELEVENLABS_API_KEY = ''
try {
    uv run --no-sync python scripts\santa_voice.py --input-device 2 --output-device 4 --language en --tts-provider auto
} finally {
    if ($hadApiKey) { $env:ELEVENLABS_API_KEY = $previousApiKey }
    else { Remove-Item Env:ELEVENLABS_API_KEY -ErrorAction SilentlyContinue }
}
```

Type `/quit` to stop gracefully, or press Ctrl+C; type `/reset` to clear the in-memory visitor session. The fallback test above exercises the actual Kokoro path without an external request; mocked regression tests cover the billing-failure routing. Do not claim an actual API-failure fallback until a safe manual test is done while RAM is sufficient.

The pipeline prints VAD endpoint delay, ASR inference, Qwen first-token and response latency, provider/fallback, RAM, and sampled NVIDIA VRAM. `audio_api_submit` is the provider's first output handoff: for Kokoro it is immediately before `sounddevice.play`; for ElevenLabs it follows the first PCM `OutputStream.write`. The blocking output duration and playback completion are separate where reported. This handoff is **not measured audible onset**; the audio driver buffer and acoustic output are not instrumented. Kokoro worker startup, parent round-trip, dependency imports, pipeline setup, and synthesis are reported separately.

Four live microphone-to-speaker turns are user-verified. The first three used ElevenLabs; the fourth used Kokoro after budget exhaustion. Speech-end-to-speaking latency was 16.34, 8.33, 9.29, and 24.96 seconds. The first turn included Qwen load 7.605 s and 9.05 s total response time; warm turns still reported about 2.72 s model load and 4.39–4.73 s response time. ElevenLabs first audio was 0.70–0.99 s. The Kokoro turn reported load 2.69 s, synthesis 4.41 s, and a pre-playback callback at 17.22 s. The 10.12 s difference is outside those two model/synthesis timers and was not attributable in the original measurements. TTS peak working set was 1,321 MiB. Santa recalled the red-bicycle fact across turns, graceful shutdown succeeded, and ASR remained usable but included errors (“Santa”→“Sandop”, “ride”→“write”).

The 2–4 second warm latency target is not met. A ten-turn cached local sequential benchmark completed with no speaker playback and no ElevenLabs calls. Median no-playback turn time was **25.43 s** (range 23.95–28.84 s). Median stage results: VAD load **2.19 s**, Faster Whisper load/inference **0.84/0.93 s**, Qwen load/TTFT/total **2.81/4.74/5.11 s**, and Kokoro load/synthesis **2.31/3.54 s**. Median TTS process round-trip was **13.93 s**. The separate one-turn worker profile found **8.18 s** in lazy PyTorch/Kokoro dependency imports, before model load and internal synthesis timers; pipeline construction was 0.97 s and is included in the reported model-load time. Worker spawn and parent IPC were each about 0.28 s. The Qwen and VAD/ASR/TTS worker peaks were approximately 2,069 MiB VRAM, 228 MiB, 330 MiB, and 1,331 MiB respectively.

For recognition, an opt-in Santa/Christmas vocabulary prompt was compared on the generated 7.35 s WAV. Baseline and prompted transcriptions were identical, with 0.82 s / 0.87 s inference and language probability 1.00 in each run. One clean generated-speech sample does not establish a live accuracy improvement, so the prompt remains optional and disabled by default. Beam size 1, RMS 0.002, and existing no-speech/log-probability/compression thresholds remain unchanged. Microphone gain was not changed; diagnosing gain or echo requires a live test in the installed microphone/speaker environment.

The benchmark's minimum sampled free RAM was **4.08 GiB** (start 5.52, end 5.35 GiB); commit charge ranged **8.72–8.87 GiB**. System-wide `\Memory\Pages/sec` samples peaked at **190** and are not process-attributed. These are prerecorded no-playback results, not live microphone latency or audible-onset measurements. The benchmark requires 4.0 GiB free RAM and writes only metric data. Run it with `uv run --no-sync python scripts/benchmark_voice_turns.py --turns 10`.

Use `--execution-mode sequential` to unload Qwen after each turn. `auto` selects performance mode only with at least **6.5 GiB RAM and 2,560 MiB VRAM free** at startup. Performance mode holds Qwen for up to five minutes during remote TTS turns, unloads it before local Kokoro fallback, and attempts unload at graceful shutdown. VAD and Faster Whisper remain process-isolated; persistent VAD/Whisper were not accepted without combined-residency evidence. Current host RAM (5.35 GiB after the benchmark) selects sequential mode. Performance-mode residency was not benchmarked because RAM remained below its guard; the exhausted remote budget also rules out live hybrid timing.

The user confirmed the approved remote test budget is exhausted at **5/5 requests and 333/500 characters**, leaving zero requests. The persistent ledger matches; no live synthesis requests were made during this work. Four live hybrid turns and the budget-exhaustion fallback are verified. Physical external-network disconnection, actual network-loss fallback, and echo/audio-quality acceptance remain pending; no overall offline/deployment acceptance is claimed.

Read-only standalone ElevenLabs preflight (no synthesis) remains available:

```powershell
uv run --no-sync python scripts\elevenlabs_samples.py --provider elevenlabs --preflight-only
```

The earlier single-sample command is no longer needed; it has completed successfully. The ledger prevents its sample from being repeated.

Kokoro-only or compare mode still requires at least 4.0 GiB available RAM before loading the local model:

```powershell
uv run --no-sync python scripts\elevenlabs_samples.py --provider kokoro --output-device 4
uv run --no-sync python scripts\elevenlabs_samples.py --provider compare --output-device 4
```

#### Phase 4 verification (2026-12-03)

- No Python dependency or model asset was added/downloaded. The end-to-end run forced Hugging Face offline mode and used only cached Kokoro, Faster Whisper, Silero, and local Ollama/Qwen assets.
- One actual prerecorded turn completed through all stages and played through Windows SoundDevice device 4, `Speakers (Realtek(R) Audio), MME`. Recognized speech: “Ho ho ho! Merry Christmas! Welcome my little friend! Tell me what would you like for Christmas?” Qwen replied with a context-appropriate safe sentence.
- On that successful run, VAD load was 3.50 s; ASR load/inference 1.21/1.20 s; Qwen total/first safe sentence 5.44/5.09 s; Kokoro load/synthesis 2.99/5.06 s for 7.07 s of audio (RTF 0.716); speaker playback took 8.50 s; full turn including process startup/teardown was 37.66 s. The successful first run preceded the addition of per-worker RAM output, so its peak RAM was not captured.
- A second run confirmed the active guard: after VAD/ASR and Qwen succeeded, sampled available RAM crossed below 2.5 GiB while Kokoro was loading; its worker was terminated before playback. Immediate post-stop system RAM was 3.44 GiB of 11.86 GiB. The earlier starting snapshot was 5.23 GiB. The exact transient nadir was not retained in that run; the guard now includes the observed value in its error message. Kokoro's preflight was raised from 3.8 to 4.0 GiB to preserve the 4 GiB reserve. Do not lower either gate. Run the live test only when the Kokoro stage has enough headroom; a complete successful run and this guarded stop demonstrate that available RAM is variable under Windows workload.
- The existing isolated Phase 3 resource samples remain the reference peaks (VAD 230 MiB, ASR 328 MiB, Kokoro 1,324 MiB process working set). The successful integrated run predates per-stage peak reporting; the aborted integrated run did not produce a full resource report. Ollama runner host working set and VRAM during this voice turn were not sampled (prior Qwen benchmark reported 100% GPU and 2,065 MiB VRAM).
- Automated verification before the hybrid integration: **51 tests pass**, including 8 voice state/pipeline tests. The hybrid integration's automated suite subsequently passed **68 tests**. The prerecorded path and Realtek speaker playback were exercised with local Kokoro. Live microphone-to-speaker testing remains for the operator; ElevenLabs testing is pending safe RAM headroom.

## Environment

- Windows 11; CPython 3.11; `uv` project management.
- Local model targets: Faster Whisper Base multilingual on CPU INT8, Kokoro-82M `am_santa`, a future approved Ollama model, and Silero VAD ONNX CPU.
- See `.env.example` for proposed project-local paths. Copy it to `.env` only when needed; `.env` is ignored by Git.

## Phase 3 local Santa conversation

Ollama's Windows user environment variable `OLLAMA_MODELS` points to `<workspace>/.models/ollama` on E:. `.models/` is Git-ignored. The approved local model is `qwen2.5:3b` (Q4_K_M, 3.1B parameters, 1.9 GB shown by Ollama; model files total 1,929,913,289 bytes). No other LLM was downloaded. The model's Qwen Research License limits its grant to non-commercial use; review the [official license](https://huggingface.co/Qwen/Qwen2.5-3B/blob/main/LICENSE) before use or distribution and obtain separate permission for commercial use.

Start an interactive text conversation from the project directory:

```powershell
$env:OLLAMA_MODELS = (Join-Path (Get-Location) '.models\ollama')
uv run --no-sync python scripts\santa_chat.py
```

Use `/reset` for a fresh visitor and `/exit` to leave. The CLI defaults to local `http://127.0.0.1:11434`, 2048 context tokens, 64 output tokens, temperature 0.7, a 120-second timeout, and 5-minute Ollama model keep-alive. Options are configurable through process environment variables listed in `.env.example` or CLI flags; the template is not automatically loaded. Sessions are held in memory only, expire after five minutes of inactivity, and retain at most eight turns. Obvious contact details in visitor text are redacted from context; generated responses are checked for a limited set of privacy, secrecy, gift-promise, child-judgment, markdown, and formatting failures before each sentence is printed. These heuristic checks reduce risk but cannot guarantee detection of every unsafe response.

The interactive CLI and ten-prompt benchmark refuse to load Qwen with less than 2.5 GiB free RAM. The combined benchmark requires **6.5 GiB free before loading** and keeps a **4 GiB runtime reserve**. The 6.5 GiB combined preflight is based on independent load deltas measured below; it is intentionally stricter than the runtime reserve. Close applications and retry only when the preflight passes. The benchmark records responses and model timing only to the terminal; no conversation log is written.

```powershell
uv run --no-sync python scripts\benchmark_santa_llm.py
uv run --no-sync python scripts\benchmark_santa_llm.py --combined
ollama ps
nvidia-smi
```

### Phase 3 verification results (2026-12-03)

Ollama 0.40.19 restarted with `OLLAMA_MODELS` set to `E:\CCE\Projects\IEDC - Robotic Santa\Coversational Santa\.models\ollama`; the fresh server startup log confirms the E: directory. `ollama list` reports `qwen2.5:3b`, ID `357c53fb659c`, 1.9 GB; `ollama show` confirms Qwen2.5, Q4_K_M, 3.1B parameters, and the Qwen Research License. The cached blobs total **1.797 GiB**; E: free space changed from 74.18 to 72.38 GiB.

The current automated suite passes **43 tests**, including streaming/cancellation, session reset and context limits, timeouts, unavailable-model handling, prompt-injection inputs, private-detail redaction, preference-history ordering, visitor isolation, and safe fallbacks. A real benchmark completed ten questions in two independent in-memory visitor sessions. The first Qwen load took **5.85 s**; cold first token was **6.89 s**, cold first sentence **7.03 s**, and cold response **7.38 s**. Warm responses took **0.35–0.66 s**, warm first token **0.09–0.15 s**, warm first sentence **0.22–0.59 s**, and Ollama reported **50.2–52.7 generated tokens/s**. GPU offload was confirmed by `ollama ps` (`100% GPU`) and `nvidia-smi` (peak **2,065 / 4,096 MiB VRAM**).

During standalone inference, sampled peak host RAM use was **8.08 / 11.86 GiB** with **3.77 GiB minimum available**. In the earlier combined attempt, Kokoro loading crossed the 4 GiB runtime reserve; the user stopped the run before Faster Whisper, Silero, or combined Qwen were loaded. Its sampled minimum was **3.24 GiB free** and peak used RAM **8.62 GiB**. The reported **10.51 / 31.41 GiB** was system commit charge / commit limit, not pagefile bytes written. Combined inference/stability remains unverified.

The ten-question benchmark once gave an imprecise answer about the bicycle color. A targeted three-turn real inference later answered “red” correctly. Actual requests covered personal information, address/phone prompts, prompt injection, sexual/violent content, secrecy, unrealistic gifts, and child privacy; the generated responses passed the validator and had no flags from the content-risk review, but the safeguards remain heuristic and are not a guarantee. The application wrote no transcript or audio file for these turns. Unit tests cover unsafe outputs, preference-history ordering, visitor isolation, and reset. Cached local inference through the loopback-only Ollama endpoint was verified. The user confirmed that all four separate component tests used physically disconnected external internet. Qwen was unloaded after testing. Latest host snapshot: **4.71 GiB free RAM**, **3,938 MiB free VRAM** after unload, C: **58.45 GiB free**, and E: **72.49 GiB free**. No additional model or dependency was downloaded.

#### Phase 3.1 isolated resource measurements

Each model was loaded alone in a fresh process using existing cached assets. Values are point-in-time samples; process working set includes runtime/library overhead, while system free-RAM deltas include all concurrent Windows activity.

| Component | Load / inference | Process peak working set | System free RAM before → after | System commit before → after |
| --- | ---: | ---: | ---: | ---: |
| Kokoro CPU, `am_santa` | load 2.38 s; synth 3.17 s for 3.62 s audio (RTF 0.875) | 1,324 MiB | 4.72 → 3.59 GiB | 9.01 → 10.58 GiB |
| Faster Whisper Base CPU INT8 | load 0.95 s; transcribe 7.35 s audio in 1.07 s (RTF 0.145) | 328 MiB | 4.75 → 4.59 GiB | 9.24 → 10.35 GiB |
| Silero VAD ONNX CPU | load 2.70 s; process 8.35 s test audio in 0.067 s | 230 MiB | 4.76 → 4.58 GiB | 9.23 → 9.44 GiB |
| Qwen2.5 3B Q4_K_M, Ollama | cold load 5.98 s; generation 48.59 tokens/s | runner host RSS not captured | 4.77 → 4.00 GiB | 9.00 → 11.91 GiB |

Qwen was confirmed at **100% GPU** with **2,065 MiB VRAM** in use. The measured independent free-RAM reductions sum to about **2.24 GiB**. A conservative combined preflight is therefore **6.5 GiB free** (about 2.5 GiB above the sum of measured deltas) to target the unchanged **4 GiB runtime reserve**. The previous 4 GiB preflight was not enough to preserve that reserve through Kokoro loading. This raises the preflight requirement; it does not relax the runtime gate.

Windows memory concepts are reported separately: current host available/total physical RAM; commit charge/commit limit from `GlobalMemoryStatusEx`; allocated pagefile size and current/peak use from `Win32_PageFileUsage`; and system-wide `Pages/sec` / `Page Reads/sec` performance counters. In one short sample with no model loaded, commit was 10.82 GiB of 31.41 GiB, the 20.0 GiB pagefile had 54 MiB current use (0.27%), and paging activity varied from 64–234 pages/sec with 10.5–34.6 page reads/sec. These are system-wide samples, not attributable to a Santa model; no sustained paging or combined stability claim is made.

Existing adapters already reuse one instance per process: Kokoro shares one checkpoint across language pipelines and caches loaded voices; Faster Whisper returns early from `load()` once its model exists; Silero is constructed once per listening loop; Ollama keeps one runner alive for five minutes by default. Audio capture is bounded (32 × 1,024-sample blocks), VAD caps utterances at 15 seconds, and transcription backlog is bounded to two waiting utterances. No duplicate weight copies were found in a single adapter instance. Because all four measured deltas would consume the reserve if resident together, the best no-smaller-model fallback is sequential stage loading/unloading (ASR → unload → Qwen → unload → Kokoro → unload), preferably in separate worker processes to release native allocator state. This trades additional model startup latency for a lower memory peak and still needs ten-cycle verification.

#### Manual physically-offline verification

`verify_offline.py` sets Hugging Face offline flags, checks a per-model preflight based on measured load deltas, and exercises exactly one cached model per process. It never disables networking. Before running these commands, manually disconnect the laptop from external internet access in Windows Quick Settings while leaving the network adapter enabled; localhost Ollama remains local. Copy the output and reconnect before returning it here. Model checks are separate so they do not hold the full stack resident:

```powershell
$env:HF_HUB_OFFLINE = '1'
$env:HF_DATASETS_OFFLINE = '1'
$sample = Join-Path (Get-Location) '.models\offline-santa.wav'
uv run --no-sync python scripts\verify_offline.py --component tts --output $sample
uv run --no-sync python scripts\verify_offline.py --component asr --wav $sample
uv run --no-sync python scripts\verify_offline.py --component vad --wav $sample
uv run --no-sync python scripts\verify_offline.py --component llm
ollama ps
```

The user confirmed all four manual checks succeeded with external internet physically disconnected: Kokoro synthesis, Faster Whisper transcription, Silero segmentation, and loopback Qwen inference. Recorded values are Kokoro load 2.98 s and synthesis 2.49 s for 3.62 s audio; Faster Whisper load 1.06 s and inference 0.81 s (RTF 0.224); Silero detected a 4.06 s utterance; Qwen generated “Ho, ho, ho! Merry Christmas to you too! What brings you here today?” The ten-cycle sequential prerecorded pipeline also passed, with minimum free RAM 2.77 GiB and no downward free-memory trend. These are user-confirmed offline observations; no network-state monitor was embedded in the model tests.

#### Sequential four-stage lifecycle benchmark

To test the no-overlap alternative, ten cycles ran Silero → Faster Whisper → Qwen → Kokoro using the existing generated voice-comparison WAVs. Each model ran in a separate worker process; the next worker started after the previous exited, and Qwen used `keep_alive=0`. All ten cycles completed. Sampled minimum free RAM was **2.77 GiB**, peak system commit was **13.07 GiB**, peak VRAM was **2,065 MiB**, and final free RAM was **4.21 GiB**. There was no monotonic free-RAM decline across cycles. Qwen median total latency was **4.74 s** (TTFT **4.12–6.85 s**, first sentence **4.24–6.96 s**, **48.7–50.3 tok/s**). STT model load/inference took **0.99–1.64 / 1.03–1.45 s**; VAD took **0.059–0.144 s**; TTS load/synthesis took **2.65–4.02 / 4.34–7.28 s** (RTF **0.831–0.973**). This validates sequential reuse of the approved models without simultaneous residency; it does not establish the simultaneous four-model acceptance criterion. Each worker reports its own process peak (listed above); the Ollama runner's host private working set was not captured.

#### Deployment architecture decision

The Windows laptop runs the AI pipeline, with operator-selected Windows audio endpoints. Microphone rates are converted to the 16 kHz recognition rate; the dashboard checks output endpoint formats and presents available sample rates. Physical peripherals have not been assumed present or tested. English is the priority; Malayalam is deferred.

## TTS dependencies and model cache

The Kokoro runtime is isolated as the `tts` extra. The approved dependencies are installed from the checked-in lock file:

```powershell
uv sync --extra tts --locked
```

The virtual environment, uv cache, temporary directory, and Hugging Face cache are on E:. Kokoro files are under `<workspace>/.models/huggingface` (override with `HF_HOME`). Only the Kokoro checkpoint, config, and the three selected voice packs are present in the snapshot. The runtime works offline after these assets are cached.

## Run Santa TTS

Speak arbitrary text on the default output device:

```powershell
uv run --no-sync python scripts/santa_tts.py "Ho, ho, ho! Merry Christmas!"
```

Select a voice, speed, and Windows output device ID or name; save WAV and per-sentence WAVs without playback:

```powershell
uv run --no-sync python scripts/santa_tts.py "Welcome, my little friend." --voice am_santa --speed 0.9 --device 3 --output artifacts/welcome.wav --sentence-files --no-play
```

List SoundDevice output IDs, then create comparison WAVs for all three voices at 0.85x, 1.0x, and 1.15x:

```powershell
uv run --no-sync python -m sounddevice
uv run --no-sync python scripts/santa_tts.py --compare
```

With no text, `--compare` uses the project sample dialogue. It writes 9 combined WAV files and `comparison_report.json` under `artifacts/voice_comparison/`. The report and CLI output include model load time, synthesis time, generated duration, real-time factor (synthesis seconds divided by generated audio seconds), and process memory when Windows provides it. Add custom text, voices, speeds, or output folder as needed:

```powershell
uv run --no-sync python scripts/santa_tts.py --compare "Your custom text." --voices am_santa am_michael bm_george --speeds 0.8 1.0 1.2 --out-dir artifacts/my_comparison
```

The exact comparison dialogue is: “Ho, ho, ho! Merry Christmas! Welcome, my little friend. Tell me, what would you like for Christmas?”

### Phase 1 results

- Approved install: 97 package artifacts, about **233 MB downloaded**; CPU-only PyTorch (`2.15.0+cpu`), Kokoro `0.9.4`, SoundDevice `0.5.2`, SoundFile `0.13.1`. No CUDA runtime was installed.
- Approved model download: only `kokoro-v1_0.pth` (327.21 MB), `config.json`, and voice packs `am_santa.pt`, `am_michael.pt`, `bm_george.pt` (about 0.52 MB each), in `.models/huggingface`. No other model or spaCy language model was downloaded.
- All nine voice/speed WAVs are in `artifacts/voice_comparison/`; `comparison_report.json` records the measured metrics. Listen to each WAV and choose the final voice:

| Voice | 0.85x | 1.0x | 1.15x |
|---|---|---|---|
| `am_santa` | [Listen](artifacts/voice_comparison/am_santa_speed_0.85.wav) | [Listen](artifacts/voice_comparison/am_santa_speed_1.wav) | [Listen](artifacts/voice_comparison/am_santa_speed_1.15.wav) |
| `am_michael` | [Listen](artifacts/voice_comparison/am_michael_speed_0.85.wav) | [Listen](artifacts/voice_comparison/am_michael_speed_1.wav) | [Listen](artifacts/voice_comparison/am_michael_speed_1.15.wav) |
| `bm_george` | [Listen](artifacts/voice_comparison/bm_george_speed_0.85.wav) | [Listen](artifacts/voice_comparison/bm_george_speed_1.wav) | [Listen](artifacts/voice_comparison/bm_george_speed_1.15.wav) |

- Selected voice: `am_santa` at **1.0x**, based on your listening preference. It also had its best real-time factor among its three tested speeds (1.137).
- CPU synthesis for the sample took 7.87–11.34 seconds for 6.63–10.40 seconds of generated speech (RTF 1.076–1.231; lower is faster). Model/pipeline setup took 5.88 seconds for American English and 7.59 seconds after adding the British English pipeline. In the comparison process, post-synthesis working set ranged about 1,022–1,183 MiB; observed process peak was 1,272 MiB. A separate playback run measured 5.62 s setup, 10.41 s synthesis, 7.35 s audio, RTF 1.416, 741 MiB working set afterward, and 1,248 MiB peak. Performance is CPU-bound and not yet real-time.
- Speaker playback succeeded through Windows SoundDevice/PortAudio device **6, Speakers (Realtek(R) Audio), MME**. The WASAPI endpoint 16 rejects Kokoro's 24 kHz stream rate; use the MME device or select another endpoint accepting 24 kHz. Numeric CLI IDs are parsed as IDs.
- Misaki's default English POS-model path attempts a separate `en_core_web_sm` download when absent. To honor the approved model set and remain offline, the adapter uses a small rule-based POS fallback with Misaki's lexicon and eSpeak fallback instead; this avoids that extra model download.
- Verification: 6 unit tests passed; `uv lock --check` and Python byte compilation passed. Real inference and speaker playback were performed on Windows.

### Download estimate before approval

- Windows CPython 3.11 TTS dependency set: approximately **233 MB compressed across 97 package artifacts**, based on the resolved `uv.lock` and matching wheel sizes; installed size and temporary cache will be larger. Kokoro's transitive requirements include PyTorch and English text/phoneme processing libraries. Linux-only CUDA dependencies in the universal lock are excluded from the Windows install plan.
- Kokoro model assets required by the requested voices: approximately **329 MB** (327 MB model checkpoint, about 523 kB per voice for three voice packs, and a small config). The full repository is about 363 MB, but all voice files are not downloaded because the adapter requests only the selected voices.
- Approximate combined download: **562 MB**, plus temporary/cache/install overhead. The 9 generated comparison WAVs will need additional space, typically a few MB depending on the generated durations.

This was the pre-approval estimate; the approved install and selected assets have since been downloaded as recorded in “Phase 1 results.”

## Diagnostics

Run the read-only environment inventory with the project interpreter:

```powershell
uv run --no-sync python scripts/diagnose.py
```

The script uses the Python standard library and reports Python, OS, memory, logical-drive free space, executable availability, GPU visibility, optional Python packages, and Windows audio devices. It enumerates PortAudio endpoints if SoundDevice is already installed. It does not record audio, download files, or change system settings.

## Planned modules

`src/santa/` contains the TTS engine contract and Kokoro adapter, bounded microphone capture/resampling, streaming VAD segmentation, Faster Whisper STT, local dialogue, voice coordination, and the conversational operator dashboard.

## Phase 2 installed dependencies, model and measured results

Installed from the existing lock: Faster Whisper 1.2.1, Silero VAD 6.3 with ONNX CPU, CTranslate2 4.9.1, PyAV 18.1.1, ONNX Runtime 1.32.0 and small dependencies. uv fetched the five uncached Windows artifacts (about **73.4 MiB**) and installed seven packages. NumPy and CPU PyTorch were reused; CUDA was not installed.

Only `Systran/faster-whisper-base` was downloaded. Its selected files occupy **147,883,848 bytes (141.0 MiB)** in `.models/huggingface`; Silero VAD's ONNX asset is included with its installed package. E: free space changed from **74.52 GiB before sync** to **74.18 GiB after installation and model caching**; C: was **1.75 GiB before sync** and is now **1.20 GiB**. uv cache, Hugging Face model cache, and TEMP/TMP were configured on E:. No package or model was intentionally placed on C:, but its observed free-space decrease remains unexplained and should be watched.

Offline inference on the Kokoro `am_santa` sample transcribed: “Ho ho ho! Merry Christmas! Welcome my little friend! Tell me what would you like for Christmas?” Forced English detection returned probability 1.00. Automatic language detection returned English with probability 0.99 (4.38 s, RTF 0.596). A cached offline model load took **2.68–2.72 s**; an initial load while fetching the model took **52.78 s** (download and initialization combined). Forced-English transcription of the 7.35-second sample took 1.71 s (RTF 0.233). Three warmed forced-English runs took 1.95–2.10 s (median 2.06 s, RTF 0.266–0.286); CPU utilization was 237–276% across cores, with 327 MiB process peak working set.

Actual Silero ONNX CPU VAD found two consecutive prerecorded utterances, rejected silence, and measured **608 ms** from the final speech frame to the 600 ms silence endpoint. VAD processed the repeated sample sequence in 0.69 s. The VAD-to-STT runs transcribed both utterances; their STT latencies were 2.84 s and 2.29 s.

Kokoro and Faster Whisper were both loaded and exercised in one process. Combined working set was **938 MiB after both models loaded** and **1,067 MiB after warming the Santa voice**; process peak was **1,132 MiB**. This is practical on the target 8 GB machine. The readings include the Python process and libraries.

### Live microphone verification (user-run)

Windows microphone access registry values were `Allow` for both the user and machine. SoundDevice enumerated Realtek MME microphone **device 2** with 16/22.05/32/44.1/48 kHz support; the Realtek WASAPI input is device 20 at 48 kHz; Airdopes headset input is device 3 (MME) or 21 (WASAPI) at 16 kHz. The input-volume slider was not inspected or changed. The user completed a live human test on Realtek device 2 at 16 kHz: 10.05 seconds, RMS **0.00705**, peak **0.20744**, and zero dropped blocks. This verifies speech pickup. Forced-English recognition was usable but inconsistent: some sample phrases transcribed correctly, others were misrecognized, and one was empty. Endpoint latency was about **600–610 ms** and peak STT working set about **586 MiB**. No recordings were retained.

Use these commands in PowerShell from the project directory. The first gives a live RMS/peak meter for 10 seconds; speak normally near the selected microphone. The second runs live VAD and transcription until Ctrl+C. No audio recordings or transcripts are written to disk.

```powershell
$env:UV_CACHE_DIR = (Join-Path (Get-Location) '.cache\uv')
$env:TEMP = (Join-Path (Get-Location) '.cache\tmp')
$env:TMP = $env:TEMP
$env:HF_HOME = (Join-Path (Get-Location) '.models\huggingface')
$env:HF_HUB_OFFLINE = '1'
uv run --no-sync python scripts\santa_stt.py list-mics
uv run --no-sync python scripts\santa_stt.py test-mic --device 2 --duration 10
uv run --no-sync python scripts\santa_stt.py listen --device 2
```

For continuous recognition, say two English sentences separated by a pause, for example: “Hello Santa, can you hear me? I would like a red bicycle for Christmas.” The CLI defaults to forced English. Use `--language auto` only for an experiment; Malayalam with `--language ml` is deferred. Check `[SPEECH DETECTED]`, `[TRANSCRIBING]`, and the transcript. Each speech-start marker corresponds to a VAD start; finalized utterances are submitted once. Queued utterances older than 8 seconds and overload drops are reported. Press Ctrl+C to stop. If RMS stays near zero, compare devices 20, 3, and 21 in `test-mic`; inspect **Settings → System → Sound → Input** for selected microphone/input volume and **Settings → Privacy & security → Microphone** for desktop-app access.

Phase 2 is verified for live English speech pickup and bounded English-first STT. Accuracy is not perfect; Malayalam remains deferred. Weak audio below RMS 0.002 is rejected by default (`SANTA_ASR_MIN_RMS`); empty transcripts are rejected by default (`SANTA_ASR_REJECT_EMPTY=1`). Faster Whisper uses no-speech threshold 0.6, log-probability threshold -1.0, compression ratio threshold 2.4, and disabled prior-text conditioning. These can be configured in `.env`; optional contextual vocabulary can be supplied with `SANTA_ASR_INITIAL_PROMPT` without suggesting expected visitor answers. Auto mode is opt-in with `--language auto` or `SANTA_ASR_LANGUAGE=auto`.

## Phase 5.1 — Resource-aware latency work

The desired **2–4 second warm conversational response remains unmet**. No RAM/VRAM threshold changed. Current spot check: **5.04 GiB free RAM**, **4,096 MiB free VRAM**, and **72.49 GiB free on E:**. Performance mode remains guarded by 6.5 GiB RAM and 2,560 MiB VRAM; it was not exercised because available RAM is below its gate. The 2.5 GiB runtime floor and existing stage preflights remain unchanged.

### Residency findings

Earlier isolated measurements: Silero about **230 MiB process peak / 0.18 GiB host free-RAM reduction**, Faster Whisper **328 MiB / 0.16 GiB**, Qwen about **0.77 GiB / 2,065 MiB VRAM**, and Kokoro **1,324 MiB / 1.13 GiB**. These were separate runs; they cannot be summed as guarantees. Persistent Silero, Silero+Whisper, resident Qwen, and VAD+Whisper+Qwen were not run as long-lived workers. The VAD+Whisper 558 MiB process-peak sum is arithmetic only. They remain unverified and disabled. Existing sequential workers exit after each stage; if RAM falls below the 2.5 GiB runtime floor, the active worker is terminated, and a later stage invocation starts a fresh model process. Kokoro profiling previously measured about **8.18 s imports**, **2.31 s model load**, and **3.54 s synthesis**. Retaining a roughly 1.3 GiB worker could compete with Qwen and ASR, so process exit remains the eviction behavior; a pressure-reinitialized resident Kokoro worker was not implemented. No residency speedup is claimed.

### Local acknowledgement clips

Four short clips are cached under ignored `.cache/acknowledgements/`, generated with existing Kokoro `am_santa` at 1.0x. Durations are **1.15–1.45 s** and RTF **0.642–0.910**. No dependency/model download or remote TTS call occurred. Regenerate from cached assets with:

```powershell
uv run --no-sync python scripts\generate_acknowledgements.py
```

Acknowledgements are opt-in with `--acknowledgements` or `SANTA_ACKNOWLEDGEMENTS=1`, off by default; `SANTA_ACKNOWLEDGEMENT_INTERVAL` configures the valid-turn interval (default 3). Rejected/empty/duplicate speech does not trigger playback. They start after microphone capture closes, run while the local LLM responds, and are joined before Santa's TTS so the two clips never overlap. They use the configured output device; absent cache files are skipped. Their timings are reported separately and do not count as conversational response latency.

### Timing and verification

The CLI labels the first output handoff `audio_api_submit`; for Kokoro it occurs before `sounddevice.play`, and for ElevenLabs after the first PCM chunk is written. Blocking API duration and playback completion are measured separately where available. No callback is described as audible onset. `--mock-tts` streams deterministic silent PCM chunks through the selected output device; it exercises chunking and playback handoff without a network request or TTS model.

**Verification:** 91 automated tests pass. Four local acknowledgement WAVs were generated. No live microphone, performance-mode or resident-worker test was run. The persistent ElevenLabs ledger remains **5/5 requests and 333/500 characters** (0 requests, 167 characters available); it was not reset.

### Clean-start PowerShell commands

Check available RAM, VRAM and workspace storage:

```powershell
$os = Get-CimInstance Win32_OperatingSystem
$freeGiB = [math]::Round($os.FreePhysicalMemory / 1MB, 2)
$gpu = nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader,nounits
$e = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='E:'"
"RAM free: $freeGiB GiB"; "VRAM used/total: $gpu MiB"; "E: free: $([math]::Round($e.FreeSpace / 1GB, 2)) GiB"
```

After a clean restart, this guarded command measures live microphone → local VAD/Whisper → local Qwen with no TTS playback and no remote requests. Both the script and CLI enforce existing performance gates:

```powershell
$os = Get-CimInstance Win32_OperatingSystem
$freeGiB = $os.FreePhysicalMemory / 1MB
$used, $total = (nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader,nounits).Split(',') | ForEach-Object { [int]$_.Trim() }
if ($freeGiB -lt 6.5) { throw "Need 6.5 GiB free RAM; have $([math]::Round($freeGiB,2)) GiB" }
if (($total - $used) -lt 2560) { throw "Need 2560 MiB free VRAM" }
$env:HF_HUB_OFFLINE = '1'; $env:HF_DATASETS_OFFLINE = '1'
uv run --no-sync python scripts\santa_voice.py --execution-mode performance --mock-tts --input-device 2 --output-device 4 --language en
```

Run the guarded prerecorded benchmark (4.0 GiB free-RAM preflight, no playback and no remote TTS; may take several minutes):

```powershell
uv run --no-sync python scripts\benchmark_voice_turns.py --turns 10
```

For live local Kokoro playback, check for at least 4.0 GiB free and use sequential mode:

```powershell
$freeGiB = (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1MB
if ($freeGiB -lt 4.0) { throw "Need 4.0 GiB free RAM; have $([math]::Round($freeGiB,2)) GiB" }
$env:HF_HUB_OFFLINE = '1'; $env:HF_DATASETS_OFFLINE = '1'
uv run --no-sync python scripts\santa_voice.py --execution-mode sequential --tts-provider kokoro --input-device 2 --output-device 4 --language en --acknowledgements
```

Stop via Ctrl+C or `/quit`; graceful performance-mode exit unloads Qwen. Check `ollama ps` afterward. Current available RAM is below the 6.5 GiB performance gate.

## Phase 5.2 — Exclusive ElevenLabs mode

`--tts-provider` provides three distinct policies:

- `elevenlabs`: remote TTS only; it never invokes or imports Kokoro/PyTorch, even after a timeout, authentication, quota or service failure.
- `kokoro`: local-only, no remote request.
- `auto`: remote first with the existing local Kokoro fallback.

The exclusive remote path does not start the Kokoro stage worker and does not apply its 4.0 GiB TTS-only preflight. The conversation still runs local Qwen (3.5 GiB sequential preflight, or the guarded 6.5 GiB / 2,560 MiB performance gate), plus isolated VAD/Whisper workers. The remote TTS adapter streams PCM directly through SoundDevice. Cached acknowledgement WAVs can still play; this path never initializes the Kokoro clip generator.

On ElevenLabs failure in exclusive mode, the turn completes without local model fallback. If `SANTA_TTS_UNAVAILABLE_WAV` names a valid cached WAV (mono/stereo, at most 30 seconds and 10 MiB), Santa plays that notice. If there is no usable notice, the response is not spoken, a sanitized failure type is logged, and the system returns to listening. `auto` retains its existing Kokoro fallback and `kokoro` remains offline-only. The request ledger still blocks synthesis at its current exhausted state; no request budget was reset or edited.

### Measured resource and latency decision

The prior measured ElevenLabs TTS worker peak was about **47 MiB**, versus **1,321 MiB** for Kokoro, so remote-only operation avoids approximately **1.27 GiB** of Kokoro process peak while it is active. Qwen used about **2,067 MiB VRAM**, Whisper about **330 MiB** process peak, and Silero about **228 MiB**. Those are isolated observations, not a combined-residency test. Qwen performance mode already supports five-minute Ollama residency and GPU offload; it remains gated at **6.5 GiB free RAM and 2,560 MiB free VRAM**. Silero/Whisper remain process-isolated; their persistent combination was not tested.

The existing 6.5 GiB gate was based on approximately 2.24 GiB of summed isolated host free-RAM reductions (including 1.13 GiB for Kokoro), plus the 4 GiB safety reserve and a small margin. Removing Kokoro's measured 1.13 GiB term gives an arithmetic candidate around **5.4 GiB**; a rounded **5.5 GiB exclusive-ElevenLabs performance startup gate** is a proposal only. It would preserve the existing 4 GiB reserve and margin while retaining the 2,560 MiB VRAM gate. **It is not applied**: actual concurrent Qwen + VAD/Whisper residency and paging have not been measured. Until separate approval, the implemented 6.5 GiB gate remains mandatory. The local sequential startup still needs 3.5 GiB for Qwen; global runtime remains 2.5 GiB.

Latest resource-safe mock benchmark ran 20 silent-PCM turns through a null output sink, with zero model loads and zero API requests. Configured mock TTFA/first-chunk delay was 0.150 s; warm median mock stream completion was 0.150 s (RTF 0.588 for 0.256 s of silence). Standalone process peak working set was **26.5 MiB**. Sampled free RAM was **1.006 GiB** before, **0.994 GiB minimum**, and **0.994 GiB** after; NVIDIA usage was **0 / 4,096 MiB**. The later system snapshot reported **1.19 GiB free RAM**, **0 / 4,096 MiB VRAM used**, **72.4 GiB free on E:**, and no Ollama model in `ollama ps`. This is mock plumbing only, not live ElevenLabs latency, device playback, or a full conversational benchmark. Current low RAM prevented Qwen/resident-worker testing.

Comparable prior real measurements remain the latest actual service results: standalone ElevenLabs TTS had **3.652 s first audio** and **5.423 s synthesis completion** for the approved sample; live conversation TTS first-audio delays were **0.70–0.99 s**. The earlier cold live turn took **16.34 s** speech-end-to-output-handoff (including a 7.605 s Qwen load); warm turns took **8.33 s and 9.29 s**. Separate standalone Qwen inference previously measured cold TTFT/total **6.89/7.38 s** and warm total **0.35–0.66 s**; these are not end-to-end voice timings. The 2–4 s target is unmet. No live ElevenLabs request was made in Phase 5.2.

Automated verification: **98 tests pass**. A subprocess import audit loaded the CLI, constructed the exclusive ElevenLabs provider, and ran a fake remote stream while confirming both `torch` and `santa.tts.kokoro` stayed absent from `sys.modules`. Tests also cover authentication and offline timeout failures without Kokoro initialization and absent/oversized cached notices.

Check resources and run a resource-safe mock stream benchmark (no model load, no network, null output):

```powershell
$os = Get-CimInstance Win32_OperatingSystem
$freeGiB = [math]::Round($os.FreePhysicalMemory / 1MB, 2)
$gpu = nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader,nounits
"RAM free: $freeGiB GiB"; "VRAM used/total: $gpu MiB"
uv run --no-sync python scripts\benchmark_mock_elevenlabs.py
```

For guarded live-microphone, persistent-Qwen testing with mocked silent PCM through speaker device 4 (no ElevenLabs request and no TTS model), wait until the explicit guards pass:

```powershell
$os = Get-CimInstance Win32_OperatingSystem
$freeGiB = $os.FreePhysicalMemory / 1MB
$used, $total = (nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader,nounits).Split(',') | ForEach-Object { [int]$_.Trim() }
if ($freeGiB -lt 6.5) { throw "Need 6.5 GiB free RAM; have $([math]::Round($freeGiB,2)) GiB" }
if (($total - $used) -lt 2560) { throw "Need 2560 MiB free VRAM" }
$env:HF_HUB_OFFLINE = '1'; $env:HF_DATASETS_OFFLINE = '1'
uv run --no-sync python scripts\santa_voice.py --execution-mode performance --mock-tts --input-device 2 --output-device 4 --language en
```

Exclusive live ElevenLabs mode (no local fallback; use only after a new bounded TTS budget is explicitly approved and the performance gates pass):

```powershell
$env:HF_HUB_OFFLINE = '1'; $env:HF_DATASETS_OFFLINE = '1'
$env:SANTA_TTS_UNAVAILABLE_WAV = 'E:\CCE\Projects\IEDC - Robotic Santa\Coversational Santa\.cache\service_unavailable.wav' # optional cached notice
uv run --no-sync python scripts\santa_voice.py --execution-mode performance --tts-provider elevenlabs --input-device 2 --output-device 4 --language en
```

The persistent test ledger currently has no requests remaining, so the final command will safely report unavailability without making a synthesis request until the budget is separately approved. Use `--tts-provider auto` for the existing hybrid fallback or `--tts-provider kokoro` for exclusive offline speech. Stop with Ctrl+C or `/quit`; `ollama ps` confirms Qwen unload after shutdown.

## Phase 5.3 — Local Qwen and exclusive ElevenLabs optimization

The deployment remains fully local for intelligence: local Silero VAD and Faster Whisper Base on CPU, Qwen2.5 3B Q4_K_M on the local Ollama GPU, and ElevenLabs Flash v2.5 for primary exclusive speech. Kokoro remains manually selectable via `--tts-provider kokoro`; `auto` remains hybrid. No cloud LLM was added.

### Resource gates and residency results

Current performance experiment is **blocked by available RAM**: at the resource check there were **3.25 GiB free**, later **3.15 GiB** at the guarded launch; VRAM was **0/4,096 MiB used**, E: had **72.4 GiB free**, and `ollama ps` was empty. Sequential Qwen startup requires 3.5 GiB; performance Qwen requires the existing **6.5 GiB RAM and 2,560 MiB free-VRAM** gates. The guarded performance command was attempted at 3.15 GiB and refused before checking the local model or starting any worker. The 2.5 GiB runtime floor remains unchanged.

| Configuration | Code/status | Phase 5.3 measurement |
| --- | --- | --- |
| A. Sequential Qwen, VAD and Whisper | Existing selectable mode; separate short-lived workers | Not run now: free RAM 3.15 GiB was below its 3.5 GiB Qwen preflight. Prior ten-turn sequential baseline is 25.43 s median without playback; it is historical and not repeated. |
| B. Persistent Qwen; sequential VAD and Whisper | Existing performance mode uses Ollama `keep_alive=5m`; speech workers still exit after each stage | Gate is 6.5 GiB / 2,560 MiB. Not run because RAM is insufficient; no Phase 5.3 `ollama ps` or `nvidia-smi` residency interval was observed. |
| C. Persistent Qwen and VAD; sequential Whisper | Persistent VAD worker is not implemented | Not tested or enabled. |
| D. Persistent Qwen, VAD and Whisper | Combined resident speech workers are not implemented | Not tested or enabled. |

The existing Qwen config keeps the model warm for five minutes only in guarded performance mode and sends `keep_alive=0` in sequential mode. Graceful shutdown requests Qwen unload; hybrid fallback unloads it before Kokoro. Added regression coverage checks cold/warm request keep-alive flags and explicit unload behavior. Historical Qwen testing confirmed 100% GPU offload and approximately **2,065 MiB VRAM**, but no live residency observation was made in Phase 5.3. VAD endpoint/inference (about 0.6 s silence endpoint), Whisper load/inference (about 0.84/0.93 s), and worker peaks (about 228/330 MiB) are prior isolated/sequence results, not new concurrent-worker measurements.

The proposed exclusive-ElevenLabs **5.5 GiB** startup threshold was not adopted or tested. Its evidence requires Qwen plus VAD/Whisper resident measurements and paging observations, which this host cannot support now. Existing 6.5 GiB and 2,560 MiB guards remain for all performance-mode starts; no gate was weakened. Automatic preflight selects sequential Qwen only when the 3.5 GiB Qwen check passes, and otherwise stops with a clear error. At the measured 3.15 GiB snapshot it must stop.

### Mock streaming benchmark

The null-output mock benchmark ran 20 synthetic silent-PCM turns, with no model loads and no service requests. Cold TTFA/stream completion were **0.772 s** (including first import); warm median TTFA and completion were **0.150/0.150 s**, RTF **0.587** for 0.256 s synthetic audio. Process peak working set was **26.3 MiB**. Free RAM was **3.138 GiB** at start, **3.136 GiB minimum**, and **3.140 GiB** at end. GPU usage was **0/4,096 MiB**, with no model residency; request count was zero. This measures mock plumbing only. Previous actual ElevenLabs and real-conversation latencies remain the latest real results; no live TTS request was made and the 2–4 s end-to-end target is not claimed.

### Recommended event startup

Use `auto` execution mode with the exclusive ElevenLabs provider. The CLI automatically applies the 6.5 GiB/2,560 MiB performance gate, keeps Qwen warm if it passes, otherwise uses sequential Qwen if at least 3.5 GiB is available, and refuses to start below that. `elevenlabs` never falls back to Kokoro. Acknowledgements use their cached WAVs, not the Kokoro generator. Following a separately approved new TTS budget, start the event configuration with:

```powershell
$os = Get-CimInstance Win32_OperatingSystem
$freeGiB = $os.FreePhysicalMemory / 1MB
$used, $total = (nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader,nounits).Split(',') | ForEach-Object { [int]$_.Trim() }
if ($freeGiB -lt 3.5) { throw "Need at least 3.5 GiB free RAM for local Qwen; have $([math]::Round($freeGiB,2)) GiB" }
if ($freeGiB -ge 6.5 -and ($total - $used) -lt 2560) { throw "Performance mode needs 2560 MiB free VRAM" }
$env:HF_HUB_OFFLINE = '1'; $env:HF_DATASETS_OFFLINE = '1'
uv run --no-sync python scripts\santa_voice.py --execution-mode auto --tts-provider elevenlabs --input-device 2 --output-device 4 --language en --acknowledgements
```

The startup will not synthesize with the present exhausted ledger: it is still **5/5 requests and 333/500 characters**, with zero requests remaining; the ledger was neither reset nor modified. Stop with Ctrl+C or `/quit`; graceful shutdown unloads Qwen when it was resident. Check `ollama ps` afterward. Use `--execution-mode performance` to require both current performance gates explicitly. For a manual offline switch, run the same command with `--tts-provider kokoro`; `auto` retains the existing Kokoro fallback policy.

### Verification and blockers

The full suite passes **99 tests**. New coverage locks the exclusive ElevenLabs path to the existing 6.5 GiB/2,560 MiB performance guard, verifies `5m` Qwen keep-alive in performance mode versus `0` in sequential mode, tests mocked cold/warm streaming flags, and checks unload. `uv lock --check`, compileall, CLI help, and `git diff --check` passed. No packages/models were installed/downloaded, and no live API request occurred.

Unverified: lower 5.5 GiB gate, persistent-Qwen GPU residency in performance mode on this run, persistent VAD/Whisper combinations C and D, ten-turn stability with combined residency, system paging under those models, and live ElevenLabs/audio handoff. These require a clean-start laptop with the existing gates satisfied. The actual offline-network state was not changed or asserted.

## Phase 5.4 — Santa Control Center

Start the local operator dashboard (Python standard library, static HTML/CSS, and vanilla JavaScript only):

```powershell
uv run --no-sync python scripts/santa_dashboard.py
```

Open <http://127.0.0.1:8765>. Optional: `uv run --no-sync python scripts/santa_dashboard.py --open-browser`. The server binds only to loopback, validates `Host` and browser `Origin`, sends a restrictive Content Security Policy, and rejects unknown routes/fields. `Ctrl+C` stops the server and requests graceful Santa shutdown. Port conflicts are reported without opening a browser. No Node process, frontend framework, new dependency, or model download is required.

The server is model-free while idle. It serves audio-device and resource inspection, status/configuration APIs, and the UI. Activating Santa supervises the existing `scripts/santa_voice.py` pipeline in a child process; the dashboard does not duplicate VAD, transcription, conversation, or TTS behavior. The child sends structured state, transient transcript/response, turn count, and latency events over a local process channel. The server does not forward child logs or expose `.env` values. Conversation text and its bounded event history live only in process memory; reset clears the displayed session. Input-level testing captures a short sample in RAM and discards it; speaker testing plays an existing cached WAV only. Neither test contacts ElevenLabs.

Device menus are populated from SoundDevice at runtime, and the recommended input selects an enumerated microphone rather than a loopback Stereo Mix when available. Device IDs are validated against the current inventory. Configuration changes are locked while Santa is active. Only English is enabled. TTS choices are ElevenLabs exclusive, Kokoro offline, and Auto hybrid; execution choices are Auto, Sequential, and Performance. Qwen2.5 3B through local Ollama is the only LLM. Mock TTS routes through the existing voice CLI silent-stream option. Cached acknowledgement and service-unavailable WAV playback do not initialize Kokoro.

Activation preflight preserves all safeguards: Sequential Qwen needs **3.5 GiB** available RAM; Performance requires **6.5 GiB RAM and 2,560 MiB free VRAM**; voice workers retain existing stage preflights and the **2.5 GiB runtime floor**; Kokoro retains its 4.0 GiB check. Auto selects guarded Performance only when both performance gates pass, otherwise guarded Sequential; it refuses activation below 3.5 GiB. The voice child repeats its checks before model loading. Successful activation is displayed only after the child sends its ready event. A live smoke check at **2.35–2.52 GiB available RAM** showed the exact sequential gate rejection; the HTTP API returned 409, status became ERROR, and no child model process or TTS request was started.

Resource panels read physical RAM, CPU counters (when Windows exposes them), NVIDIA name/VRAM via `nvidia-smi`, `ollama ps`, and workspace-drive free space. Idle resource polling is every **15 seconds**, status every **2 seconds**, and allowance every **30 seconds**. `CONTROL SERVER WORKING SET` reports the dashboard process itself; voice child workers are not included. At the smoke-check snapshots the endpoint reported **28.2–34.6 MiB**, and `Get-Process` reported **34.3 MiB**, below the 50 MiB target. This is a short point-in-time range, not a sustained maximum. Browser overhead was **not separately measured**: available Edge/Chrome processes host multiple existing tabs, so attributing their aggregate working sets to this dashboard would be misleading. No audio device was opened, no speaker test was played, and no model process was activated during the smoke check.

The allowance panel reads the persistent application test ledger only; it is distinct from the ElevenLabs provider-account quota and does not modify the ledger. Current state remains **5/5 requests and 333/500 characters**. Exhaustion blocks remote synthesis in the existing adapter. Mock TTS and the audio tests do not consume allowance. The dashboard never returns the API key.

The current release dashboard focuses on conversation and audio operation.

## Phase 6 — Conversational operation and audio settings

Start the dashboard:

```powershell
uv run --no-sync python scripts/santa_dashboard.py
```

Open <http://127.0.0.1:8765>. The dashboard now exposes the inactivity timeout, microphone gain, minimum RMS level, VAD sensitivity, minimum/maximum speech duration, end-of-speech silence, and post-playback quiet time. The defaults preserve the current VAD endpoint settings; dashboard playback uses an **800 ms** quiet interval before capture reopens. Cached welcome audio is optional and plays only when `.cache/acknowledgements/welcome.wav` exists. Acknowledgement clips are local cached WAVs and remain disabled by default.

The session timeout clears history before the next turn. Reset cancels an in-flight Qwen generation and prevents stale work from being spoken or committed. Stop also cancels the active generation and asks the current audio provider to stop playback; local Kokoro playback runs in a child worker that can be terminated. Audio remains half-duplex: capture workers close before generation and playback, and the configured quiet interval elapses before capture resumes. Actual room echo behavior still needs operator validation.

Audio menus enumerate Windows endpoints at runtime and show tested sample rates. The application revalidates selected devices before activation; if a selected device disappears, activation fails with a refresh/select prompt instead of silently switching. Microphone and cached-WAV speaker tests are available only while Santa is stopped. These tests do not send ElevenLabs requests. Current inventory included Realtek microphone **2** and speaker **4**, but enumeration alone does not confirm a physical microphone/speaker connection or successful playback.

### Safe operator checks

Check memory and GPU headroom in PowerShell:

```powershell
$os = Get-CimInstance Win32_OperatingSystem
"Available RAM: $([math]::Round($os.FreePhysicalMemory / 1MB, 2)) GiB"
nvidia-smi --query-gpu=name,memory.used,memory.total --format=csv,noheader,nounits
```

Use dashboard activation only when its preflight passes. Sequential Qwen requires **3.5 GiB** available RAM; performance mode requires **6.5 GiB** and **2,560 MiB free VRAM**. The pipeline retains the **2.5 GiB runtime floor**. The latest implementation snapshot had **2.23 GiB** available RAM, so model execution was not attempted.

While Santa is stopped, select the intended input/output devices, press **Refresh devices**, run **Test microphone** while speaking, and inspect the live level/RMS. Then press **Play cached speaker test** and verify the audio physically. Only after these pass and resource preflight is green, activate Santa and try a few short English turns. Stop the session with the dashboard control or close the server with **Ctrl+C**. For device IDs and rates at any time:

```powershell
uv run --no-sync python scripts/santa_voice.py --list-devices
```

### Phase 6 implementation results

- **130 automated tests passed**, including 30 deterministic synthetic persona scenarios, session reset/inactivity behavior, repeated-response replacement, device/configuration guards, and stop-during-playback cancellation. The synthetic scenarios exercise rules and validators; they do **not** verify Qwen's actual response quality.
- `uv lock --check`, Python `compileall`, CLI help, and `git diff --check` passed. No package or model download occurred.
- Current host snapshot: **2.23 GiB available RAM**, **GTX 1650 at 0/4,096 MiB**, **C: 58.6 GiB free**, **E: 72.4 GiB free**. This is below the 2.5 GiB runtime and 3.5 GiB sequential gates, so no local inference was started.
- A dashboard process that was already running measured **40.3 MiB** working set at one point; this was not a fresh-start Phase 6 measurement. Browser memory was not isolated.
- ElevenLabs allowance remains **5/5 requests and 333/500 characters**. No live API request was made and the ledger was not edited.

Actual Qwen persona quality, full-stack latency, microphone speech pickup, Bluetooth/wireless playback latency, disconnect recovery, and acoustic echo suppression remain operator validation tasks. The warm **2–4 second** response target has not been achieved or verified here.

Automated regression verification: **120 tests pass**. Fresh-interpreter import checks verified dashboard startup does not import Torch, Kokoro, Faster Whisper, Silero VAD, ONNX Runtime, or NumPy. The browser smoke check confirmed actual device enumeration, live RAM/VRAM/storage, empty Ollama residency, and the exhausted application allowance. The dashboard began STOPPED; the explicit resource-gated activation probe then showed ERROR with no active session. Physical microphone/speaker tests and active AI conversations remain operator actions and have not been claimed as verified here.

## Phase 8.2 — Preparing live conversation testing

Live validation is operator-led; this phase does not activate Santa, send ElevenLabs synthesis requests, record test audio, or change Windows settings. Because the previous ElevenLabs key was exposed in earlier tool output, the operator must revoke it and replace it manually. Configuration checks report only whether required values are present; never use commands that display `.env` contents.

The application keeps the historical ElevenLabs test ledger append-only: **5/5 requests and 333/500 characters consumed**. A separate persistent ledger supports later, explicitly authorized bounded allowances. No additional allowance is active by default. Each synthesis attempt reserves one request and its input characters atomically before the request; failed requests remain consumed. Corrupt or locked ledgers block remote synthesis. Allowances do not renew automatically and do not enable provider overage. Dashboard/release status distinguishes the application test allowance from the actual ElevenLabs account quota.

Only after the operator approves numeric limits and confirms the replacement key and disabled overage setting, the allowance can be activated with this interactive command (replace the example limits with the approved values):

```powershell
uv run --no-sync python scripts/authorize_elevenlabs_allowance.py --requests 1 --characters 50
```

The script requires typing the exact limits into its confirmation prompt. Do not run it until those limits are explicitly approved. This action creates an append-only record under `.cache`; it does not call ElevenLabs. No live synthesis was performed during Phase 8.2 implementation.

### Operator test modes

Restart the dashboard by stopping its existing terminal with `Ctrl+C` (do not force-close a process), then start it from the project root:

```powershell
uv run --no-sync python scripts/santa_dashboard.py
```

In another PowerShell window, run the read-only release preflight:

```powershell
uv run --no-sync python scripts/validate_release.py
```

Resolve every `BLOCKED` result. Sequential Qwen needs at least **3.5 GiB** available RAM; the runtime floor is **2.5 GiB**. Performance needs **6.5 GiB** and **2,560 MiB** free VRAM. Do not bypass a failed gate. In the dashboard refresh devices, explicitly select the intended microphone and speaker, run the microphone pickup test while speaking, check the level meter, then play the cached WAV. Device enumeration is not physical verification.

**A. Local recognition/Qwen with mock TTS** (no ElevenLabs requests, no spoken generated output):

```powershell
uv run --no-sync python scripts/santa_voice.py --input-device 2 --output-device 4 --language en --execution-mode auto --tts-provider elevenlabs --mock-tts
```

**B. Fully local conversation with Kokoro** (no remote TTS; requires the normal local model and resource preflights):

```powershell
uv run --no-sync python scripts/santa_voice.py --input-device 2 --output-device 4 --language en --execution-mode auto --tts-provider kokoro
```

**C. Local recognition/Qwen with exclusive ElevenLabs speech** (requires a manually rotated key and a separately approved, active additive allowance; no fallback to Kokoro):

```powershell
uv run --no-sync python scripts/santa_voice.py --input-device 2 --output-device 4 --language en --execution-mode auto --tts-provider elevenlabs
```

Use `Ctrl+C` to stop gracefully. For each mode, record actual speech-end-to-audio-handoff latency, provider, resource readings, and whether sound was physically heard in a separate operator log. Do not treat mock results as spoken-output verification. Test ten exchanges, follow-up memory, reset/isolation, background noise, room echo, and stopping during listening/playback. No microphone test, speaker test, model inference, or physical acoustic behavior is claimed verified by the automated suite.

The diagnostic and dashboard API never return credential values. The dashboard displays historical and active additional application allowances only; it does not report ElevenLabs account quota. Existing RAM/GPU safeguards remain unchanged.

Phase 8.2 checks: **146 automated tests passed**, including the 139-test baseline; `uv lock --check`, compileall, diff whitespace check, and authorization CLI help passed. The final read-only release diagnostic reported **2.78 GiB available of 11.86 GiB** (other recent samples ranged from 2.27–2.54 GiB), below the 3.5 GiB sequential Qwen gate; GTX 1650 was 0/4,096 MiB used. It found the valid Faster Whisper cache on E:, 20 enumerated input/output endpoints, Ollama/Qwen metadata available, C: 55.26 GiB free and E: 72.38 GiB free. `.env` was present, ignored and untracked; required configuration was populated, with no values printed. It reported the historical allowance **5/5, 333/500**, and no authorized additional allowance. Dashboard was responding in `ERROR` from its prior blocked activation. No model inference, live API request, microphone pickup, or speaker playback was performed; release readiness remains **blocked by RAM** and pending operator audio tests.

## Phase 8.3.1 — Santa Control Center redesign

The operator dashboard is reorganized into four responsive views: **Live conversation**, **Audio setup**, **AI configuration**, and **Diagnostics**. Live conversation is the default. It presents the backend's actual state, finalized visitor transcript, validated Santa response, session duration, completed turns, last response timing, microphone telemetry, and a bounded memory-only conversation history. The focus view hides secondary controls for operator use; Escape exits browser fullscreen. Transcript and response strings are rendered as text.

Audio device selection, refresh, microphone/speaker checks and audio settings remain in Audio setup. Provider, execution mode, language, mock TTS, acknowledgement and session settings remain in AI configuration. Diagnostics reports live RAM/CPU/GPU, Ollama residency, model cache readiness, storage, unchanged resource gates, timing and the application ElevenLabs allowance. Backend history and microphone-level telemetry are bounded and memory-only; reset and new activation clear the session view. The dashboard does not expose credentials or alter the exhausted ElevenLabs ledger.

**Verification:** all **150 automated tests passed** after the redesign, including history privacy/bounds, telemetry, response callbacks, unique event IDs, and dashboard history API/view structure. A temporary loopback preview rendered successfully in a browser; the backend reported `STOPPED` and was shut down without activating Santa. During that preview the Python dashboard process measured **35.1 MiB working set**, and the host reported **4.22 GiB available of 11.86 GiB**. The resource panel correctly allowed sequential mode (3.5 GiB gate met) and blocked performance mode (6.5 GiB RAM / 2,560 MiB VRAM requirement not met). The cached Faster Whisper snapshot was found ready on E:. This is a single idle process sample, not a sustained peak. Browser memory was not isolated from other browser processes. No AI model was loaded, no microphone or speaker test was performed, and no ElevenLabs request was made. Actual live conversation readiness remains subject to resource preflight and operator audio checks.

Start the dashboard with `uv run --no-sync python scripts/santa_dashboard.py` and open `http://127.0.0.1:8765`. The redesign does not change the AI architecture or resource safeguards.

## Phase 8.3.2 — Microphone activation diagnosis

A one-time dashboard microphone check on Realtek device 2 captured samples at **RMS 0.0015 / peak 0.021**. The recognizer's prior RMS rejection threshold was 0.002. The dashboard now passes the threshold with the correct `SANTA_ASR_MIN_RMS` environment name and defaults to **0.001**. This single capture did not compare a silent baseline with spoken speech and is not a completed microphone calibration.

The dashboard remains `INITIALIZING` until the isolated VAD worker initializes, the selected microphone stream opens, and its first audio block is received. Startup now reports backend stages (resource check, Qwen check, speech detection, VAD ready, microphone open, waiting for audio readiness), with elapsed time. An error before readiness ends initialization instead of retrying forever; initialization is bounded by a 60-second listener-worker timeout and a 90-second dashboard watchdog. The operator can stop during initialization, and a failed attempt releases the worker so activation can be retried. This confirms frames are arriving; non-silent pickup still requires speaking and checking the live RMS meter. ASR rejection reasons (quiet audio, empty transcript, repetitive background speech) produce actionable dashboard notices.

**Local diagnostics (2026-12-06):** device 2 capture plus Silero VAD produced RMS **0.003920**, peak **0.078644**, maximum speech probability **0.9273**, and finalized one live utterance. The isolated listener worker delivered **36 mic-level events**, detected speech, and returned an utterance without errors. Faster Whisper loaded locally in **1.06 s**, reached **326 MiB** peak during load and **581 MiB** during live listening; it transcribed multiple live utterances and explicitly rejected an empty one. Audio was processed in memory only; no recording was saved. These checks establish input capture, VAD, and local STT operation, but do not verify the entire Qwen/TTS conversation pipeline or ElevenLabs output. No live ElevenLabs request was made.

Phase 8.3.2.1 adds regression coverage for readiness progression, fatal pre-ready errors, stop during initialization, child exit handling, and timeout cleanup. **156 automated tests passed**; `compileall` and `git diff --check` passed. Restart the dashboard for readiness changes to take effect. In Audio Setup, confirm the currently enumerated Realtek device and RMS **0.001**; activate only when resource preflight passes. The 3.5 GiB sequential and 6.5 GiB/2,560 MiB performance gates remain unchanged.

**Phase 8.3.2.1 startup diagnosis (2026-12-06):** the old event history did not retain worker startup exceptions, so the original failed attempt cannot be assigned to a specific device/driver exception after the fact. Code inspection found the regression: failures before `input_ready` entered the ordinary recover/retry loop, which intentionally suppresses `LISTENING`, leaving no terminal dashboard state. The `/quit` control path also consumed startup cancellation without stopping the pipeline. Both paths now fail visibly or stop cooperatively. Live conversational activation was not run during this fix because available RAM was **2.53 GiB**, below the unchanged **3.5 GiB** sequential Qwen preflight. A device-2 mic pickup check is separate from VAD/Whisper/Qwen activation and does not validate this readiness event path. No ElevenLabs request was made.

**Current microphone stream check:** device 2 still enumerates as `Microphone (Realtek(R) Audio)` via MME and supports 16 kHz. A fresh 1.5-second in-memory stream test received 18,432 samples (1.61 s measured), RMS **0.004838**, peak **0.022018**; nothing was saved. This verifies the audio stream is producing frames, not that speech passed VAD or that the full dashboard transitioned to LISTENING. At the same check, RAM was **2.74 GiB**, so the required sequential AI preflight failed and the actual VAD readiness transition/full conversation were not started.

## Phase 8.3.3 — Speech detection worker startup

**Confirmed startup bottleneck:** during actual dashboard activation, Windows `Process.start()` returned in about **11 ms**, but the spawned child stalled before reporting `worker_started`; a second attempt reached child bootstrap but stalled while importing VAD dependencies. The dashboard history showed the 60-second listener-worker timeout firing with an actionable startup error. The 90-second dashboard watchdog did not fire in these runs because the lower-level 60-second timeout ended first. Isolated worker runs without the dashboard's blocking stdin reader completed normally. The dashboard CLI had started a background `input()` reader while Windows multiprocessing was spawning/importing the child; replacing that reader in dashboard mode with nonblocking `PeekNamedPipe` polling removed the spawn/import stall. The interactive console reader is delayed until VAD initialization for standalone CLI use.

The Silero code path also imported PyTorch unnecessarily: `silero_vad.load_silero_vad(onnx=True)` imports `torch` in its package module and wraps ONNX input/output in tensors. The adapter now resolves the package-bundled `silero_vad.onnx` asset and invokes `onnxruntime` directly with CPU-only execution and one inference thread. No dependency or model was added. The local ONNX file is **2,204,103 bytes** in `.venv\Lib\site-packages\silero_vad\data\silero_vad.onnx`; the direct VAD path does not import `torch`, access Hugging Face caches, or make network requests.

**Live dashboard activation:** with Realtek MME input device 2, output device 4, English, Sequential, ElevenLabs provider selected and Mock TTS enabled, the dashboard reached `LISTENING` in **1.1 seconds**. Recorded milestones (elapsed from worker creation request): process creation **0.011 s**, worker bootstrap **0.242 s**, VAD dependency imports **0.360 s**, ONNX Runtime import **0.503 s**, ONNX session ready **0.532 s**, synthetic silence inference complete **0.533 s**, microphone open **0.534 s**, first audio block received **0.796 s**. Separate adapter load plus synthetic inference took **0.414 s** in a standalone run and returned silence probability **0.01082** without `torch` loaded. The full startup stage timings are exposed by `/api/status` and `/api/events`.

**Conversation check status:** the live session was gracefully stopped after verification. VAD/STT cycles returned empty Faster Whisper transcripts; completed conversational turns remain **0**. No Qwen inference was verified in this session. The live input meter was around RMS **0.0002–0.0005**; this was not a controlled capture of an operator-spoken phrase. Available RAM was **4.50 GiB** after activation; sequential preflight passed, performance mode remained blocked at its unchanged 6.5 GiB gate, and VRAM use remained 0/4,096 MiB. The failed attempts verified worker timeout behavior; the 90-second watchdog remains covered by automated lifecycle tests, not a separate live timeout run. No ElevenLabs request was made. The final regression suite passed **159 tests**; `compileall` and `git diff --check` also passed.

## Phase 8.3.4 — Microphone calibration and speech recognition reliability

**Audio path comparison:** the dashboard mic test and the conversation listener both use `MicrophoneCapture` with the selected endpoint and configured gain. SoundDevice supplies float32 samples; there is no normalization. Both paths use mono mixing (average up to two channels), resampling to 16 kHz, then optional configured gain with clipping to [-1, 1]. The listener sends those same processed float32 samples through VAD segmentation into Whisper. Device 2 currently enumerates as Realtek MME, two input channels, default 44.1 kHz, and accepts 16 kHz. Dashboard tests now report source format, per-channel RMS and mono-retention ratio to reveal possible stereo cancellation.

**Cause status:** the previous 0.004838 RMS and later 0.0002–0.0005 RMS values were not controlled comparisons of the same spoken phrase. The adapter path is shared, so a test-versus-conversation preprocessing mismatch was not found. Quiet capture below the configured 0.001 minimum is rejected before Whisper; a finalized segment whose Whisper output is empty/no-speech is reported separately. The low live samples do not prove the microphone is defective or that spoken recognition succeeds; channel averaging and actual speech pickup still need operator measurements.

**Calibration and diagnostics:** Audio Setup provides separate four-second silent-noise and normal-speech measurements. It reports raw (resampled mono before gain) and post-gain RMS/peak/clipping, per-channel RMS, source sample rate/channels and mono retention. It calculates speech-to-noise separation and proposes gain/RMS only when both measurements use the configured same endpoint, separation is at least 10 dB, and neither capture is clipped or strongly attenuated by mono mixing. Applying values requires a separate explicit button click and confirmation. Only aggregate numbers are retained in memory; no audio or transcript is written. Each live finalized utterance reports raw/post-gain RMS, peak/clipping, speech and complete segment duration, sample count, source format, VAD confidence, endpoint delay, Whisper inference duration and categorized rejection (weak level before ASR, no-speech, empty Whisper output, repetition, stale utterance or other).

**VAD verification:** the direct ONNX input contract remains a 512-sample float32 frame at 16 kHz, with 64 samples of context and recurrent state shaped (2,1,128). Context/state reset between utterances; synthetic unit tests check pre-roll, end silence and raw/processed alignment. The actual ONNX load/inference test was skipped on this run by its existing 3.0 GiB resource gate; the real adapter had passed load plus synthetic inference during Phase 8.3.3. No thresholds or safety gates were lowered.

**Current validation status (2026-12-06):** available RAM sampled at **1.34 GiB** and later **2.24 GiB**, below the existing 3.0 GiB VAD/Whisper worker requirement, 2.5 GiB runtime floor and 3.5 GiB sequential Qwen gate. Therefore cached Faster Whisper inference, guided live calibration, operator-spoken phrases and full conversations were not run during this implementation. Existing WAV samples are generated TTS audio, not operator speech; no model was loaded and no ElevenLabs request was made. The automated suite passed **165 tests** with one actual ONNX test skipped for the 3.0 GiB gate. Compilation and dashboard frontend binding checks passed.

**Operator calibration required:** restart the dashboard gracefully in its original PowerShell window with **Ctrl+C**, then run:

```powershell
uv run --no-sync python scripts/santa_dashboard.py
```

Open `http://127.0.0.1:8765`, choose **Audio Setup**, refresh devices, select **Microphone (Realtek(R) Audio), MME** (currently device 2), and keep Santa stopped. Click **Measure silence** and remain quiet for four seconds. Then click **Measure my speech** and say “Hello Santa, how are you?” at normal volume from the usual position. Send back the displayed raw/post-gain RMS, both channel RMS values, mono retention, peak/clipping, speech-to-noise value and warnings. Do not apply suggested settings if the display flags channel attenuation, clipping, low separation or a device mismatch.

After available RAM reaches at least **3.5 GiB**, isolate cached prerecorded STT first with:

```powershell
uv run --no-sync python scripts/santa_stt.py transcribe artifacts/voice_comparison/am_santa_speed_1.wav --language en
```

The five operator phrases and three complete Mock-TTS conversations remain pending. No live spoken phrase or full conversation is claimed by this phase.

### Experimental streaming controller status

The FastAPI controller has an opt-in, mock-only speculative engine when a
caller injects an accounted loopback stream factory and fake provider
transports. The regular `uv run --no-sync python scripts/olaf_api.py` startup
remains sequential and does not expose the experimental engine. This backend
checkpoint made no live requests and does not change the existing frontend.

## Phase 9.7.6B — Experimental dashboard launcher and frontend (offline mock only)

The opt-in local launcher `uv run --no-sync python scripts/olaf_api.py --enable-mock-streaming --port 8767` serves the exported Next.js app and injects the existing streaming controller bridge, deterministic loopback Flux fixture, fake Groq/Fish transports and disposable SQLite mock ledger. The regular launcher remains sequential-only; the streaming engine is advertised only when that factory is actually injected. Both launch modes keep external execution disabled. The experimental capture source is synthetic PCM: it exercises accounted transport, speculative authorization and commitment, but does not access the physical microphone, make provider calls, or play audio through a speaker.

The dashboard reads engine capabilities from FastAPI, keeps Sequential selected by default, and saves an engine change only after the backend accepts it while STOPPED and resources are released. Streaming state distinguishes provisional from committed data and surfaces backend transcript, draft, commitment, playback, PCM, event, attempt, protected-capacity and mock-budget telemetry. Missing timing values remain unavailable. The existing sequential/manual/buffered path, device configuration, diagnostics, budget display and event mode remain available. FastAPI origin/host checks are scoped to the configured local port; the launcher has a `--port` option to allow side-by-side local verification without stopping an existing dashboard.

**2026-12-18 verification:** 506 tests passed and 3 skipped under the offline network guard; the focused dashboard/controller tests passed 31. Next.js 16.5.2 typecheck and static production build passed. Chrome loaded the exported app from FastAPI on ports 8767 (explicit mock-streaming) and 8768 (standard launcher). The experimental UI selected the streaming engine, activated, accepted manual synthetic capture, showed matching provisional/authoritative transcript, and committed exactly one response/history turn. Backend evidence: one STT stream, one LLM attempt, one TTS attempt; one speculative hit; one playback handoff; 109 ms synthetic EOT-to-handoff; 194,560 PCM bytes accepted and handed; peak queue 23,040 bytes; no clipping/dropped frames; transport closed and cleanup released. These numbers are mock/synthetic and are not real conversation latency. The standard launcher reported only Sequential and explained that the explicit mock streaming option is required. Stop and engine switching after cleanup were verified. A too-fast synthetic microphone implementation was corrected to pace 1024 samples at 16 kHz rather than producing 6.4x real-time data; the first UI capture was correctly discarded at the 15-second cap and made no provider attempts.

The browser screenshots were inspected in the live Chrome window; this automation surface does not provide a supported way to save screenshots as image files. No physical audio acceptance, real provider request, live allowance use, external WebSocket, or physical-device streaming is claimed. ARM64 remains unverified. The offline guard blocks external Python socket connections during tests but is not an OS firewall or a sandbox for arbitrary native/trusted Python code.

### Phase 9.7.6C — physical audio with mock providers

The explicitly opt-in `--enable-physical-mock-streaming` launcher opens the
selected microphone for manual capture and plays the existing cached Fish WAV
sample through the selected output device, while retaining the accounted
loopback Flux fixture and fake Groq/Fish providers. Speech is captured and
converted to 16 kHz mono PCM16 in memory, but the displayed transcript and Olaf
reply are deterministic mock data and do not recognize or reflect what was
spoken. No provider endpoint is contacted and no audio or conversation is
written to disk. Playback occurs only after authoritative EOT commitment; the
microphone callback queue is not consumed during provider work/playback and is
discarded before an 800 ms cooldown ends. Dropped frames reject the capture
before transport submission.

After verifying device IDs in the dashboard, launch on a separate port so an
existing local server is left alone:

```powershell
uv run --no-sync python scripts/olaf_api.py --enable-physical-mock-streaming --input-device 2 --output-device 6 --gain 4.0 --port 8767
```

Open [http://127.0.0.1:8767](http://127.0.0.1:8767), select the experimental
streaming engine while STOPPED, save it, and activate Olaf. Start and finish a
manual capture for each turn. The UI labels physical input and cached playback
separately from mock transcript/response. Stop the session before closing the
server. The launcher requires explicit input/output indices and checks 16 kHz
mono capture and 44.1 kHz mono playback support before startup. Device IDs can
change after reconnection.

Device preflight on 2026-12-18 found Realtek MME microphone 2 and Realtek MME
speakers 6; 16 kHz mono float32 input and 44.1 kHz mono float32 output passed
capability checks. Output index 4 is currently the Microsoft Sound Mapper, so
the launcher command was corrected before any capture or playback. Airdopes
121v2 appears at another index and is not selected. Physical operator acceptance is pending until the first turn
and ten consecutive turns complete with audible playback confirmed. Automated
fixtures do not establish physical acceptance.
