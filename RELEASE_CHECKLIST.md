# Santa release acceptance checklist

This checklist separates checks safe to automate from checks that require the target laptop, sufficient free memory, the chosen audio peripherals, and an operator. `scripts/validate_release.py` is read-only: it does not load AI models, record audio, write the ElevenLabs allowance ledger, or contact ElevenLabs.

## Before activation

- [ ] Restart Windows and close unrelated applications.
- [ ] Run `uv run --no-sync python scripts/validate_release.py`; resolve every `BLOCKED` result. `WARNING` results require review before relying on that capability.
- [ ] Confirm sequential mode has at least 3.5 GiB available RAM and the runtime floor remains 2.5 GiB. Performance mode requires at least 6.5 GiB available RAM and 2,560 MiB free VRAM. Do not override a failed gate.
- [ ] Confirm local Ollama lists `qwen2.5:3b`, expected Whisper and Kokoro assets are cached, and the selected audio endpoints are the intended devices.
- [ ] In the dashboard, refresh devices and select the microphone and speaker explicitly. Run the microphone test while Santa is stopped and speak during the capture; inspect the reported level. Run the cached WAV speaker test while stopped.
- [ ] Confirm each device works in the intended physical room and that no unintended default endpoint is selected.

## Phase 8.2 operator sequence

The last confirmed application allowance is still **5/5 historical requests and 333/500 historical characters**. Do not infer an active allowance from ElevenLabs account quota. No additive allowance is active until one is explicitly authorized. Do not display `.env` or paste credentials into a terminal command.

1. Stop an older dashboard from its own terminal with `Ctrl+C`. If its terminal is unavailable, inspect the listener with `Get-NetTCPConnection -LocalPort 8765 -State Listen`; do not force-terminate it. Start the dashboard from the repository root with `uv run --no-sync python scripts/santa_dashboard.py`, then open `http://127.0.0.1:8765`.
2. In a second PowerShell terminal run `uv run --no-sync python scripts/validate_release.py`. Save the sanitized report. Resolve all `BLOCKED` results. Do not start if available RAM is below **3.5 GiB** for sequential Qwen. Performance requires **6.5 GiB RAM and 2,560 MiB free VRAM**; preserve the **2.5 GiB runtime floor**.
3. In the dashboard refresh audio devices, select the intended microphone and speaker, and confirm English. With Santa stopped, run the microphone pickup test while speaking at normal distance and inspect live levels. Play the cached WAV on the selected speaker. Record endpoint names and results; enumeration alone is not pickup/playback verification.
4. Run Mode A, local recognition/Qwen with mocked TTS, using `uv run --no-sync python scripts/santa_voice.py --input-device 2 --output-device 4 --language en --execution-mode auto --tts-provider elevenlabs --mock-tts`. Mock TTS does not produce spoken generated output and must not send a remote request. Complete ten turns and record each turn's end-of-speech-to-audio-handoff timing separately as mock timing.
5. When the local Kokoro preflight passes, run Mode B with `uv run --no-sync python scripts/santa_voice.py --input-device 2 --output-device 4 --language en --execution-mode auto --tts-provider kokoro`. Verify actual sound and note the provider. This mode is fully local and must not contact ElevenLabs.
6. Mode C (exclusive ElevenLabs) is blocked until the operator rotates the exposed key, verifies overage remains disabled, and explicitly approves numeric additional request and character limits. Only then run `uv run --no-sync python scripts/authorize_elevenlabs_allowance.py --requests <approved-count> --characters <approved-character-limit>` and type the exact confirmation. This local command records the allowance but sends no request. Afterward the live pipeline command is `uv run --no-sync python scripts/santa_voice.py --input-device 2 --output-device 4 --language en --execution-mode auto --tts-provider elevenlabs`. Stop on any authentication, quota, billing, or budget failure; no automatic retries are allowed.
7. For actual modes, test ten varied English exchanges, a follow-up using an earlier detail, manual reset, new-session isolation, silence/weak speech rejection, background noise, room echo, and graceful stop (`Ctrl+C`). Record real visitor speech end and actual audio API handoff, provider, total turn time, RAM, and VRAM. Keep actual results distinct from mocked or prerecorded results. Do not claim room echo cancellation without physical testing.

The three commands correspond to mock TTS (A), local Kokoro (B), and exclusive ElevenLabs (C). They use the existing voice pipeline; no alternative LLM or model is involved. If using the dashboard to start the session, choose the equivalent provider and mock setting in its configuration before activation. Close it with `Ctrl+C` in its owning terminal; the server requests graceful session shutdown.

## Conversational acceptance

- [ ] Start Santa only after the resource preflight passes. Confirm the dashboard reaches `LISTENING` only after child readiness.
- [ ] Complete at least ten short English exchanges, including a Christmas wish, a gift request, a joke, a story, a general question, a misunderstood utterance, and a follow-up relying on an earlier detail.
- [ ] Confirm invalid/weak/silent speech is rejected without a response; the visitor can speak again after Santa finishes.
- [ ] Reset during idle and during a generated response. Confirm old output is cancelled and prior visitor text does not appear in the new session.
- [ ] Wait past the configured inactivity timeout and confirm history is cleared before the next turn.
- [ ] Stop during listening, transcription, thinking, synthesis, and playback where practicable. Confirm state reaches `STOPPED`, audio ceases, and activation can be started again without an orphaned worker.
- [ ] Disconnect/reconnect the selected audio endpoint during a supervised operator test. Confirm Santa reports an actionable recovery/error and does not silently switch devices.
- [ ] Try speaker playback with the selected wireless/Bluetooth endpoint and set a post-playback quiet interval suited to its measured buffering. Check for room echo; physical echo behavior is not inferred from software tests.

## Provider, privacy, and soak checks

- [ ] Keep ElevenLabs live requests disabled until a new bounded allowance is explicitly authorized. The existing ledger is exhausted at 5/5 requests and 333/500 characters. Validate remote failures with mocked tests only.
- [ ] Test Kokoro offline mode only when its 4.0 GiB worker preflight passes. Test exclusive ElevenLabs mode without allowing automatic Kokoro fallback.
- [ ] Verify no visitor recordings or transcripts are written to disk. Confirm logs and dashboard responses contain no credentials.
- [ ] Run a 30-minute listening soak with an operator present. Inspect RAM, VRAM, state transitions, dropped audio blocks, and errors periodically. Extend to two hours for event use.
- [ ] Record actual end-to-end latency from visitor speech end to the audio API handoff; do not count acknowledgement audio. The 2–4 second warm target is not accepted until measured on this laptop with the selected devices.
- [ ] Re-run the automated suite after any configuration or code change.

## Release decision

Public/event readiness requires the checklist above on the actual deployment laptop. Automated mock results and cached-file checks do not prove Qwen response quality, physical speech pickup, audible output, wireless buffering, acoustic echo behavior, or a sustained event-length session. No public readiness claim should be made until those operator checks are recorded.
