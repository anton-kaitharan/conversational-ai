# Cloud dashboard live-readiness checklist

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
