"""Standalone cloud conversation runner with explicit per-run limits."""

from __future__ import annotations

import argparse
import array
import os
import re
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from santa.audio.cloud_pipeline import CloudPipeline
from santa.audio.cloud_session import CloudAudioSession, State
from santa.audio.endpoint import EndpointConfig
from santa.stt.process_memory import peak_working_set_mib


def mock_run(config: EndpointConfig) -> int:
    class STT:
        def transcribe(self, _wav, *, cancel):
            return SimpleNamespace(text="Hello Olaf", latency_seconds=0.0)
    class LLM:
        def respond(self, _text, *, cancel):
            return SimpleNamespace(text="Hello, my friend!", used_fallback=False)
        def reset(self): pass
    class TTS:
        def synthesize(self, _text, *, cancel):
            return SimpleNamespace(wav=b"mock", first_audio_seconds=0.0)
    class Playback:
        def play(self, _wav, *, cancel): return time.monotonic()
        def stop(self): pass
    life = CloudAudioSession(config=config, quiet_seconds=0)
    engine = CloudPipeline(life, STT(), LLM(), TTS(), Playback())
    token = life.start()
    start, cpu = time.monotonic(), time.process_time()
    for index in range(2):
        result = None
        for amp, count in ((0.03, 20), (0, config.trailing_ms // config.frame_ms)):
            for _ in range(count):
                found = life.feed([amp] * life.endpoint.frame_samples)
                if found is not None:
                    result = found
        if result is None:
            raise RuntimeError("Mock endpoint failed")
        metrics = engine.run_turn(result, token, life.cancel)
        print(f"Mock turn {index + 1}: {metrics}")
        life.feed([0] * life.endpoint.frame_samples)
    engine.stop()
    print(f"Mock wall {time.monotonic()-start:.3f}s, CPU {time.process_time()-cpu:.3f}s, "
          f"parent peak RAM {peak_working_set_mib()} MiB. No child process or audio device used.")
    return 0


def key_command() -> str | None:
    if os.name == "nt":
        import msvcrt
        if msvcrt.kbhit():
            return msvcrt.getwch().lower()
    else:
        import select
        if select.select([sys.stdin], [], [], 0)[0]:
            return sys.stdin.readline().strip().lower()
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mock", action="store_true")
    parser.add_argument("--live", action="store_true", help="Enable remote providers after explicit approval")
    parser.add_argument("--approve-live", action="store_true", help="Confirm a separately authorized live allowance")
    parser.add_argument("--input-device", type=int)
    parser.add_argument("--output-device", type=int)
    parser.add_argument("--gain", type=float, default=1.0)
    parser.add_argument("--min-rms", type=float, default=0.0036)
    parser.add_argument("--start-ratio", type=float, default=3.0)
    parser.add_argument("--end-ratio", type=float, default=1.8)
    parser.add_argument("--start-frames", type=int, default=3)
    parser.add_argument("--noise-alpha", type=float, default=0.03)
    parser.add_argument("--pre-roll-ms", type=int, default=300)
    parser.add_argument("--min-speech-ms", type=int, default=250)
    parser.add_argument("--trailing-ms", type=int, default=600)
    parser.add_argument("--max-utterance-ms", type=int, default=15000)
    parser.add_argument("--cooldown", type=float, default=0.8)
    parser.add_argument("--max-turns", type=int, default=3)
    parser.add_argument("--verify-synthetic-prompts", action="store_true")
    for arg, kind in (("stt-requests", int), ("stt-seconds", float), ("stt-billed", int),
                      ("llm-requests", int), ("llm-input-bytes", int), ("llm-output-tokens", int),
                      ("tts-requests", int), ("tts-characters", int)):
        parser.add_argument("--max-" + arg, type=kind)
    args = parser.parse_args()
    if args.mock and args.live:
        parser.error("Choose either mock or live mode")
    try:
        config = EndpointConfig(min_rms=args.min_rms, pre_roll_ms=args.pre_roll_ms,
                                min_speech_ms=args.min_speech_ms, trailing_ms=args.trailing_ms,
                                max_utterance_ms=args.max_utterance_ms, start_ratio=args.start_ratio,
                                end_ratio=args.end_ratio, start_frames=args.start_frames,
                                noise_alpha=args.noise_alpha)
        if args.mock:
            return mock_run(config)
        if not args.live:
            print("Dry run. No models, audio devices or providers started. Use --mock for local verification.")
            return 0
        if not args.approve_live:
            parser.error("Live mode requires separately authorized --approve-live")
        if not 1 <= args.max_turns <= 100:
            parser.error("--max-turns must be between 1 and 100")
        names = ("stt_requests", "stt_seconds", "stt_billed", "llm_requests", "llm_input_bytes",
                 "llm_output_tokens", "tts_requests", "tts_characters")
        values = {name: getattr(args, "max_" + name) for name in names}
        if any(value is None for value in values.values()):
            parser.error("Live mode requires all eight explicit --max-* provider limits")
        from santa.config import load_dotenv
        from santa.audio.capture import MicrophoneCapture
        from santa.audio.cloud_runtime import Limits, SoundDevicePlayback, make_providers
        from santa.audio.session_lock import SessionLock
        from santa.tts.fish_audio import MODEL_ID, VOICE_ID, configured_api_key
        load_dotenv(ROOT / ".env")
        limits = Limits(**values)
        stt, llm, tts = make_providers(limits, configured_api_key(),
                                      os.environ.get("FISH_VOICE_ID", VOICE_ID),
                                      os.environ.get("FISH_MODEL_ID", MODEL_ID))
        playback = SoundDevicePlayback(args.output_device)
        with SessionLock(), MicrophoneCapture(device=args.input_device, gain=args.gain) as mic:
            life = CloudAudioSession(config=config, quiet_seconds=args.cooldown, discard_audio=mic.discard_pending)
            completed = [0]
            expected = ("Hello Olaf, how are you?", "My favourite colour is blue.",
                        "What is my favourite colour?")
            def verify_transcript(text):
                def normalized(value):
                    words = re.findall(r"[a-z]+", value.casefold())
                    return ["favorite" if x == "favourite" else "color" if x == "colour" else x for x in words]
                index = completed[0]
                if index < len(expected):
                    print(f"Prompt {index + 1} transcript matches expected: {normalized(text) == normalized(expected[index])}", flush=True)
            engine = CloudPipeline(life, stt, llm, tts, playback,
                                   transcript_observer=verify_transcript if args.verify_synthetic_prompts else None)
            token = life.start()
            pending = array.array("f")
            turn = None
            failures = []
            def process(utterance, generation, cancel):
                try:
                    result = engine.run_turn(utterance, generation, cancel)
                    if result:
                        print(f"Turn timing: {result}", flush=True)
                        completed[0] += 1
                        print(f"Completed turns {completed[0]}; STT requests {limits.stt.requests}; "
                              f"STT audio {limits.stt.audio_used:.3f}s; STT billed {limits.stt.billable_used}s; "
                              f"LLM requests {limits.llm_used[0]}; Fish requests {limits.tts_used[0]}; "
                              f"LLM input bytes {limits.llm_used[1]}; LLM reserved tokens {limits.llm_used[2]}; "
                              f"Fish characters {limits.tts_used[1]}", flush=True)
                except Exception:
                    failures.append("Conversation stage failed. Check provider access and budgets.")
            print("Listening. Press r to reset, q to stop. Audio and text are sent to cloud providers.")
            try:
                while not failures:
                    if completed[0] >= args.max_turns:
                        print("Requested turns completed. Stopping.")
                        break
                    command = key_command()
                    if command == "q":
                        break
                    if command == "r":
                        token = engine.reset()
                        pending = array.array("f")
                    try:
                        block = mic.read(timeout=0.1)
                    except TimeoutError:
                        continue
                    if life.state not in (State.LISTENING, State.CAPTURING):
                        pending = array.array("f")
                        # A fresh frame triggers cooldown transition and is discarded.
                        if life.state == State.COOLDOWN:
                            life.feed(block[:life.endpoint.frame_samples])
                            if life.state == State.LISTENING:
                                print("Listening again.", flush=True)
                        continue
                    pending.extend(block)
                    while len(pending) >= life.endpoint.frame_samples:
                        frame = pending[:life.endpoint.frame_samples]
                        del pending[:life.endpoint.frame_samples]
                        utterance = life.feed(frame)
                        if utterance is not None:
                            pending = array.array("f")
                            if turn is not None and turn.is_alive():
                                raise RuntimeError("Previous turn is still cleaning up")
                            turn = threading.Thread(target=process, args=(utterance, token, life.cancel),
                                                    daemon=True, name="olaf-turn")
                            turn.start()
                            break
            finally:
                engine.stop()
                if turn is not None:
                    turn.join(timeout=5)
                    if turn.is_alive():
                        failures.append("Provider cleanup exceeded five seconds. Shutdown is still pending.")
            if failures:
                print(failures[0], file=sys.stderr)
                return 1
            return 0
    except (ValueError, RuntimeError, OSError, ImportError):
        print("Unable to start or continue. Check device availability, configuration and explicit budgets.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
