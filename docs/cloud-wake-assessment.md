# Cloud wake assessment

Status: experimental mock controller integration is implemented and offline
verified. Live providers remain disabled; actual wake recognition remains
unverified.

The isolated candidate accepts an already-reserved accounted Flux stream and
requires `mip_opt_out=true` in its destination. Eager and resumed events do not
invoke a coordinator. The exact query is included in the durable capability
binding. Four loopback scenarios cover matching and diverging eager/final
transcripts. This is not controller acceptance or physical wake validation.
On an accepted authoritative final transcript, the controller submits the
remaining question to the existing protected response path without another STT
request. A wake without a question uses a synthetic greeting prompt. Rejected
candidates never reach the coordinator. Wake STT has its own mock allowance,
and diagnostic state exposes numeric usage. This path remains experimental and
does not establish physical detection or live provider readiness. Controller
tests cover unrelated speech rejection, similar phrases, immediate questions,
duplicate events, reset/stop races, inactivity, exhausted wake allowance,
dropped frames, queue overflow, stream disconnect, and suppression of Groq/Fish
execution for rejected candidates. The current full offline suite completed
with 544 passed and 1 skipped. These are fixture results, not acoustic
recognition measurements.

## Dashboard control and diagnostics

Phase 9.7.8.2B adds a stopped-only `Wake transcription · offline mock fixture`
conversation mode. Selecting it also selects the experimental mock streaming
engine and forces mock provider mode; backend validation rejects the mode if
the accounted fixture is unavailable. While active, session activation and
Stop control the listener. Manual capture and simulated-wake HTTP actions are
not accepted as a way to enter the cloud-wake path. REST and WebSocket state
show attempts, acceptances, rejections, reason-code counts, transmitted
loopback audio duration, connection time, allowance consumption and remaining
requests/audio units. Rejected transcript content is not surfaced.

The dashboard says that the mode sends audio only to the local loopback
fixture, that fixture transcripts are synthetic, and that a future separately
authorized live mode could send candidate speech to Deepgram before wake
confirmation. Stop releases owned session resources; capture-mode changes are
accepted only after the controller is stopped. Live provider execution stays
disabled.
The official Flux v2 reference explicitly documents `mip_opt_out`:
https://developers.deepgram.com/reference/speech-to-text/listen-flux

An owner-managed microphone could feed the existing energy or WebRTC detector.
On a local speech candidate, reserve a bounded live STT connection and maximum
audio duration in the existing durable ledger before opening Flux, then send
bounded pre-roll and subsequent PCM through its accounted transport. Only an
authoritative EndOfTurn transcript may enter `AuthoritativeWakeGate`. Accept
the exact leading phrases Hi Olaf or Hey Olaf, preserving any remaining words
for the first conversation turn. Declined candidates are discarded in memory.
Once accepted, retain the existing conversation lifecycle and 30-second reset.

The existing runner currently forwards eager events to the speculative
coordinator. It must gain a separate pre-wake STT-only path so neither eager
events nor interim text can initiate Groq or Fish before authoritative wake
acceptance. Duplicate, stale and stopped events must be rejected across the
actual integration boundary. The standalone decision fixture is not proof that
this production boundary exists. `mip_opt_out=true` support and destination
binding must be implemented and verified before live execution. Keep mock and
live allowances isolated, reserve before connection, bound duration and retain
consumed reservations after cancellation or failed requests.

Each detected speech burst can send nearby conversations before a wake phrase
is established. Site notice, privacy review, microphone placement, and a
decision about children and bystanders are needed. Deepgram currently documents
that audio and transcripts are retained for model improvement by default;
`mip_opt_out=true` opts an individual STT request out and Deepgram states the
request audio/transcript are not retained after processing. Request/usage
metadata remains retrievable for 90 days, with summarized usage retained
longer. This is distinct from operator consent and does not establish a data
residency guarantee for the global endpoint.
https://developers.deepgram.com/trust-security/your-data

Deepgram's published Flux English pay-as-you-go price is $0.0065 per processed
audio minute, per-second without block rounding; keyterm prompting is an
additional $0.0013/minute if used. Prices are snapshots, not account guarantees.
https://deepgram.com/pricing

Illustrative eight-hour wake-only scenarios, not measurements: quiet, 10
candidate bursts/hour of 3 seconds = 4 minutes = $0.026; moderate, 60/hour of
4 seconds = 32 minutes = $0.208; crowded, 300/hour of 5 seconds = 200 minutes
= $1.30. Connection lifetimes and transmitted seconds can differ from these
assumptions because of setup, pre-roll, trailing silence and reconnects. Provider
billable duration requires verification against actual usage records. If the
stream stays open, connection lifetime may approach eight hours even when less
audio is sent; Voice Agent pricing is different and is based on connection time.
Examples exclude regular post-wake conversations, Groq, Fish and optional
add-ons. Continuous 480-minute audio would cost $3.12 at the quoted rate.

Prior physical trials showed false triggers, fragmented sentences, captures
lasting to the 15-second limit and dropped blocks; timing was inconsistent in
some trials. These observations do not establish which VAD or settings are
suitable. Compare both detectors on identical frames, measure misses, false
starts, truncation and endpoint delay, reject dropped-frame turns, and test
physical playback suppression and cooldown. Wake latency includes local speech
confirmation, Flux connection setup, audio transmission and authoritative EOT;
none has been measured for this design. Wait for final EOT before provider
drafting, so the first response will likely be slower than post-wake speculation.

Porcupine runs locally but requires a valid AccessKey and event licensing review.
openWakeWord requires a suitable licensed custom model and its runtime, and its
bundled pretrained model terms are non-commercial. Both require separate
dependency/model approval. Cloud gating reuses the existing provider stack but
exposes pre-wake speech and depends on VAD and connectivity. Prefer a local
wake engine if licensing and event testing permit; otherwise evaluate this
cloud option only after explicit privacy, budget and live-test approval.
