# Phase 9.7.8.2C — cloud wake privacy and security review

Status: offline review complete; live wake execution is **not ready and remains
disabled**. The reviewed baseline is commit `37a6a797edeffa2e16c701605e5b6bef7de235a1`.

## Data flow and trust boundaries

```mermaid
flowchart LR
  MIC[Owner-managed microphone] -->|float samples, in memory| VAD[Energy candidate endpoint]
  VAD -->|bounded pre-roll + candidate PCM16, in memory| STREAM[Accounted Flux session]
  STREAM -->|live design only: WSS, before wake confirmation| DG[Deepgram Flux]
  DG -->|interim / eager / final events| GATE[AuthoritativeWakeGate]
  GATE -->|accepted final wake + remaining question| RESPONSE[Protected response pipeline]
  GATE -->|rejected final transcript| DISCARD[Discard in memory]
  RESPONSE --> GROQ[Groq LLM] --> FISH[Fish Audio] --> PLAY[Playback]
```

The deployed dashboard path reviewed here selects `cloud_wake_mock`, requires
mock provider mode and a mock streaming factory, and targets a literal loopback
fixture. It sends captured fixture PCM only to that local server; fixture
transcripts are synthetic. The standalone wake candidate function also accepts
only an accounted mock-scope stream, a literal loopback destination, and a
destination configured with `mip_opt_out=true`. It is not wired to the live
controller. A generic live provider factory does not authorize this wake mode.

If a future live wake path is implemented, each locally detected candidate
would transmit the captured PCM16 audio, not just the words “Hi Olaf”. Current
candidate limits in the mock controller are 16 kHz, mono, linear PCM16; 15
seconds per candidate (up to 480,000 bytes), a 30-second connection deadline,
and a 64 KiB frame buffer. The query also carries `model=flux-general-en`,
`keyterm=Olaf`, and `mip_opt_out=true`. Depending on speech endpointing, that
audio can include nearby people’s speech, silence, pre-roll, and words before
or after the wake phrase. A wake candidate may therefore disclose a bystander
conversation before acceptance. It must not be used in a public event until
site notice, consent/authority for bystanders and minors, microphone placement,
and event privacy review are resolved.

Local candidate PCM and provisional transcripts are transient in memory. The
wake gate only acts on authoritative `EndOfTurn`; eager/interim events,
duplicates, stale generations, malformed events, disconnects, dropped audio,
and rejected phrases do not enter the response pipeline. Rejected transcript
text is not copied into dashboard diagnostics. Accepted conversation text is
available in the existing in-memory session history and local dashboard, which
is a different boundary from transient pre-wake data. No wake recording or
transcript is written to a file by this path. The mock runtime's temporary
SQLite database contains numeric mock allowance/stream metadata only and is
deleted when the runtime closes. Server logs and exception messages must
remain sanitized; avoid adding raw PCM, transcript, key, authorization ID, or
request-header logging.

### Deepgram retention and MIP

`mip_opt_out=true` is a per-request Model Improvement Program setting, not a
consent mechanism, anonymization, residency selection, or a promise that no
operational metadata is kept. Deepgram's current documentation says opted-out
STT audio and transcript are retained only as long as needed to process the
request and are not retained after the response; request metadata and usage
logs remain retrievable for 90 days and summarized usage may persist longer.
The global `api.deepgram.com` endpoint has no data-residency guarantee. These
are provider statements, not independently measured outcomes or contractual
assurances for this deployment. `mip_opt_out=true` is present in the current
mock destination and its query string is included in the stream capability
binding, preventing removal or mutation without breaking the capability.
`redact_usage` is separate from MIP and is not configured in this prototype.

Sources: [Deepgram data and retention](https://developers.deepgram.com/trust-security/your-data),
[Flux v2 reference](https://developers.deepgram.com/reference/speech-to-text/listen-flux).

## Authorization assessment

The current generic live allowance tool requires interactive `AUTHORIZE LIVE`
confirmation for provider and numeric limits. Reservations are durable,
atomic, scope/provider matched, and consumed before transport. The live Flux
transport separately binds destination, model, session, generation and stream
limits to a one-use permit. The wake candidate function is stricter: it refuses
anything except mock scope. Dashboard mode validation and API tests prevent a
live mode selection from changing this wake path or reaching response
providers.

This is **not sufficient live wake consent**. The generic allowance schema has
no expiry timestamp, revoke operation, or durable operator identity/consent
record. `LiveLimits` checks provider/scope, not wake purpose or user-facing
notice. The generic live launcher also constructs the STT/LLM/TTS pipeline;
it must not be used to authorize a wake-only test because the test requires
STT only and must never enable Groq or Fish. Current controller wiring has no
live wake mode, no wake-only live consent command, and no expiry/revocation
mechanism. Missing/invalid budget state fails closed, but an existing unused
allowance does not expire or become revocable through this ledger. These are
explicit blockers, not assumed protections.

The FastAPI UI is bound to localhost and uses host/origin/JSON checks. Those
checks reduce browser-origin abuse; they are not a sandbox against other local
processes or arbitrary code running in the trusted Python process. No design
here protects against a malicious trusted process.

## Resource, cost, and failure controls

Verified in code for the mock path:

- Candidate audio is bounded to 15 seconds / 480,000 bytes; connection lifetime
  is 30 seconds; transport frame queue is bounded to 64 KiB.
- The mock wake allowance is separate from STT conversation, LLM, and TTS mock
  allowances and is limited to 10 requests / 150,000 input audio-ms / 300,000
  output connection-ms for the fixture runtime.
- Each candidate consumes its request reservation before stream submission;
  failures/cancellation do not refund it. There is no automatic retry or
  reconnection loop. Exhaustion changes the session to `BUDGET_EXHAUSTED`.
- One controller-owned microphone worker serializes candidate work. Stop/reset
  invalidates the generation, cancels the stream and prevents stale wake
  decisions from reaching the response pipeline. The existing post-response
  cooldown suppresses detector work before rearming.
- Failure, disconnect, timeout, stale generation, malformed audio, queue
  overflow, or dropped frames terminate/reject the candidate; rejected speech
  cannot invoke Groq/Fish, playback, or conversation history.

These are implementation limits, not a live authorization or proof of physical
performance. There is no live wake retry path to assess; if one is added, its
retry/reconnect count must default to zero and its maximum attempts and audio
must be reserved up front. The current prototype does not have a separate
emergency-stop endpoint; dashboard Stop and process Ctrl+C are the current
local stop controls. A live pilot must verify a bounded stop and revocation
path before it can proceed.

Current Deepgram pricing page lists Flux English pay-as-you-go at $0.0065 per
audio minute, billed per second without block rounding or minimums. It lists
keyterm prompting as a separate $0.0013/minute add-on. At the present
`keyterm=Olaf` configuration, an upper bound of 15 seconds processed audio is
approximately **$0.00195** per candidate before taxes/credits/plan differences
($0.0065 + $0.0013 per minute × 0.25 minute). This is an estimate from a public
price snapshot, not actual billing. Flux STT is billed on processed audio
duration, unlike Voice Agent, which is billed on connection time. The local
ledger's connection milliseconds are operational limits, not provider charges.

Source: [Deepgram pricing](https://deepgram.com/pricing). Pricing and product
terms can change; recheck immediately before any separately approved live run.

## Offline regression evidence

Existing tests cover silence/no connection, dashboard/REST/WebSocket state,
mode and control bypass attempts, accepted/rejected phrase handling, eager vs
authoritative transcript, duplicates/stale generations, exhaustion,
disconnect, dropped frames, buffer overflow, stop/reset cancellation, and
rejected candidates causing zero LLM/TTS/playback/history activity. This phase
adds explicit tests that a generic live response factory cannot select live
cloud wake mode and that the isolated candidate function rejects live-scope
streams before transport use. Mock playback tests do not acoustically feed
speaker output back into a microphone; they are not physical echo suppression
tests.

Offline evidence establishes only the tested mock/controller boundaries. It
does not establish live authorization expiry/revocation, Deepgram retention
configuration, physical wake accuracy, crowded-room behavior, provider cost,
or live readiness.
