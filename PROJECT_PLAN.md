# Project plan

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

**Deployment decision:** the existing laptop is the AI processing unit. Planned physical components are a receiver-based 2.4 GHz wireless microphone, Bluetooth speaker, ESP32 over local Wi-Fi, head and jaw servos, and independent hardware power. The Phase 4 voice pipeline now supports configurable input/output devices and input sample-rate conversion; Bluetooth latency calibration, robust reconnection testing, and robotics remain future work. English remains the priority and Malayalam is deferred.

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

**Acceptance criteria:** continuous half-duplex operation with one utterance processed at a time; no microphone capture while Santa is speaking; bounded in-memory audio only; models exit before the next large-model stage; selected input/output devices; session reset; recovery from transient device/model errors; graceful shutdown; per-stage timing/resource reporting; deterministic automated tests; real prerecorded end-to-end inference and speaker playback. Live microphone/speaker acceptance requires the user's manual test and must be reported separately.

**Implementation/verification (2026-12-03):** `santa.voice` contains the explicit state machine, one-turn conversation coordinator, and sequential process-isolated VAD/capture, ASR, and TTS playback workers; `scripts/santa_voice.py` is the user CLI. Qwen runs locally with `keep_alive=0`. User audio remains in memory. Device IDs and recognition language are configurable; input audio is resampled by the existing adapter; speech output includes a quiet tail before capture restarts. `/reset`, `/quit`, Ctrl+C, bounded recovery, per-stage timings, sampled available RAM/VRAM, worker working-set peaks, and the 2.5 GiB runtime monitor are implemented. The Kokoro stage preflight remains at least 4.0 GiB. The standard-library ElevenLabs streaming adapter supports bounded timeouts, categorized failures, a circuit breaker, streamed playback and WAV output; safe `.env` loading, config preflight, a persistent TTS budget shared by sample and conversation paths, bounded sample testing, and hybrid provider tests were added without dependencies or model downloads. The live pipeline now runs the read-only subscription/overage, quota, model, and voice preflight before its first remote synthesis and reserves budget before every remote request.

**Final live TTS verification:** The user reported the old ElevenLabs library voice failed with HTTP 402 `paid_plan_required` on the Free plan. The replacement custom Voice Design voice `CivwhXfyLTl6dlBy5smk` generated and played successfully with `eleven_flash_v2_5`. User-measured results: time to first audio 3.652 s, synthesis 5.423 s, audio 1.718 s, playback 1.970 s, wall 5.627 s, peak process RAM 44 MiB, and about 2.02 GiB available system RAM. This was a standalone TTS check, not a full conversation or a direct speed comparison with Kokoro.

**Budget and pipeline status:** The cumulative approved test budget is 5 requests / 500 characters. The prior failed request used 1 / 39 and the successful custom-voice test used 1 / 39, leaving **3 requests / 422 characters**. The persistent `.cache/elevenlabs_test_budget.json` ledger reports 2 / 78 and is shared with the conversation engine; requests are reserved before remote I/O and billing failures are never retried. The conversation performs the read-only account/overage, quota, model, and voice checks before its first remote synthesis. The user's latest available RAM report is about 2.02 GiB, below the 3.5 GiB Qwen start check and 4.0 GiB Kokoro fallback preflight. No full pipeline or Kokoro fallback was started at that memory level. The next full hybrid test requires at least 4.0 GiB available so fallback remains viable.

The live pipeline reports VAD endpoint delay, ASR inference, Qwen first-token and response latency, TTS first-audio delay, playback-start callback and estimated speech-end-to-speaking latency, provider/fallback, process/system RAM, and sampled NVIDIA VRAM. The output callback is recorded after the first audio chunk is written to the output stream; end-to-end speech latency combines VAD endpoint delay with turn processing through that callback. Automated tests verify half-duplex sequencing, bounded worker queues, session reset/privacy safeguards, graceful recovery/shutdown, persistent shared budget, fail-closed billing errors, and no retry. Latest regression suite: **83 tests passed**. The user still needs to manually test the full microphone → VAD → STT → Qwen → ElevenLabs → speaker conversation and, at safe RAM, actual Kokoro fallback. No dependencies or model assets were added/downloaded. Phase 5 and hardware integration remain unstarted.

**Future robotics scope:** ESP32 protocol adapter, head tracking, and mouth-motion synchronization; use versioned and bounded local-Wi-Fi messages, safe idle/timeout states, calibrated motion limits, and speech timing mapped to motion without blocking dialogue/audio. Not implemented in Phase 4.

## Architecture and module boundaries

```text
src/santa/
  audio/                 SoundDevice input/output adapters
  vad/                   Silero adapter and speech segmentation
  asr/                   Faster Whisper contract, adapter and CLI
  dialogue/              Ollama client, prompts, turn policy
  tts/                   engine contract, Kokoro adapter, CLI
  voice/                 half-duplex coordinator, lifecycle workers, voice CLI
  robotics/              future PySerial/ESP32 protocol and motion
```

The application coordinates interfaces only. ASR, dialogue, TTS, audio, and robotics adapters own their respective external APIs. Conversation policy remains independent from device/model libraries. Model artifacts live outside source control. CPU is the default inference target; GPU support is deferred until measured latency shows a clear need and the required software is confirmed compatible.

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
- Suggested dependency baseline for a later reviewed installation: `kokoro>=0.9.4`, `faster-whisper==1.2.1`, `sounddevice==0.5.2`, Silero VAD with the `onnx-cpu` extra, `numpy` as constrained by Silero/ONNX Runtime, and `pyserial==3.5` only when the robotics adapter is implemented. Python metadata and Windows wheels were found for Python 3 / CPython 3.11 for the core packages. Resolve/pin the complete graph with uv before installation; these are compatibility candidates, not an installed lock.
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
