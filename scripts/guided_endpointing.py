"""Guided local microphone measurements; audio stays in memory and is discarded."""
from __future__ import annotations

import argparse
import array
import math
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from santa.audio.capture import MicrophoneCapture
from santa.audio.cloud_runtime import SoundDevicePlayback
from santa.audio.cloud_session import CloudAudioSession, State
from santa.audio.endpoint import EndpointConfig


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[round((len(ordered) - 1) * p)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input-device', type=int, required=True)
    parser.add_argument('--output-device', type=int, required=True)
    args = parser.parse_args()
    wav = (ROOT / '.cache/fish-audio-validation/fish_sample_1.wav').read_bytes()
    stages = [('Remain silent', 5), ('Speak normally', 5), ('Remain silent', 5),
              ('Say a short sentence, then remain silent', 7),
              ('Say a longer sentence with a natural pause, then remain silent', 12),
              ('Cached speaker playback: remain silent', 5), ('Remain silent after playback', 10)]
    player = SoundDevicePlayback(args.output_device)
    with MicrophoneCapture(device=args.input_device, target_rate=16000, gain=1.0) as mic:
        session = CloudAudioSession(config=EndpointConfig(min_rms=0.0036), discard_audio=mic.discard_pending)
        generation = session.start()
        for index, (label, seconds) in enumerate(stages):
            input(f'\nStage {index+1}: {label}. Press Enter when ready: ')
            for count in (5, 4, 3, 2, 1):
                print(f'{count}...', flush=True)
                time.sleep(1)
            mic.discard_pending()
            print(f'RECORDING READY: {label} ({seconds} seconds)', flush=True)
            levels: list[float] = []
            pending = array.array('f')
            peak = clipped = samples = transitions = finalized = 0
            start_dropped = mic.dropped_blocks
            reasons: list[str] = []
            played = threading.Event()
            errors: list[str] = []
            if index == 5:
                if session.state != State.LISTENING:
                    generation = session.reset()
                session.state = State.SPEAKING
                def play() -> None:
                    try:
                        player.play(wav, cancel=threading.Event())
                    except Exception as exc:
                        errors.append(type(exc).__name__)
                    finally:
                        played.set()
                worker = threading.Thread(target=play)
                worker.start()
            deadline = time.monotonic() + seconds
            marked_complete = False
            while time.monotonic() < deadline:
                if index == 5 and played.is_set() and not marked_complete:
                    if not session.playback_complete(generation):
                        raise RuntimeError('Playback completion rejected for stale session')
                    print('  state SPEAKING -> COOLDOWN', flush=True)
                    marked_complete = True
                try:
                    block, _, _ = mic.read_with_diagnostics(timeout=0.3)
                except TimeoutError:
                    continue
                pending.extend(block)
                while len(pending) >= 320:
                    frame = pending[:320]
                    del pending[:320]
                    rms = math.sqrt(sum(x*x for x in frame) / len(frame))
                    levels.append(rms)
                    peak = max(peak, max(abs(x) for x in frame))
                    clipped += sum(abs(x) >= .999 for x in frame)
                    samples += len(frame)
                    old = session.state
                    result = session.feed(frame)
                    if session.state != old:
                        transitions += 1
                        print(f'  state {old.value} -> {session.state.value}', flush=True)
                    if result:
                        finalized += 1
                        reasons.append(result.reason)
                        print(f'  finalized: {result.reason}, speech {result.speech_ms} ms, audio {result.duration_ms} ms', flush=True)
                        generation = session.reset()
            if index == 5:
                worker.join(timeout=3)
                if worker.is_alive() or errors:
                    raise RuntimeError('Cached speaker playback failed or did not stop')
                if not marked_complete:
                    if not session.playback_complete(generation):
                        raise RuntimeError('Playback completion rejected for stale session')
                    print('  state SPEAKING -> COOLDOWN', flush=True)
            rms_all = math.sqrt(sum(x*x for x in levels) / len(levels)) if levels else 0
            noise = session.endpoint.noise_rms
            config = session.endpoint.config
            print(f'Detector: estimated noise={noise:.6f}, start={max(config.min_rms, noise * config.start_ratio):.6f}, '
                  f'continuation={max(config.min_rms / 2, noise * config.end_ratio):.6f}', flush=True)
            print(f'Stage result: frame RMS p50={percentile(levels,.5):.6f}, p90={percentile(levels,.9):.6f}, '
                  f'p95={percentile(levels,.95):.6f}, overall={rms_all:.6f}, peak={peak:.6f}, '
                  f'clipping={100*clipped/max(samples,1):.3f}%, dropped={mic.dropped_blocks-start_dropped}, '
                  f'transitions={transitions}, finalized={finalized}, reasons={reasons}, state={session.state.value}', flush=True)
        session.stop()
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        print(f'Local diagnostic failed: {type(exc).__name__}. Check devices and cached audio.', file=sys.stderr)
        raise SystemExit(1)
