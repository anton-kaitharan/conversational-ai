# Conversational Santa

Offline-first conversational animatronic Santa Claus. The system is planned to capture visitor speech, detect speech activity, transcribe locally, generate a contextual response locally, synthesize Santa's voice, and later coordinate head and mouth motion through an ESP32.

## Current stage

Phase 1 implements local Kokoro TTS. Phase 0 setup is complete. Speech recognition, conversation generation, and robotics remain unimplemented. See [PROJECT_PLAN.md](PROJECT_PLAN.md) for boundaries and acceptance criteria.

## Environment

- Windows 11; CPython 3.11; `uv` project management.
- Local model targets: Faster Whisper Base multilingual on CPU INT8, Kokoro-82M `am_santa`, Ollama Qwen 2.5 3B, and Silero VAD ONNX CPU.
- See `.env.example` for proposed project-local paths. Copy it to `.env` only when needed; `.env` is ignored by Git.

## TTS dependencies and model cache

The Kokoro runtime is isolated as the `tts` extra. It includes Kokoro, SoundFile for WAV output, and SoundDevice for playback, plus their required transitive dependencies. Install only after reviewing the estimated sizes below:

```powershell
uv sync --extra tts --locked
```

uv cache and the virtual environment stay on the E: workspace drive. By default, Kokoro's Hugging Face cache is `<workspace>/.models/huggingface`; `HF_HOME` can override it. Model files are fetched on first use, so complete the model download approval checkpoint before running the CLI.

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

### Download estimate before approval

- Windows CPython 3.11 TTS dependency set: approximately **233 MB compressed across 97 package artifacts**, based on the resolved `uv.lock` and matching wheel sizes; installed size and temporary cache will be larger. Kokoro's transitive requirements include PyTorch and English text/phoneme processing libraries. Linux-only CUDA dependencies in the universal lock are excluded from the Windows install plan.
- Kokoro model assets required by the requested voices: approximately **329 MB** (327 MB model checkpoint, about 523 kB per voice for three voice packs, and a small config). The full repository is about 363 MB, but all voice files are not downloaded because the adapter requests only the selected voices.
- Approximate combined download: **562 MB**, plus temporary/cache/install overhead. The 9 generated comparison WAVs will need additional space, typically a few MB depending on the generated durations.

No runtime dependencies or model assets have been downloaded yet. The lock resolves the TTS group but is not an installation.

## Diagnostics

Run the read-only environment inventory with the project interpreter:

```powershell
uv run --no-sync python scripts/diagnose.py
```

The script uses the Python standard library and reports Python, OS, memory, logical-drive free space, executable availability, GPU visibility, optional Python packages, and Windows audio devices. It enumerates PortAudio endpoints if SoundDevice is already installed. It does not record audio, download files, or change system settings.

## Planned modules

`src/santa/` contains the TTS engine contract and Kokoro adapter. Future modules will add audio input, VAD, ASR, dialogue, and the robotics serial adapter behind separate interfaces.
