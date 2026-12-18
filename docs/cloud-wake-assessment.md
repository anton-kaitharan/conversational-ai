# Cloud wake assessment

Status: offline transcript decision prototype only. It is not connected to the
dashboard, streaming runner, or a provider. Live execution remains disabled.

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
is established. Site notice, privacy review, microphone placement, retention
settings, and a decision about children and bystanders are needed. Deepgram
documents that audio and transcripts are retained for model improvement by
default; its opt-out is request-specific and retains operational metadata.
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
