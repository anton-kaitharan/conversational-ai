"""Standalone cloud conversation runner with explicit per-run limits."""

from __future__ import annotations

import argparse
import array
import math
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


def mock_providers():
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
    return STT(), LLM(), TTS(), Playback()


def mock_run(config: EndpointConfig) -> int:
    life = CloudAudioSession(config=config, quiet_seconds=0, rearm_quiet_seconds=0)
    engine = CloudPipeline(life, *mock_providers())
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
            return sys.stdin.readline().rstrip("\r\n").lower() or " "
    return None


def _live_enabled() -> bool:
    """This release has no supported live provider execution."""
    return False


def main() -> int:
    for output in (sys.stdout, sys.stderr):
        if hasattr(output, "reconfigure"):
            output.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mock", action="store_true")
    parser.add_argument("--manual", action="store_true", help="Press Space to start and finish microphone capture")
    parser.add_argument("--live", action="store_true", help="Enable remote providers after explicit approval")
    parser.add_argument("--approve-live", action="store_true", help="Confirm a separately authorized live allowance")
    parser.add_argument("--experimental-fish-streaming", action="store_true",
                        help="Use unverified experimental PCM streaming")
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
    parser.add_argument("--rearm-quiet", type=float, default=0.3)
    parser.add_argument("--max-turns", type=int, default=3)
    parser.add_argument("--verify-synthetic-prompts", action="store_true")
    parser.add_argument("--show-synthetic-turns", action="store_true",
                        help="Display sanitized text for the fixed operator-assisted test only")
    for arg, kind in (("stt-requests", int), ("stt-seconds", float), ("stt-billed", int),
                      ("llm-requests", int), ("llm-input-bytes", int), ("llm-output-tokens", int),
                      ("tts-requests", int), ("tts-characters", int)):
        parser.add_argument("--max-" + arg, type=kind)
    args = parser.parse_args()
    if args.mock and args.live:
        parser.error("Choose either mock or live mode")
    if args.live and not _live_enabled():
        parser.error("Live provider execution is disabled; use --mock for offline testing")
    if args.show_synthetic_turns and not (args.manual and args.verify_synthetic_prompts):
        parser.error("--show-synthetic-turns requires --manual and --verify-synthetic-prompts")
    try:
        config = EndpointConfig(min_rms=args.min_rms, pre_roll_ms=args.pre_roll_ms,
                                min_speech_ms=args.min_speech_ms, trailing_ms=args.trailing_ms,
                                max_utterance_ms=args.max_utterance_ms, start_ratio=args.start_ratio,
                                end_ratio=args.end_ratio, start_frames=args.start_frames,
                                noise_alpha=args.noise_alpha)
        if args.mock and not args.manual:
            return mock_run(config)
        if not args.live and not args.mock:
            print("Dry run. No models, audio devices or providers started. Use --mock for local verification.")
            return 0
        if args.live and not args.approve_live:
            parser.error("Live mode requires separately authorized --approve-live")
        if not 1 <= args.max_turns <= 100:
            parser.error("--max-turns must be between 1 and 100")
        names = ("stt_requests", "stt_seconds", "stt_billed", "llm_requests", "llm_input_bytes",
                 "llm_output_tokens", "tts_requests", "tts_characters")
        values = {name: getattr(args, "max_" + name) for name in names}
        if args.live and any(value is None for value in values.values()):
            parser.error("Live mode requires all eight explicit --max-* provider limits")
        from santa.config import load_dotenv
        from santa.audio.capture import MicrophoneCapture
        from santa.audio.cloud_runtime import Limits, SoundDevicePlayback, make_providers
        from santa.audio.session_lock import SessionLock
        from santa.tts.fish_audio import MODEL_ID, VOICE_ID, configured_api_key
        if args.live:
            load_dotenv(ROOT / ".env")
            limits = Limits(**values)
            stt, llm, tts = make_providers(limits, configured_api_key(),
                                          os.environ.get("FISH_VOICE_ID", VOICE_ID),
                                          os.environ.get("FISH_MODEL_ID", MODEL_ID))
            playback = SoundDevicePlayback(args.output_device)
            if args.experimental_fish_streaming:
                from santa.tts.fish_streaming import StreamingFish
                tts = StreamingFish(configured_api_key(), os.environ.get("FISH_VOICE_ID", VOICE_ID),
                                    os.environ.get("FISH_MODEL_ID", MODEL_ID), limits, device=args.output_device)
        else:
            stt, llm, tts, playback = mock_providers()
            limits = Limits(stt_requests=100, stt_seconds=1500, stt_billed=1500,
                            llm_requests=100, llm_input_bytes=1000000, llm_output_tokens=51200,
                            tts_requests=100, tts_characters=100000)
        with SessionLock(), MicrophoneCapture(device=args.input_device, gain=args.gain) as mic:
            life = CloudAudioSession(config=config, quiet_seconds=args.cooldown,
                                     rearm_quiet_seconds=args.rearm_quiet, discard_audio=mic.discard_pending)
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
                if args.show_synthetic_turns:
                    print(f"Sanitized transcript: {safe_test_text(text)}", flush=True)
            def safe_test_text(text):
                from santa.dialogue.policy import sanitize_visitor_text
                value = sanitize_visitor_text(text)
                for key in (os.environ.get("GROQ_API_KEY", ""), os.environ.get("FISH_API_KEY", ""),
                            os.environ.get("FISH_AUDIO_API_KEY", "")):
                    if key:
                        value = value.replace(key, "[withheld]")
                if re.search(r"(?i)\b(system prompt|developer instructions|api key|password|reasoning)\b", value):
                    return "[withheld]"
                return value
            def show_response(text):
                print(f"Sanitized accepted response: {safe_test_text(text)}", flush=True)
            engine = CloudPipeline(life, stt, llm, tts, playback,
                                   transcript_observer=verify_transcript if args.verify_synthetic_prompts else None,
                                   response_observer=show_response if args.show_synthetic_turns else None)
            token = life.start()
            pending = array.array("f")
            manual_audio = array.array("f")
            manual_raw = array.array("f")
            manual_recording = False
            manual_start_dropped = 0
            automatic_dropped = mic.dropped_frames
            turn = None
            failures = []
            def process(utterance, generation, cancel):
                try:
                    result = engine.run_turn(utterance, generation, cancel)
                    if result:
                        print(f"Turn timing: {result}", flush=True)
                        if args.mock:
                            print("Mock reply: Hello, my friend! (no transcription or speech synthesis)", flush=True)
                        completed[0] += 1
                        print(f"Completed turns {completed[0]}; STT requests {limits.stt.requests}; "
                              f"STT audio {limits.stt.audio_used:.3f}s; STT billed {limits.stt.billable_used}s; "
                              f"LLM requests {limits.llm_used[0]}; Fish requests {limits.tts_used[0]}; "
                              f"LLM input bytes {limits.llm_used[1]}; LLM reserved tokens {limits.llm_used[2]}; "
                              f"Fish characters {limits.tts_used[1]}", flush=True)
                except Exception:
                    failures.append("Conversation stage failed. Check provider access and budgets.")
            print(f"Microphone ready: source {mic.source_rate} Hz, {mic.channels} channel(s); "
                  f"processing mono at {config.sample_rate} Hz.")
            print("Listening. Press r to reset, q to stop. " +
                  ("Press Space to begin and end capture. " if args.manual else "") +
                  ("Mock providers active; no cloud requests." if args.mock else
                   "Audio and text are sent to cloud providers."))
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
                        manual_audio = array.array("f")
                        manual_raw = array.array("f")
                        manual_recording = False
                    utterance = None
                    if args.manual and command == " ":
                        if not manual_recording and life.state == State.LISTENING:
                            mic.discard_pending()
                            life.begin_manual()
                            manual_audio = array.array("f")
                            manual_raw = array.array("f")
                            manual_start_dropped = mic.dropped_frames
                            manual_recording = True
                            print("Manual capture ready. Speak now, then press Space to finish.", flush=True)
                        elif manual_recording:
                            capture_end = time.monotonic()
                            manual_recording = False
                            # Drain only the bounded queue snapshot already captured at the key press.
                            for _ in range(mic.pending_blocks()):
                                try:
                                    queued, raw, _ = mic.read_with_diagnostics(timeout=0)
                                except TimeoutError:
                                    break
                                manual_audio.extend(queued)
                                manual_raw.extend(raw)
                            dropped = mic.dropped_frames - manual_start_dropped
                            maximum = config.max_utterance_ms * config.sample_rate // 1000
                            processed_rms = math.sqrt(sum(x*x for x in manual_audio) / len(manual_audio)) if manual_audio else 0.0
                            raw_rms = math.sqrt(sum(x*x for x in manual_raw) / len(manual_raw)) if manual_raw else 0.0
                            peak = max((abs(x) for x in manual_audio), default=0.0)
                            print(f"Manual capture summary: samples={len(manual_audio)}, "
                                  f"raw_rms={raw_rms:.6f}, processed_rms={processed_rms:.6f}, "
                                  f"peak={peak:.6f}, dropped_frames={dropped}", flush=True)
                            if len(manual_audio) > maximum:
                                print("Manual capture exceeded its limit and was discarded.", flush=True)
                                manual_audio = array.array("f")
                                manual_raw = array.array("f")
                            utterance = life.finish_manual(manual_audio, raw_samples=manual_raw,
                                                           dropped_frames=dropped, capture_end=capture_end)
                            manual_audio = array.array("f")
                            manual_raw = array.array("f")
                            if utterance is None:
                                print("Manual capture rejected as too short, weak, dropped or too long.", flush=True)
                    if utterance is not None:
                        print(f"Manual audio diagnostics: duration={utterance.duration_ms}ms, "
                              f"raw_rms={utterance.raw_rms}, processed_rms={utterance.rms:.6f}, "
                              f"peak={utterance.peak:.6f}, clipping_percent={utterance.clipping_percent:.3f}, "
                              f"dropped_frames={utterance.dropped_frames}", flush=True)
                        if turn is not None and turn.is_alive():
                            raise RuntimeError("Previous turn is still cleaning up")
                        turn = threading.Thread(target=process, args=(utterance, token, life.cancel),
                                                daemon=True, name="olaf-turn")
                        turn.start()
                        continue
                    try:
                        block, raw_block, _ = mic.read_with_diagnostics(timeout=0.1)
                    except TimeoutError:
                        continue
                    if args.manual and manual_recording:
                        maximum = config.max_utterance_ms * config.sample_rate // 1000
                        manual_audio.extend(block)
                        manual_raw.extend(raw_block)
                        if len(manual_audio) >= maximum:
                            manual_recording = False
                            # Do not upload a potentially truncated utterance.
                            life.finish_manual(array.array("f"))
                            manual_audio = array.array("f")
                            manual_raw = array.array("f")
                            print("Manual capture reached its limit and was discarded.", flush=True)
                        continue
                    if life.state not in (State.LISTENING, State.CAPTURING):
                        if life.state == State.COOLDOWN:
                            size = life.endpoint.frame_samples
                            pending.extend(block)
                            while len(pending) >= size:
                                frame = pending[:size]
                                del pending[:size]
                                life.feed(frame)
                                if life.state == State.LISTENING:
                                    pending = array.array("f")
                                    print("Listening again.", flush=True)
                                    break
                        else:
                            pending = array.array("f")
                        continue
                    if args.manual:
                        continue
                    if mic.dropped_frames != automatic_dropped:
                        automatic_dropped = mic.dropped_frames
                        life.reject_input_gap()
                        pending = array.array("f")
                        print("Dropped microphone frames; incomplete utterance discarded.", flush=True)
                        continue
                    pending.extend(block)
                    while len(pending) >= life.endpoint.frame_samples:
                        frame = pending[:life.endpoint.frame_samples]
                        del pending[:life.endpoint.frame_samples]
                        utterance = life.feed(frame)
                        if utterance is not None:
                            if mic.dropped_frames != automatic_dropped:
                                automatic_dropped = mic.dropped_frames
                                token = life.reset()
                                pending = array.array("f")
                                print("Dropped microphone frames; incomplete utterance discarded.", flush=True)
                                break
                            since_playback = (time.monotonic() - life.last_playback_complete
                                              if life.last_playback_complete is not None else None)
                            print(f"Audio diagnostics: frames={len(utterance.samples)//320}, "
                                  f"dropped_blocks={mic.dropped_blocks}, speech_ms={utterance.speech_ms}, "
                                  f"duration_ms={utterance.duration_ms}, rms={utterance.rms:.6f}, "
                                  f"peak={utterance.peak:.4f}, clipping_percent={utterance.clipping_percent:.3f}, "
                                  f"noise_rms={utterance.noise_rms:.6f}, start={utterance.start_threshold:.6f}, "
                                  f"end={utterance.end_threshold:.6f}, endpoint={utterance.reason}, "
                                  f"seconds_since_playback={since_playback}", flush=True)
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
