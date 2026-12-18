# Draft runbook — bounded Deepgram wake-gate validation

Status: **not executable / approval checkpoint only**. This document does not
authorize a request. Do not run the generic `--enable-live` dashboard for this
test: it enables a response pipeline with Groq/Fish allowances, while this
validation must be STT-only. No wake-specific live controller or consent
boundary currently exists.

## Purpose and permitted data

One controlled request to verify the existing authoritative transcript gate
against a prerecorded, consented test clip that says “Hi Olaf, can you tell me
a short story?” The clip must be created by a consenting adult in a quiet
private room, contain no third-party speech or personal information, and be
kept only in memory or in a pre-existing operator-selected local test file.
Do not use an ambient/public-event recording. No real visitor or bystander
audio is in scope. The result is a one-request gate check, not a physical
microphone accuracy evaluation or end-to-end conversation.

## Proposed hard limits

- Provider: Deepgram Flux STT only; no Groq, Fish Audio, LLM, TTS, or playback.
- Destination: `wss://api.deepgram.com/v2/listen`.
- Model: `flux-general-en`; encoding `linear16`; sample rate `16000`; one
  channel; `keyterm=Olaf`; `mip_opt_out=true`.
- Maximum provider submissions: 1, no retry/reconnect.
- Maximum submitted audio: 5,000 ms / 160,000 bytes. Maximum connection
  lifetime: 30,000 ms. End the stream immediately after authoritative EOT or
  timeout. Do not send more audio when either bound is reached.
- Only authoritative `EndOfTurn` text may be shown to the operator and passed
  to the wake gate. Do not enable Groq/Fish or retain the transcript.
- Maximum estimated Flux cost at currently published pay-as-you-go prices:
  5 seconds × ($0.0065/min + $0.0013/min keyterm add-on) = **$0.00065**.
  This assumes all 5 seconds are processed and excludes taxes, billing-plan
  variation, credits and any price change. It is an estimate, not a guaranteed
  bill ceiling. Recheck official pricing immediately before approval.

## Required authorization before this can run

An operator must separately approve exactly one STT-only request and the data
scope above after seeing, in the authorization UI/command:

1. Provider and exact WSS destination/model/query, including the
   `mip_opt_out=true` setting.
2. That raw 16 kHz mono PCM for a nearby speech candidate is sent to Deepgram
   before wake acceptance; this specific test substitutes only the consented
   prerecorded clip.
3. Purpose: validate the authoritative wake phrase gate; no response pipeline.
4. 5-second / 160,000-byte audio limit, 30-second connection limit, one
   request, zero retries, zero reconnections, and the estimated cost above.
5. Provider retention: MIP opt-out means Deepgram states it does not retain
   request audio/transcripts after processing, but request/usage metadata
   remains available for 90 days and summarized usage may remain longer.
   Global endpoint has no residency guarantee.
6. A defined expiration/revocation control and an immediate stop action.

**Blocker:** the existing `olaf_authorize_live.py` prompt only binds provider
and generic numeric units; `BudgetLedger` has no expiration or revocation, and
`scripts/olaf_api.py --enable-live` configures all three providers. No command
currently implements the required wake-only consent, purpose, destination,
expiry/revocation, or prerecorded-file transport. Therefore there is no safe
executable authorization command at this checkpoint. Before live validation,
implement the smallest STT-only runner and purpose-bound, expiring/revocable
authorization and test it offline. Then request separate approval for the
exact generated command. Do not reuse or replenish any unrelated allowance.

## Execution and diagnostics after that blocker is cleared

The future runner must load the approved file without storing a copy or
printing its contents, construct the exact WSS request above, reserve and
claim the one-use STT authorization before connecting, then submit a single
PCM stream. It must fail closed if the authorization is missing, expired,
revoked, mismatched, consumed, over budget, or if the operator cancels.

Record only: UTC start/end; provider request ID if returned; HTTP/WebSocket
status and sanitized provider error code; audio milliseconds and bytes
submitted; connection duration; candidate attempt count; whether authoritative
EOT arrived; gate accept/reject reason; and `mip_opt_out` confirmation from
the provider request log when available. Do not log audio, transcripts, API
keys, authorization secrets, or raw provider frames. The transcript may be
displayed transiently to the consenting operator for accuracy review, then
discarded.

## Success, failure, emergency stop, cleanup

Success requires one successful authorized WSS session, exactly one bounded
audio submission, authoritative final transcript matching “Hi Olaf” and the
remaining question, a correct gate decision, zero Groq/Fish requests, and no
persistent audio/transcript. Eager/interim text alone is a failure. Any
unexpected provider, budget, destination, privacy or authorization state is a
failure.

On any unexpected result, operator presses the dedicated Stop control; the
runner cancels the stream, closes the socket within its deadline, invalidates
the generation and prevents further sends. If local stop does not complete
within the documented bound, terminate only the identified dashboard process
from its owning terminal and revoke the test authorization. The current app
does not yet provide this wake-specific emergency-stop/revocation combination,
which is another blocker to execution.

After the single request: stop the session, verify zero LLM/TTS reservations,
verify the STT request and remaining allowance, delete only the approved
temporary test clip if one was created for this run, and revoke/expire the
purpose-bound authorization. Preserve sanitized numeric ledger evidence.

Sources: [Deepgram Flux reference](https://developers.deepgram.com/reference/speech-to-text/listen-flux),
[Deepgram data retention](https://developers.deepgram.com/trust-security/your-data),
[Deepgram pricing](https://deepgram.com/pricing).
