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

## Phase 2 — Audio and speech input (not started)

**Scope:** microphone discovery/selection, SoundDevice capture, Silero VAD, and Faster Whisper multilingual CPU INT8 transcription.

**Acceptance criteria:** sustained capture without unbounded buffering; configurable device and thresholds; transcripts include language/confidence metadata; graceful handling of silence and device loss.

## Phase 3 — Local conversation (not started)

**Scope:** Ollama client for local Qwen 2.5 3B with bounded context and Santa response policy.

**Acceptance criteria:** no external network dependency; bounded latency/context; handles unavailable Ollama and malformed responses cleanly.

## Phase 4 — Robotics integration (not started)

**Scope:** ESP32 serial protocol adapter, head tracking, and mouth-motion synchronization.

**Acceptance criteria:** versioned and bounded serial messages, safe idle/timeout state, calibrated motion limits, and speech timing mapped to motion without blocking dialogue/audio.

## Architecture and module boundaries

```text
src/santa/
  audio/                 SoundDevice input/output adapters
  vad/                   Silero adapter and speech segmentation
  asr/                   Faster Whisper adapter
  dialogue/              Ollama client, prompts, turn policy
  tts/                   engine contract, Kokoro adapter, CLI
  robotics/              future PySerial/ESP32 protocol and motion
```

The application coordinates interfaces only. ASR, dialogue, TTS, audio, and robotics adapters own their respective external APIs. Conversation policy remains independent from device/model libraries. Model artifacts live outside source control. CPU is the default inference target; GPU support is deferred until measured latency shows a clear need and the required software is confirmed compatible.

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
- `am_santa` at 1.0x is the provisional recommendation; user listening is required before making the final voice/speed choice.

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
