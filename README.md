# Conversational Santa

Offline-first conversational animatronic Santa Claus. The system is planned to capture visitor speech, detect speech activity, transcribe locally, generate a contextual response locally, synthesize Santa's voice, and later coordinate head and mouth motion through an ESP32.

## Current stage

Phase 1 implements local Kokoro TTS. Phase 0 setup is complete. Speech recognition, conversation generation, and robotics remain unimplemented. See [PROJECT_PLAN.md](PROJECT_PLAN.md) for boundaries and acceptance criteria.

## Environment

- Windows 11; CPython 3.11; `uv` project management.
- Local model targets: Faster Whisper Base multilingual on CPU INT8, Kokoro-82M `am_santa`, Ollama Qwen 2.5 3B, and Silero VAD ONNX CPU.
- See `.env.example` for proposed project-local paths. Copy it to `.env` only when needed; `.env` is ignored by Git.

## TTS dependencies and model cache

The Kokoro runtime is isolated as the `tts` extra. The approved dependencies are installed from the checked-in lock file:

```powershell
uv sync --extra tts --locked
```

The virtual environment, uv cache, temporary directory, and Hugging Face cache are on E:. Kokoro files are under `<workspace>/.models/huggingface` (override with `HF_HOME`). Only the Kokoro checkpoint, config, and the three selected voice packs are present in the snapshot. The runtime works offline after these assets are cached.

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

### Phase 1 results

- Approved install: 97 package artifacts, about **233 MB downloaded**; CPU-only PyTorch (`2.15.0+cpu`), Kokoro `0.9.4`, SoundDevice `0.5.2`, SoundFile `0.13.1`. No CUDA runtime was installed.
- Approved model download: only `kokoro-v1_0.pth` (327.21 MB), `config.json`, and voice packs `am_santa.pt`, `am_michael.pt`, `bm_george.pt` (about 0.52 MB each), in `.models/huggingface`. No other model or spaCy language model was downloaded.
- All nine voice/speed WAVs are in `artifacts/voice_comparison/`; `comparison_report.json` records the measured metrics. Listen to each WAV and choose the final voice:

| Voice | 0.85x | 1.0x | 1.15x |
|---|---|---|---|
| `am_santa` | [Listen](artifacts/voice_comparison/am_santa_speed_0.85.wav) | [Listen](artifacts/voice_comparison/am_santa_speed_1.wav) | [Listen](artifacts/voice_comparison/am_santa_speed_1.15.wav) |
| `am_michael` | [Listen](artifacts/voice_comparison/am_michael_speed_0.85.wav) | [Listen](artifacts/voice_comparison/am_michael_speed_1.wav) | [Listen](artifacts/voice_comparison/am_michael_speed_1.15.wav) |
| `bm_george` | [Listen](artifacts/voice_comparison/bm_george_speed_0.85.wav) | [Listen](artifacts/voice_comparison/bm_george_speed_1.wav) | [Listen](artifacts/voice_comparison/bm_george_speed_1.15.wav) |

- Provisional recommendation: `am_santa` at **1.0x**. It is the requested Santa voice and had its best real-time factor among its three tested speeds (1.137). Final choice awaits your listening preference.
- CPU synthesis for the sample took 7.87–11.34 seconds for 6.63–10.40 seconds of generated speech (RTF 1.076–1.231; lower is faster). Model/pipeline setup took 5.88 seconds for American English and 7.59 seconds after adding the British English pipeline. In the comparison process, post-synthesis working set ranged about 1,022–1,240 MiB; observed process peak was 1,272 MiB. A separate playback run measured 5.62 s setup, 10.41 s synthesis, 7.35 s audio, RTF 1.416, 741 MiB working set afterward, and 1,248 MiB peak. Performance is CPU-bound and not yet real-time.
- Speaker playback succeeded through Windows SoundDevice/PortAudio device **6, Speakers (Realtek(R) Audio), MME**. The WASAPI endpoint 16 rejects Kokoro's 24 kHz stream rate; use the MME device or select another endpoint accepting 24 kHz. Numeric CLI IDs are parsed as IDs.
- Misaki's default English POS-model path attempts a separate `en_core_web_sm` download when absent. To honor the approved model set and remain offline, the adapter uses a small rule-based POS fallback with Misaki's lexicon and eSpeak fallback instead; this avoids that extra model download.
- Verification: 6 unit tests passed; `uv lock --check` and Python byte compilation passed. Real inference and speaker playback were performed on Windows.

### Download estimate before approval

- Windows CPython 3.11 TTS dependency set: approximately **233 MB compressed across 97 package artifacts**, based on the resolved `uv.lock` and matching wheel sizes; installed size and temporary cache will be larger. Kokoro's transitive requirements include PyTorch and English text/phoneme processing libraries. Linux-only CUDA dependencies in the universal lock are excluded from the Windows install plan.
- Kokoro model assets required by the requested voices: approximately **329 MB** (327 MB model checkpoint, about 523 kB per voice for three voice packs, and a small config). The full repository is about 363 MB, but all voice files are not downloaded because the adapter requests only the selected voices.
- Approximate combined download: **562 MB**, plus temporary/cache/install overhead. The 9 generated comparison WAVs will need additional space, typically a few MB depending on the generated durations.

This was the pre-approval estimate; the approved install and selected assets have since been downloaded as recorded in “Phase 1 results.”

## Diagnostics

Run the read-only environment inventory with the project interpreter:

```powershell
uv run --no-sync python scripts/diagnose.py
```

The script uses the Python standard library and reports Python, OS, memory, logical-drive free space, executable availability, GPU visibility, optional Python packages, and Windows audio devices. It enumerates PortAudio endpoints if SoundDevice is already installed. It does not record audio, download files, or change system settings.

## Planned modules

`src/santa/` contains the TTS engine contract and Kokoro adapter. Future modules will add audio input, VAD, ASR, dialogue, and the robotics serial adapter behind separate interfaces.
