# Hands-Free Olaf: Current Scope and Wake-Word Assessment

## Current implementation boundary

The dashboard has an automatic **mock-only** session mode. The operator can
activate once, simulate `Hi Olaf` or `Hey Olaf`, and the controller runs ten
scripted synthetic turns through the existing accounted loopback Flux,
speculative coordinator, fake Groq/Fish transports, safety validator, and
commit gate. Mock turns require no recording buttons. After the configured
inactivity interval (30 seconds by default), in-memory history and the visitor
turn count are cleared and the session returns to `WAITING_FOR_WAKE_WORD`.
Stop invalidates the generation and closes the owned session resources.

The capture owner reads microphone frames, retains a bounded wake pre-roll,
detects speech onset locally, and streams 16 kHz PCM to the loopback fixture.
The fixture uses the existing energy endpoint detector to emit EOT without
`ForceEndTurn`. Only authoritative EOT can commit playback. Frame loss or a
stale generation rejects the turn before commitment. Input is suppressed during
processing and playback, queued audio is discarded, and cooldown precedes the
next listening period.

Wake recognition and provider transcripts remain simulated. The wake event is
an explicit local control action, and no audio is analyzed for the phrase.
The default test source is a paced synthetic microphone. A separate explicit
physical-mock launcher can use the selected microphone and cached WAV playback
with the same capture lifecycle, but its transcripts and EOT still come from
the loopback fixture. Real physical hands-free acceptance has not been run.
Automatic mode is rejected unless a mock wake driver and the experimental
mock streaming path are explicitly injected. Live providers remain disabled.

```mermaid
flowchart LR
  A[Activate once] --> B[WAITING_FOR_WAKE_WORD]
  B -->|mock-only simulated wake| C[LISTENING]
  C --> D[Bounded capture and local speech onset]
  D --> E[Accounted loopback Flux]
  E --> F[Speculative coordinator]
  F --> G[Fake Groq + safety validation]
  G --> H[Fake Fish audio]
  H --> I[Authoritative commitment]
  I --> J[Playback interface and cooldown]
  J -->|cooldown| C
  C -->|30 s idle| K[Clear visitor memory]
  K --> B
  A -->|Stop| L[STOPPED / release resources]
```

No user utterance, audio, transcript, generated response, or wake phrase is
written to disk by this fixture. Only bounded operational events and mock
allowance accounting exist for the lifetime of the disposable runtime.

## Wake-word options

| Option | Custom “Hi/Hey Olaf” | Platform and resource evidence | Privacy/cost | Assessment |
| --- | --- | --- | --- | --- |
| Picovoice Porcupine | Custom phrase models are supported via its Console and a platform-specific `.ppn`. | Official Python quick start lists Windows x86_64/arm64, Raspberry Pi Zero/3/4/5, Python 3.9+, and an explicit `delete()` lifecycle. Vendor FAQ reports about 1 MB model memory and under 4% of one Raspberry Pi 3 core for a standard trim; this is a vendor figure, not measured on this laptop. | Local audio inference, but SDK use requires a Picovoice account/AccessKey. Public-event/commercial terms, account connectivity behavior, pricing, and model/package sizes must be checked for the chosen license before adoption. | Best next candidate if its account/terms fit. Verify custom phrase quality with the Realtek mic and actual event noise before selecting it. |
| openWakeWord | Supports supplied/custom wake models, but the exact `Hi Olaf`/`Hey Olaf` model availability and quality must be validated. | Windows uses ONNX Runtime; upstream documents 16 kHz PCM16 and 80 ms frame multiples. Raspberry Pi ARM64 needs a project-specific wheel/runtime test. | Upstream code is Apache-2.0, while included pretrained models are CC BY-NC-SA 4.0. That model license is unsuitable for a public/commercial deployment unless an appropriate model/license is independently supplied. Optional included VAD adds a neural model and is outside the current approval. | Not selected for release because of pretrained-model licensing and unverified ARM64/resource fit. |
| Cloud transcript trigger (e.g. continuous Flux) | A transcript can be compared with wake phrases; not a local wake detector. | Reuses a WebSocket streaming STT interface, but cloud session and EOT semantics are not equivalent to a local wake engine. | Sends idle room audio to a provider continuously, adding privacy exposure, billable connection/audio time, network dependency, and false-trigger risk before a visitor has opted into a conversation. | Not recommended for wake detection. Keep cloud transcription after local wake only. |

The existing runtime's CPU/RAM, capture-device, custom phrase accuracy, actual
false-accept/false-reject rates, public-event licensing, and Raspberry Pi
ARM64 support remain unmeasured. No wake package, model, account, or model
training request was installed or created for this work. Wake-word benchmarks
reported by vendors or upstream projects are not Olaf acceptance evidence.

## Required production lifecycle

Before a real automatic mode can be enabled, inject a supported local detector
behind `WakeWordDetector` and feed it the selected microphone's local frames
while the server is in wake mode. On detection, preserve pre-roll so the wake
phrase and immediate question are not truncated, then stream audio through the
accounted Flux session. Continue using Flux `EagerEndOfTurn`, `TurnResumed`,
and authoritative `EndOfTurn` through the existing speculative coordinator.
Only committed audio may reach playback. Suppress/discard microphone frames
during acknowledgement/playback and cooldown, then resume wake detection or
conversation capture according to the lifecycle state. A 30-second idle
conversation timeout clears session history and returns to local wake mode.

The live controller/provider route is intentionally not activated by this
mock fixture. Before production use, implement and test the real local wake
adapter, verify continuous frame ownership/backpressure and wake-frame pre-roll
on physical devices, and connect the authorized live streaming session boundary. Keep
manual capture as a diagnostic fallback. No real wake accuracy or real
endpoint timing is claimed here.

## Official references

- [Porcupine Python quick start](https://picovoice.ai/docs/quick-start/porcupine-python/)
- [Porcupine FAQ and vendor resource/platform figures](https://picovoice.ai/docs/faq/porcupine/)
- [openWakeWord upstream repository, platform guidance and model licensing](https://github.com/dscripka/openWakeWord)
- [Deepgram Flux feature overview](https://developers.deepgram.com/docs/flux/feature-overview)
- [Deepgram Flux EOT configuration](https://developers.deepgram.com/docs/flux/configuration)
