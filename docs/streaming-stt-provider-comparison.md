# Streaming STT provider comparison for Olaf

**Assessment date:** 2026-12-17  
**Status:** official-doc assessment plus offline-only event/coordinator contracts and an injected-fake-only Flux protocol mapper; no production provider transport/package installed, provider account changed, allowance created, or live request made.
**Current production default:** Groq one-shot transcription in the existing sequential pipeline.  
**Live blocker:** Phase 9.6.3.1 remains unresolved; live execution stays disabled.

## Phase 9.7.0 weighted decision (offline prototype selection)

This decision applies only to provider-independent fake contracts. It does not
authorize an adapter, account setup, allowance, provider switch, or network
request. Weights are used to prioritize evidence, not to fabricate a numeric
provider score. A capability label describes what the cited docs specify; it
does not imply measured latency or recognition accuracy.

| Criterion (weight) | Deepgram Flux English | AssemblyAI STT-3.7 Realtime-Agent | Google Cloud STT V2 `chirp_3` | Azure stable Speech SDK |
| --- | --- | --- | --- | --- |
| Streaming latency / endpointing (25%) | **Strong protocol fit:** explicit eager-EOT, resumed-turn and EOT events; configurable EOT timeouts. No Olaf latency measurement. | **Strong protocol fit:** finalized utterance may precede full turn EOT; explicit `end_of_turn`. Session setup and transcript latency on Olaf unmeasured. | **Good protocol fit:** bidirectional gRPC, interim/final segments, speech activity events/timeouts; EOT is not equivalent to every segment-final event. | **Good fit:** continuous recognition events and SDK stop controls; no comparable numeric stability score. Endpoint behavior must be measured. |
| Interim reliability semantics (20%) | Provider-defined `Update`/eager event and `TurnResumed`; docs give useful draft lifecycle semantics. Real recognition reliability unknown. | `Turn.transcript` is the evolving current-turn transcript; `utterance` finalizes an utterance but can arrive before EOT. Real reliability unknown. | `is_final` finalizes a segment; interim `stability` measures volatility, not correctness. Real reliability unknown. | `recognizing` may revise; `recognized` finalizes a recognized utterance. No documented equivalent numeric stability in the selected baseline. |
| Pricing / free restrictions (20%) | Current pricing page advertises $200 signup credit and lists Flux English at $0.0065/min promo versus $0.0077/min regular, per second/no minimum. Credit is not an Olaf allowance. | Realtime-Agent $0.45/hour, charged by open session time. Pricing advertises up to 333 streaming hours on free accounts; free credit is capped and exact Realtime-Agent model/rate eligibility must be verified. | V2 Standard first tier $0.016/min; no recurring V2 free quota was established. New-account Cloud credits are not a continuing STT allowance. | F0 lists five real-time audio hours/month shared between Standard and Custom, not batch; F0 permits one concurrent base endpoint. S0 is region/tier priced. |
| English + Indian English (15%) | English model is documented, but no explicit `en-IN` locale for Flux English. Name keyterms supported; benefit unmeasured. | 32 languages are advertised; an explicit `en-IN` locale/model promise was not established in the reviewed API matrix. Do not infer Indian-English accuracy from marketing comparisons. | V2 language matrix documents `en-IN` for `chirp_3` in listed locations; verify the intended endpoint/region before selection. | Language matrix documents `en-IN`; English-India accuracy still needs a same-audio test. |
| Integration / ARM64 (10%) | Raw WSS possible with the already pinned project `websockets==17.4` cloud-dashboard extra; no added SDK required for a future raw adapter. Official Raspberry Pi OS ARM64 end-to-end support not documented. | Raw WSS can also reuse the existing pinned `websockets`; vendor Python SDK is optional. Exact Raspberry Pi OS support not documented. | Python requires `google-cloud-speech` plus gRPC/auth dependency graph; no package installation footprint was measured. More project/IAM configuration. | `azure-cognitiveservices-speech` includes native SDK components. Official Python docs list ARM64 Linux distributions including Debian 11/12; exact Raspberry Pi OS release/driver compatibility remains unverified. Windows is supported x64. |
| Privacy / cancellation (5%) | WSS close is client-side lifecycle only. Docs expose MIP opt-out and regional routing controls that must be actively configured and verified. | Send `Terminate` and wait for termination; this ends client session, not proof of billing cancellation. Training/retention controls and applicable plan must be confirmed. | gRPC cancellation/half-close is supported; provider says processing/storage behavior in its data-use documentation. Region/IAM/logging settings need review. | Realtime docs describe audio processed in server memory with no at-rest storage; SDK stop/cancel is client control. Logging must remain off unless reviewed. |
| Future Malayalam (5%) | Flux English is English-only; multilingual Flux languages reviewed do not list Malayalam. | The currently reviewed 32-language realtime list did not establish Malayalam. | V2 language list includes `ml-IN` for `chirp_3` in some locations, but locale/model/region combinations vary. | Language matrix documents `ml-IN`; exact runtime support still needs target resource/region validation. |

### Decision and confidence

**Primary contract-prototype candidate: Deepgram Flux (`flux-general-en`).** The
highest-weighted groups are streaming endpointing and interim-event semantics
(45% combined), where Flux most directly documents the draft lifecycle this
prototype needs (`EagerEndOfTurn` → possible `TurnResumed` → authoritative
`EndOfTurn`). Its public English per-minute price is clear enough for a
comparison. This is a capability-fit decision only; it says nothing about
Olaf's Indian-English transcription quality, connection setup, or latency.

**Alternative: Azure stable Speech SDK.** It is preferable if Malayalam,
explicit `en-IN`, and a documented ARM64 Linux distribution path become more
important than simple raw-WebSocket integration. Its exact Raspberry Pi OS,
audio system libraries, resource-region price, and device push-stream behavior
still need validation. Google V2 is a credible language/adaptation alternative
when the application already has Google Cloud IAM and can accept gRPC. AssemblyAI
is also protocol-compatible but its session-time billing and exact locale fit
make it less attractive for long listening sessions.

No provider has been selected for production. Keep Groq batch STT as the
current sequential fallback. Do not build a live adapter before the historical
Phase 9.6.3.1 incident is resolved and a separate approval is granted.

**Offline contract result:** the provider-neutral prototype names explicit
speech-start, eager-end-of-turn, turn-resumed, segment-final, authoritative
end-of-turn, error, and closed events. Deepgram event mapping is documented
only; no parser or socket adapter exists. Fake reservations exercise separate
STT session-duration, LLM full-input/completion, and TTS character/UTF-8-byte
units with one-use claims. The fake adapter rejects live-scope requests. These
fakes do not authorize or contact a provider.

## Exact candidate contracts from official documentation

The details below are implementation targets for a *future* adapter, not code
or account verification. Check them again immediately before implementation.

### Deepgram Flux English

- **Endpoint/model:** secure WebSocket `wss://api.deepgram.com/v2/listen`,
  `model=flux-general-en`; raw audio requires `encoding=linear16` and
  `sample_rate=16000` (16 kHz is recommended). Send signed little-endian PCM16
  mono; the quickstart recommends 80 ms chunks (1,280 samples / 2,560 bytes).
- **Authentication:** handshake header `Authorization: Token <API_KEY>`.
- **Events:** JSON messages are tagged by `type` (including `Update`,
  `StartOfTurn`, `EagerEndOfTurn`, `TurnResumed`, `EndOfTurn`, and `Error`); a
  transcript-bearing event has transcript/event confidence fields. `Update`
  is a revisable transcript signal. Eager EOT is a draft trigger only;
  `TurnResumed` invalidates it. `EndOfTurn` is the authoritative full-turn
  event. The vendor documents eager/final transcript equality only when no
  turn-resumed event intervenes. No numeric transcript-stability score should
  be fabricated from EOT confidence.
- **Endpoint / vocabulary:** `eot_threshold`, `eager_eot_threshold`, and
  `eot_timeout_ms`; Flux keyterm prompting supports up to 100 terms with a
  500-token aggregate limit. It can bias a name such as “Olaf.” Keyterm effect
  is unmeasured. EOT timeout (silence) remains distinct from final transcript.
- **Cost / constraints:** pricing snapshot (2026-12-17) shows Flux English
  Pay-as-you-go promo $0.0065/min versus listed $0.0077/min; no minimum is
  shown and rates vary by plan/promotion. Pricing advertises $200 signup
  credits and WSS STT concurrency up to 150 on Pay-as-you-go; verify current
  account limits/credit expiry before any test. App allowances still cap use.
- **Close/cancel:** send the protocol close/stream-close control and close the
  WebSocket in `finally`. This terminates local session work; it does not
  establish that already processed audio is unbilled.
- **Python dependency:** a future raw-protocol adapter can use the existing
  pinned `websockets==17.4` project extra; no new SDK is required by this
  prototype. Its installed footprint was not measured here. The official
  `deepgram-sdk` is optional and would require separate dependency review;
  package/download size is not verified.

### AssemblyAI STT-3.7 Realtime-Agent

- **Endpoint/model:** `wss://streaming.assemblyai.com/v3/ws` with query
  `speech_model=assemblyai-stt-3-7-realtime-agent&sample_rate=16000`; audio is
  signed little-endian mono PCM16, raw binary frames. Keep chunk sizes within
  the current API guide; sample integrations use roughly 50–100 ms frames.
- **Authentication:** `Authorization: <API_KEY>` (raw key, no `Bearer`
  prefix). Keep it server-side.
- **Events:** a `Begin` session message is followed by `Turn` objects with
  `transcript`, `end_of_turn`, `end_of_turn_confidence`, `words`, and optional
  `utterance`. Replace the current rolling `transcript`; do not append full
  snapshots. `utterance` is finalized speech but may occur with
  `end_of_turn=false`; only `end_of_turn=true` closes the turn. Word-level
  `word_is_final` is not a turn-end signal. The schema has no equivalent
  general numeric interim stability score. Its `end_of_turn_confidence` is
  endpoint confidence, not transcript correctness. For Realtime-Agent, the
  end-of-turn confidence threshold parameter is not supported; `ForceEndpoint`
  can explicitly close the current turn.
- **Vocabulary / limits:** STT-3.7 Realtime-Agent supports `keyterms_prompt`
  with up to 100 terms (the current API docs specify up to 50 characters and
  six words per term). The effect on “Olaf” is unmeasured. The 32-language
  product claim is not proof of an `en-IN` or `ml-IN` locale.
- **Cost / close:** current public rates are $0.30/hour for Realtime and
  $0.45/hour for Realtime-Agent. Charges track session duration, so close idle
  streams promptly. The current pricing page advertises up to 333 streaming
  hours on free accounts, while support describes a $50 trial balance; exact
  model eligibility and account-specific consumption must be verified. It
  also documents 5 new free-plan streams/minute and a 100 new sessions/minute
  initial PAYG rate that can scale; these are account controls, not app budgets.
  Send `{"type":"Terminate"}` and await `Termination` before close; this is
  not a billing cancellation guarantee.
- **Python dependency:** raw WSS can use pinned project `websockets==17.4`;
  AssemblyAI SDK is optional and not part of the prototype. No SDK install
  footprint or ARM64 runtime validation has been performed.

### Google Cloud Speech-to-Text V2 `chirp_3`

- **Endpoint/model:** regional V2 gRPC `Speech.StreamingRecognize` with
  recognizer resource and `model=chirp_3`; global endpoint is not supported for
  Chirp 3. First stream request carries configuration, later messages carry
  consecutive audio. Configure signed PCM16 mono at the actual sample rate
  (16 kHz is the project candidate); exact language/model/location must match
  the supported-language table.
- **Authentication:** Google Application Default Credentials/OAuth with
  project IAM; service account keys should not be committed or placed in the
  frontend.
- **Events:** `results[]` contains alternatives, `is_final`, and, for interim
  results, `stability` (transcript volatility, not correctness confidence).
  `speech_event_type`/voice-activity events and timeouts are configurable. A
  final result is segment-scoped; half-closing the request stream guarantees
  outstanding final results in the V1 documented contract. The V2 event and
  close behavior must be verified against the selected V2 client/API version.
- **Vocabulary / cost:** Chirp 3 model adaptation supports up to 1,000 total
  biasing phrases per request. Public V2 Standard first tier is $0.016/min and billed by processed time;
  project quotas apply. New-customer general Cloud credits are not a durable
  Speech free tier. Current `en-IN` and `ml-IN` model/location entries vary;
  for example the published V2 matrix lists `en-IN` with `chirp_3` in Europe
  and `ml-IN` with `chirp_3` in US. Verify endpoint residency and latency for
  India before selecting.
- **Close / Python dependencies:** client stream half-close/cancel is
  available, but provider billing is separate. Requires `google-cloud-speech`
  and gRPC/auth dependencies; exact pinned transitive set, download footprint,
  and Windows/Pi test were not performed.

### Azure stable Speech SDK

- **Endpoint/model:** create a Speech resource and `SpeechConfig` with key and
  region; use stable Speech-to-Text `SpeechRecognizer` continuous recognition
  with a selected locale such as `en-IN` (or `ml-IN` in a future language
  phase). Push-stream PCM should match configured signed 16-bit mono
  `AudioStreamFormat` (candidate 16 kHz); confirm encoding and event behavior
  against the SDK version before adapter work. This is a locale/Speech service
  selection rather than a public `model=` identifier like Flux.
- **Authentication:** Speech resource subscription key plus region or an
  Entra/token credential flow. Never expose credentials to the browser.
- **Events:** `recognizing` carries interim result text; it can change.
  `recognized` carries a finalized recognition result; `canceled` reports
  cancellation or transport/protocol failure; `session_stopped` reports
  session closure. No numeric interim stability score is documented in this
  baseline. `PhraseListGrammar` can provide locale-aware phrase hints, subject
  to supported locales and limits. Microsoft recommends no more than 200
  phrases for monolingual recognition to avoid added latency; the phrase-list
  guide documents a 2,000-phrase large-list upper bound and a 200-phrase /
  3,200-character limit for multilingual post-stream refinement. The language
  matrix must be checked for the exact locale (do not assume Malayalam supports
  the same phrase-list feature as English India).
- **Pricing / limits:** current Azure F0 pricing lists five real-time
  transcription audio hours per month, shared with Custom Speech; F0 has one
  concurrent base-model request. S0 lists 100 by default. Confirm the resource
  region, entitlement and quota; do not assume F0 is adequate for public events.
- **Close / privacy / dependency:** stop continuous recognition and close the
  push stream; local stop does not itself prove billing reversal. Microsoft
  documents real-time audio as server-memory processed and not stored at rest.
  Python package is `azure-cognitiveservices-speech` with native components.
  Official platform docs list Windows x64 and named Linux x64/ARM64
  distributions (including Debian 11/12); exact Raspberry Pi OS image and
  audio driver compatibility remains unverified. Package size was not
  measured.

### Dependency footprint and free-tier summary

No provider packages were installed or downloaded for this phase. The current
project lock includes `websockets==17.4` only in the optional cloud-dashboard
extra, making raw Deepgram/AssemblyAI WebSocket adapters the lowest-dependency
future candidates. Google would add `google-cloud-speech` plus gRPC/auth
dependencies; Azure would add its native Speech SDK; their exact resolved
sizes were not measured and require a later explicit install approval. No
download-size estimate is invented. Free credits/free quotas are account and
date dependent; only AssemblyAI currently advertises a specific streaming
free-tier amount, subject to account eligibility. Always use the durable
application allowance regardless of provider free tier.

## Decision summary

**Primary candidate for offline protocol-mock work: Deepgram Flux STT (`flux-general-en`).** It is the most direct match to Olaf's proposed speculative behavior: its streaming protocol has partial/turn events, explicit `EagerEndOfTurn` and `TurnResumed` signals, configurable end-of-turn timing, and keyterm prompting for names such as “Olaf.” Its public English streaming rate is clear and has no minimum on the pricing page. If no turn-resume event occurs, Deepgram documents that eager and final transcripts match, which is useful for a strict draft-commit gate.

This is a fit recommendation, not a verified accuracy or latency winner. There are no side-by-side Olaf recordings or benchmark results for any candidate. The provider's advertised latency is not a guarantee for this machine/network. Before approval, Deepgram's Model Improvement Program must be opted out for the requests and the appropriate regional endpoint selected; the Python SDK's Raspberry Pi ARM64 support must be established. Flux does not currently list Malayalam. If Malayalam and supported Raspberry Pi ARM64 packaging are near-term requirements, **Azure stable Speech SDK** should be evaluated as the alternative; **Amazon Transcribe** is another documented en-IN/ml-IN streaming candidate.

The new recommendation does not alter Groq in the existing pipeline. Variant A remains available. No provider switch or new package is authorized by this assessment.

**Phase 9.7.0 outcome:** Deepgram Flux is selected only as the primary target
for later *mocked protocol-adapter work*. Azure stable Speech is the alternative
for an eventual language/platform evaluation. This choice is based on
documented fit under the weighted matrix below; it is not a final production
provider selection and is not authority for network integration.

## Provider capability matrix

“Not documented” means the reviewed official provider documentation did not establish the property; it does not imply the provider cannot do it. Streaming model and region availability can vary independently of broad product claims.

| Provider/model | Transport and interim/final semantics | Endpointing / cancellation | English India, Malayalam, names | Python / Windows / Pi ARM64 | Operational fit |
| --- | --- | --- | --- | --- | --- |
| **Groq `whisper-large-v3-turbo` (existing)** | Existing adapter is HTTPS multipart upload of a complete WAV; returns a final transcript. Official endpoint is `/openai/v1/audio/transcriptions`; no streaming interim transcript channel is documented. | No stream endpoint to stop. Existing isolated process can stop client-side work; this does not undo submission or establish provider billing cancellation. | Whisper model is multilingual and accepts a language parameter, but reviewed docs do not give a separately selectable Indian-English locale or a streaming keyterm mechanism. Prompt can guide the one-shot transcript; Olaf-specific effect has already varied in live use. Malayalam is not a guaranteed result for the present English-first app. | Current standard-library HTTP implementation works on existing Windows path; low additional runtime complexity. No native Python model. Cross-platform network code is simple. | Keep as current sequential STT; cannot power speculative LLM while speech is in progress. Official listed price is $0.04/audio hour, with 10-second minimum billing; file size/rate limits depend on tier. |
| **Deepgram Flux `flux-general-en`** | WebSocket `/v2/listen`; streaming turn events; partial transcript updates; explicit `EagerEndOfTurn`, `TurnResumed`, and `EndOfTurn`. `EagerEndOfTurn` is speculative evidence, not final authorization. Docs state eager transcript matches subsequent final when no turn resumes. | Native configurable `eot_threshold`, `eager_eot_threshold`, and `eot_timeout_ms`. `TurnResumed` signals cancellation of a draft. `CloseStream` ends the client stream. None implies that provider-side processing or billing is reversed. | English model is documented for English accents; no separate `en-IN` setting is promised for Flux English. Keyterm prompting supports Flux and can boost “Olaf.” Flux multilingual list does not include Malayalam. | Official Python SDK and examples are documented. Official end-to-end Raspberry Pi OS/ARM64 compatibility was not confirmed. Windows networking is standard WebSocket/TLS. Validate wheel/runtime and package size before approval. | **Best English-first speculative fit.** Current public English stream price is promo $0.0065/min (regular $0.0077/min); priced by audio second and no minimum per current pricing page. Published plan concurrency differs; PAYG currently lists 150 streaming STT connections, subject to account/region limits. $200 signup credits are advertised, but should not be treated as a project allowance or cost control. |
| **AssemblyAI STT-3.7-Realtime-Agent** | Secure WebSocket; transcript updates carry the evolving current turn; finalized words/utterances and `end_of_turn` semantics are provided. Replace the evolving transcript; do not append whole-transcript updates. Final turn is authoritative. | Voice-agent model has turn detection and explicit `Terminate`/SDK disconnect. Session charges accrue while WebSocket remains open, including periods without audio. Explicit termination is mandatory. | Published realtime language list includes English, Hindi, Marathi and Urdu but does not list Malayalam or a separate `en-IN` locale. Supports keyterms; actual Olaf-name improvement is unmeasured. | Python SDK and direct WebSocket documented; no formal ARM64 guarantee found in reviewed docs. Verify current SDK wheels on CPython 3.11 Windows and the target Pi image. | Purpose-built voice-agent realtime option. Pricing currently $0.45/hour of session time; general realtime STT is $0.30/hour. Vendor reports about 300 ms P50 results, not an SLA and not connection startup. Product page claims no fixed hard concurrency cap; enforce the account's actual rate/plan limits. |
| **Google Cloud Speech-to-Text (V1/V2)** | gRPC bidirectional streaming; interim and final recognition results. `stability` estimates whether a partial may change, not whether it is correct. `isFinal=true` finalizes a segment; V1 guarantees final results after the request stream is half-closed. | Stream can be half-closed/cancelled client-side. VAD/voice activity event semantics and maximum stream rules are API-version/model-specific; test the chosen recognizer. Client cancellation is not a billing refund guarantee. | Official supported-language lists include `en-IN` and `ml-IN`; verify the exact V1/V2 recognizer, model and streaming support matrix. Speech adaptation/model adaptation offers phrase hints for terms such as Olaf where supported. | Python client uses gRPC/generated clients. ARM64 wheel compatibility for the exact Pi OS/Python build was not verified here. Adds gRPC credential/project setup and more dependencies than current urllib transport. | V2 standard first tier currently lists $0.016/min; tiers, API version and region matter. Quotas are project-specific and adjustable. V1 has a documented 60-minute/month free allowance; do not assume it applies to V2 or this account. |
| **Azure Speech stable real-time STT** | Speech SDK/REST supports real-time recognition with intermediate `recognizing` updates and final `recognized` events. Interim values can be revised; docs do not define a single numeric stability score comparable to Google. | `stop_continuous_recognition`/async stop ends client recognition; `canceled` can indicate a direct stop or a transport/protocol failure. Silence segmentation and locale behavior need exact SDK/model configuration. | Language matrix lists `en-IN` and `ml-IN`. Phrase lists can improve recognition for supported locales; check the locale's phrase-list support specifically. | Python SDK docs support Windows x64 and specified Linux ARM64 distributions (including Debian 11/12). Pi OS exact release, CPython 3.11 wheel, system libraries, and audio stack still require validation. This has the clearest documented ARM64 path among the reviewed candidates. | Stronger future Malayalam and Pi-platform candidate. Region, SKU/F0/S0 quotas and pricing vary; get exact account terms. The new MAI-Transcribe-2-Streaming API is public preview without SLA and not recommended for production; do not base the release path on it. |
| **Amazon Transcribe Streaming** (additional candidate) | Bidirectional HTTP/2 or WebSocket streaming; partial `IsPartial=true` results; optional partial-result stabilization exposes per-item `Stable` flags; segment becomes final with `IsPartial=false`. | Stream sends end event/empty audio event per protocol. Docs reviewed establish stream termination but do not establish model-native turn prediction like Flux. Concurrent-stream quotas are regional/account-level; one stream per HTTP/2 session. | AWS language matrix lists `en-IN` and `ml-IN` for streaming, with asterisked models/languages subject to regional restrictions. Custom vocabulary is available only where the feature/language matrix allows; verify Olaf support in selected region. | AWS documents a Python Streaming SDK. Exact compatibility with the project's CPython 3.11 Windows and Raspberry Pi OS ARM64 image has not been validated; SDK/signing/event-stream stack adds integration complexity. | Current pricing page advertises 60 free minutes/month for the first 12 months and lists US-region streaming at about $0.01/min, billed per second; rates vary by region. AWS docs say streaming content may be temporarily stored for service improvement and deletion may require contacting support, so retention controls need careful review. |

### Evidence and interpretation

- **Connection startup latency:** none of the reviewed providers publishes a guaranteed end-to-end connection-startup time for Olaf's Windows network. AssemblyAI publishes approximately 300 ms P50 transcript results, and Deepgram Flux publishes approximately 260 ms end-of-turn detection; these are different metrics and vendor-reported, not measured on Olaf. Measure DNS/TLS/WebSocket or gRPC establishment, first audio write, first interim, and final event separately.
- **Recognition reliability:** there is no controlled same-microphone comparison on Olaf. The existing Groq path has a known proper-name recognition issue (“Olaf” was misrecognized); streaming support alone does not prove higher accuracy. Evaluate realistic Indian-English accents, distance/noise, proper names, and full transcriptions on identical consented speech samples under a separately approved bounded test.
- **VAD:** cloud endpointing and speech events reduce the need for the project’s unreliable local energy detector in an automatic-cloud mode. They do not replace the capture device lifecycle or speaker echo suppression. Manual capture remains primary and may use explicit push-to-talk boundaries.
- **Pricing:** prices below are public snapshots as of this assessment date and can change. They exclude LLM/TTS, taxes, currency conversion, free-credit eligibility, account-specific discounts, concurrent sessions, and data-region effects. No pricing is an approved allowance.

## Approximate STT cost scenarios

For comparison only, model an active 15-second single-channel visitor turn. These are arithmetic estimates from public list prices, not quotations, account balances, or total conversation cost.

| Candidate | Approximate STT charge for 15 audio/session seconds | Notes |
| --- | ---: | --- |
| Groq one-shot `whisper-large-v3-turbo` | **$0.000167** at $0.04/hour, if 15 seconds is billable. For an audio request under 10 seconds the documented minimum makes it about **$0.000111**. | Does not support interim transcripts in the reviewed endpoint; upload still occurs after capture. |
| Deepgram Flux English | **$0.001625** at current $0.0065/min promo; about **$0.001925** at $0.0077/min regular list. | Per processed audio second, no minimum on current pricing page. Streaming session may include silence if audio is sent. Promo can expire. |
| AssemblyAI Realtime-Agent | **$0.001875** for a 15-second open session at $0.45/hour. | Billed on total WebSocket session duration; a 60-second open session is approximately $0.0075 even if much of it contains silence. |
| Google Cloud STT V2 standard | **$0.004** at $0.016/min first tier. | Verify exact region/model/tier. Free allowance mentioned in V1 docs must not be transferred to V2 without confirmation. |
| Azure Speech | **Not estimated.** | SKU/region and account pricing are required. |
| Amazon Transcribe | **About $0.0025** at the current US example of $0.01/min. | Region-specific pricing; free tier may apply to eligible accounts during the first 12 months. |

Speculation can cost more than these one-pass STT comparisons. With one speculative draft maximum, a hit usually consumes one STT stream + one LLM request + one TTS request. A miss still consumes all three speculative reservations, then can incur one additional final LLM and TTS call. At the miss extreme this is two LLM and two TTS attempts for one visitor turn. Because the present application uses distinct Groq LLM and Fish TTS providers, reserve worst-case approved allowances before enabling speculation. Never refund failed/discarded attempts.

## Privacy, retention and operator consent

Cloud audio and any interim transcript are visitor data. A local no-persistence policy does not prevent the provider from processing, logging, or retaining data under its provider/account settings.

| Provider | Documented provider-side behavior / controls reviewed |
| --- | --- |
| Groq | Inference input/output is not retained by default, but reliability/abuse monitoring may retain customer data for up to 30 days unless Zero Data Retention is enabled. Usage metadata is retained. ZDR is available in Data Controls. |
| Deepgram | Model Improvement Program participation is default. `mip_opt_out=true` provides zero retention of audio/text/transcripts after response, while request metadata/usage logs remain. Regional endpoints plus opt-out are needed for processing/residency requirements. Olaf must not assume opt-out is active. |
| AssemblyAI | Streaming zero retention of audio/transcripts is offered when opted out of model training; the provider documents that this requires a paid plan. Operational metadata remains. Ensure setting is applied before any session. |
| Google | Streaming/synchronous requests are processed in memory and customer audio/transcripts are not stored by default; data logging is opt-in. Processing is global by default, with documented multi-region options rather than arbitrary single-region selection. |
| Azure | Real-time audio is processed in server memory and not stored at rest per Speech privacy docs. SDK logging can be enabled locally; keep it disabled unless reviewed. |
| AWS | AWS docs state streamed content may be temporarily stored to improve analysis models and direct deletion requests to support. A clear request-level opt-out was not established in this review; this is a privacy blocker until the exact selected service terms and data controls are confirmed. |

Public provider privacy pages are summaries, not legal advice or guarantees for every SKU/contract. Before deploying to public visitors, provide clear notice/consent for cloud audio and verify regional routing, account data controls, provider retention settings, contractual terms, and event privacy requirements. No actual visitor audio should be sent during offline phases.

## Recommendation by priority

1. **Keep Groq one-shot STT for Variant A and manual capture** until there is a separately approved provider change. Preserve the current feature path and safety controls.
2. **For an English-first Variant B/C prototype, select Deepgram Flux as the recommended candidate for operator review.** Its built-in eager/final/resumed event model and keyterms make it the most direct fit for Olaf's intended speculative control. Use `flux-general-en`, explicit conservative EOT parameters tuned only in offline/mock trials, exact final matching, and account-level opt-out/regional settings before any live authorization. Keep costs/session duration under explicit ledger limits.
3. **Do not pick Deepgram Flux if Malayalam is a hard requirement for this release.** Its documented multilingual list does not include Malayalam. Evaluate Azure stable Speech or Amazon Transcribe in the target region instead; both document Malayalam streaming. Azure has the best documented Python ARM64 platform path, while AWS has attractive sample pricing but more protocol/account/privacy complexity.
4. **AssemblyAI is a close alternate** if its paid-plan model-training opt-out and session-duration billing are acceptable. It has an explicit final utterance event and voice-agent turn detection, but the reviewed realtime language list omits Malayalam and lacks an `en-IN` locale label.
5. **Google is a capable fallback candidate** where the project already operates Google Cloud, needs `en-IN`/`ml-IN`, or prefers Google’s explicit stability metric; it adds gRPC and project IAM/quota setup.

No provider's reliability for Olaf is verified yet. We recommend a mock-protocol comparison first, then a separate small live STT-only test after the historical incident is resolved and fresh budget approval is granted. Do not send live visitor audio during the architecture checkpoint.

## Proposed acceptance gates for provider pilot

- Same-device/same-room, operator-consented set of short, long, paused, proper-name (“Olaf”), and background-noise utterances; evaluate English and the chosen target accents. Malayalam is a later separate test unless the selected language matrix supports it.
- Report full-text accuracy/WER, proper-name success, false endpoint rate, premature endpoint rate, and finalization delay. Interim display quality is not final transcription accuracy.
- Measure cold connection setup, first audio submission, first partial, stable/final segment, endpoint event, explicit stream close, and client cancellation separately with monotonic timestamps.
- Verify no disconnect/reconnect loop, no automatic retry, no idle session, fixed max session duration, one capture/one final event, dropped-frame rejection, and turn/session generation checks.
- Confirm privacy setting and region in sanitized account metadata before sending audio; no raw audio/transcript in local logs or ledger.
- Use durable session-time/request allowances reserved before network connection. Treat all failures/cancellations as consumed. Report provider account billing separately from application allowance units.
- Complete offline loopback protocol tests and Windows shutdown/restart tests first. Validate Python package lock, install size, CPython 3.11, Windows 11, and the exact Pi ARM64 OS without changing the production environment.

## Phase 9.7.3 mocked protocol result

The isolated `DeepgramFluxAdapter` maps official v2 `Connected` and `TurnInfo`
event fixtures to the shared transcript contract. It handles `StartOfTurn`,
`Update`, `EagerEndOfTurn`, `TurnResumed`, `EndOfTurn`, fatal `Error`, warning
metadata, malformed/unknown messages, duplicate sequence IDs, stale provider
turn indexes, and connection close/error outcomes. It retains no provider
message or transcript in diagnostics. It is not a live provider selection and
is not wired into production.

The fixture config uses `wss://api.deepgram.com/v2/listen`,
`model=flux-general-en`, `encoding=linear16`, `sample_rate=16000`, documented
`Authorization: Token ...`, and a plain `keyterm=Olaf`. The adapter contains
no real WebSocket transport. Flux `/v2/listen` uses WebSocket ping frames for
connection keepalive; the `KeepAlive` JSON message documented for Nova `/v1`
must not be sent to Flux. `CloseStream` and local cancellation are connection
lifecycle controls, not guarantees that provider-side processing/billing
stops. See the official [Flux protocol reference](https://developers.deepgram.com/reference/speech-to-text/listen-flux),
[Flux quickstart](https://developers.deepgram.com/docs/flux/quickstart),
[connection keepalive note](https://developers.deepgram.com/docs/audio-keep-alive),
and [keyterm guide](https://developers.deepgram.com/docs/keyterm).

The synthetic frame buffer preserves ordered PCM16 data, coalesces toward the
documented 80 ms/2,560-byte chunk size, and rejects overflow rather than
dropping frames. This does not verify device capture, actual network
backpressure, WebSocket cancellation, costs, latency, or Raspberry Pi ARM64
runtime compatibility. Current `websockets==17.4` is already locked in the
optional dashboard extra; no dependency was added. The official Deepgram SDK
is not locked or required for this prototype.

## Official documentation reviewed

**Groq:** [Speech-to-text endpoint, models, pricing and file constraints](https://console.groq.com/docs/speech-to-text), [API reference](https://console.groq.com/docs/api-reference), [data retention and ZDR](https://console.groq.com/docs/your-data).

**Deepgram:** [Flux quickstart](https://developers.deepgram.com/docs/flux/quickstart), [Flux EOT/eager-EOT configuration](https://developers.deepgram.com/docs/flux/configuration), [Flux API](https://developers.deepgram.com/reference/speech-to-text/listen-flux), [keyterm prompting](https://developers.deepgram.com/docs/keyterm), [language/model matrix](https://developers.deepgram.com/docs/models-languages-overview), [pricing](https://deepgram.com/pricing), [data retention/MIP opt-out](https://developers.deepgram.com/trust-security/your-data), [Python and streaming feature overview](https://developers.deepgram.com/docs/stt-streaming-feature-overview).

**AssemblyAI:** [Realtime STT product and supported languages](https://www.assemblyai.com/products/streaming-speech-to-text), [streaming message sequence](https://www.assemblyai.com/docs/streaming/message-sequence), [Python streaming tutorial](https://www.assemblyai.com/blog/real-time-transcription-python), [pricing](https://www.assemblyai.com/pricing), [stream retention FAQ](https://support.assemblyai.com/articles/2240096256-does-assemblyai-offer-zero-data-retention).

**Google:** [V1 streaming request/result semantics](https://docs.cloud.google.com/speech-to-text/docs/v1/speech-to-text-requests), [supported languages](https://docs.cloud.google.com/speech-to-text/docs/speech-to-text-supported-languages), [quotas](https://docs.cloud.google.com/speech-to-text/docs/v1/quotas), [pricing](https://cloud.google.com/speech-to-text/pricing), [data usage](https://docs.cloud.google.com/speech-to-text/docs/v1/data-usage-faq).

**Azure:** [STT real-time capabilities](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-to-text), [Python/platform support](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/quickstarts/setup-platform), [language/phrase-list support](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/language-support), [quotas](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-services-quotas-and-limits), [STT privacy](https://learn.microsoft.com/en-us/legal/cognitive-services/speech-service/speech-to-text/data-privacy-security).

**Amazon Transcribe:** [bidirectional streaming operation](https://docs.aws.amazon.com/transcribe/latest/APIReference/API_streaming_StartStreamTranscription.html), [partial result stability](https://docs.aws.amazon.com/transcribe/latest/dg/streaming-partial-results.html), [supported languages/features](https://docs.aws.amazon.com/transcribe/latest/dg/supported-languages.html), [pricing](https://aws.amazon.com/transcribe/pricing/), [streaming setup](https://docs.aws.amazon.com/transcribe/latest/dg/streaming-setting-up.html), [input/retention notes](https://docs.aws.amazon.com/transcribe/latest/dg/how-input.html).

**Phase 9.7 protocol details checked 2026-12-17:** Deepgram [Flux quickstart/audio formats](https://developers.deepgram.com/docs/flux/quickstart), [EOT and eager event semantics](https://developers.deepgram.com/docs/flux/configuration), [authentication](https://developers.deepgram.com/guides/fundamentals/authenticating), [keyterms](https://developers.deepgram.com/docs/keyterm), [pricing](https://deepgram.com/pricing); AssemblyAI [v3 message sequence](https://www.assemblyai.com/docs/streaming/message-sequence), [current STT-3.7 model and published rates](https://www.assemblyai.com/blog/introducing-assemblyai-stt-3-7), [pricing/free-tier page](https://www.assemblyai.com/pricing), [session billing](https://support.assemblyai.com/articles/3853403741-how-does-pricing-work); Google [V2 streaming](https://docs.cloud.google.com/speech-to-text/docs/streaming-recognize), [Chirp 3 model/API methods](https://docs.cloud.google.com/speech-to-text/docs/models/chirp-3), [V2 locale/model/location matrix](https://docs.cloud.google.com/speech-to-text/docs/speech-to-text-supported-languages), [V2 pricing](https://cloud.google.com/speech-to-text/pricing); Azure [Python continuous recognition/events](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/how-to-recognize-speech), [language support](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/language-support), [tier quotas](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-services-quotas-and-limits), [Python Windows/Linux ARM64 platforms](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/quickstarts/setup-platform), and [real-time STT data handling](https://learn.microsoft.com/en-us/legal/cognitive-services/speech-service/speech-to-text/data-privacy-security).

For term limits and free-tier controls, see Deepgram [rate limits](https://developers.deepgram.com/reference/api-rate-limits); AssemblyAI [streaming keyterms](https://www.assemblyai.com/pricing), [free-account limits](https://support.assemblyai.com/articles/5370767329-can-i-sign-up-for-free), and [stream concurrency](https://www.assemblyai.com/pricing); Google [Chirp 3 adaptation limits](https://docs.cloud.google.com/speech-to-text/docs/adaptation-model); Azure [phrase-list limits](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/improve-accuracy-phrase-list) and [F0 five-hour pricing entitlement](https://azure.microsoft.com/en-in/pricing/details/speech/).

## Unresolved questions

- Can Deepgram MIP opt-out and an India regional endpoint be enabled for the intended account/plan, and do the applicable terms meet event/privacy requirements?
- Does Deepgram Flux keyterm prompting materially improve “Olaf” without increasing false positives on the Realtek/Airdopes capture conditions?
- Can the official Deepgram Python client or a minimal WebSocket transport run on the target Raspberry Pi OS ARM64 with an acceptable frozen dependency footprint?
- Is maintaining a streaming STT socket only during active listening practical, or will connection cold-start consume the expected latency savings?
- Are Variant B gains sufficient, avoiding speculation's extra LLM/TTS spend and safety surface?
- What miss/waste percentage and maximum extra requests will the operator accept for Variant C?
- Does the unresolved Phase 9.6.3.1 incident need a separately approved forensic task before any new live provider traffic? **Current decision: yes; keep live disabled.**

## Sources

Provider behavior and prices were checked against the linked official docs on 2026-12-17. Values are point-in-time public documentation, not binding account quotes. This document makes no live request and does not determine operator billing, legal compliance, or regional availability.
