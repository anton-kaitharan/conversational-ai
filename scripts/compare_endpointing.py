"""Compare five endpoints on the same live frames; no audio is saved or uploaded."""
from __future__ import annotations

import argparse
import array
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from santa.audio.capture import MicrophoneCapture
from santa.audio.endpoint import EndpointConfig, EnergyEndpoint
from santa.stt.process_memory import peak_working_set_mib

TRAILING = (600, 800, 1000, 1200, 1500)
PHRASES = (
    'Hello Olaf, how are you?',
    'My favourite colour is blue.',
    'Can you tell me a funny story about a snowman?',
    'Hello Olaf, I wanted to ask you something. What is your favourite thing about winter?',
)
PAUSES = (400, 600, 800, 1000)


def compare_frames(frames: list[array.array]) -> dict[int, dict]:
    """Analyze identical 20 ms frames independently, returning numeric metadata only."""
    results = {}
    for trailing in TRAILING:
        endpoint = EnergyEndpoint(EndpointConfig(min_rms=0.0036, trailing_ms=trailing))
        segments = []
        starts = 0
        for index, frame in enumerate(frames):
            previous = endpoint.active
            result = endpoint.feed(frame)
            if endpoint.active and not previous:
                starts += 1
            if result is not None:
                # Detector's measured quiet-run delay, not actual acoustic speech end.
                segments.append({'duration_ms': result.duration_ms, 'speech_ms': result.speech_ms,
                                 'reason': result.reason, 'quiet_run_ms': trailing if result.reason == 'silence' else None,
                                 'frame_end': index + 1})
        results[trailing] = {'starts': starts, 'segments': segments, 'still_active': endpoint.active,
                             'noise': endpoint.noise_rms,
                             'start': max(endpoint.config.min_rms, endpoint.noise_rms * endpoint.config.start_ratio),
                             'continuation': max(endpoint.config.min_rms / 2, endpoint.noise_rms * endpoint.config.end_ratio)}
    return results


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input-device', type=int, required=True)
    p.add_argument('--repeats', type=int, default=3, choices=(1, 2, 3))
    args = p.parse_args()
    scenarios = [('SILENCE: stay quiet', 7)]
    for repetition in range(1, args.repeats + 1):
        for phrase, pause in zip(PHRASES, PAUSES):
            scenarios.append((f'Trial {repetition}: say ONCE with a roughly {pause} ms pause: {phrase}', 13))
    scenarios += [('BACKGROUND: make a brief non-speech noise, then stay quiet', 7), ('SILENCE: stay quiet', 7)]
    print('Each stage is independent. Speak only after RECORDING READY. Each speech stage expects one sentence.')
    with MicrophoneCapture(device=args.input_device, target_rate=16000, gain=1.0) as mic:
        for label, duration in scenarios:
            input(f'\n{label}\nPress Enter when ready: ')
            for n in range(5, 0, -1):
                print(f'{n}...', flush=True)
                time.sleep(1)
            mic.discard_pending()
            dropped_before = mic.dropped_blocks
            print(f'RECORDING READY ({duration} seconds)', flush=True)
            deadline = time.monotonic() + duration
            pending = array.array('f')
            frames: list[array.array] = []
            peak = clipped = sample_count = 0
            while time.monotonic() < deadline:
                try:
                    block, _, _ = mic.read_with_diagnostics(timeout=0.3)
                except TimeoutError:
                    continue
                pending.extend(block)
                while len(pending) >= 320:
                    frame = pending[:320]
                    del pending[:320]
                    peak = max(peak, max(abs(x) for x in frame))
                    clipped += sum(abs(x) >= .999 for x in frame)
                    sample_count += len(frame)
                    frames.append(frame)
            cpu = time.process_time()
            wall = time.monotonic()
            results = compare_frames(frames)
            print(f'INPUT: frames={len(frames)}, peak={peak:.6f}, clipping={100*clipped/max(1,sample_count):.3f}%, '
                  f'dropped_blocks={mic.dropped_blocks-dropped_before}, compare_cpu={time.process_time()-cpu:.3f}s, '
                  f'compare_wall={time.monotonic()-wall:.3f}s, process_peak_mib={peak_working_set_mib()}', flush=True)
            for trailing, result in results.items():
                print(f'{trailing} ms: {result}', flush=True)
            del frames, pending
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        print(f'Local comparison failed ({type(exc).__name__}); check microphone.', file=sys.stderr)
        raise SystemExit(1)
