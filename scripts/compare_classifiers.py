"""Guided local comparison of energy and WebRTC; audio never leaves memory."""
from __future__ import annotations

import argparse
import array
import math
import sys
import time
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from santa.audio.capture import MicrophoneCapture
from santa.audio.endpoint import EndpointConfig, EnergyEndpoint
from santa.audio.webrtc_endpoint import WebRTCEndpoint
from santa.stt.process_memory import peak_working_set_mib


def compare(frames: list[array.array], trace_limit: int = 0) -> dict:
    config = EndpointConfig(min_rms=0.0036, trailing_ms=1200)
    endpoints = {'energy': EnergyEndpoint(config)}
    endpoints.update({f'webrtc{mode}': WebRTCEndpoint(config, mode=mode) for mode in range(4)})
    output = {}
    for name, endpoint in endpoints.items():
        starts = resets = voiced = active_noise_changes = 0
        segments = []
        active_before = False
        frame_rms = []
        max_quiet = 0
        trace = deque(maxlen=trace_limit or 1)
        for index, frame in enumerate(frames):
            before_noise, old_quiet, was_active = endpoint.noise_rms, endpoint.quiet_frames, endpoint.active
            result = endpoint.feed(frame)
            rms, noise, start, continuation, classified, active, quiet = endpoint.last_diagnostic
            if trace_limit:
                trace.append((index, round(rms, 6), round(noise, 6), round(start, 6),
                              round(continuation, 6), classified, active, quiet))
            frame_rms.append(rms)
            voiced += int(classified)
            if was_active and classified and old_quiet:
                resets += 1
            if was_active and endpoint.noise_rms != before_noise:
                active_noise_changes += 1
            max_quiet = max(max_quiet, quiet)
            if endpoint.active and not active_before:
                starts += 1
            active_before = endpoint.active
            if result:
                segments.append({'duration_ms': result.duration_ms, 'speech_ms': result.speech_ms,
                                 'reason': result.reason, 'detector_quiet_ms': 1200 if result.reason == 'silence' else None,
                                 'frame_end': index + 1})
        ordered = sorted(frame_rms)
        output[name] = {'starts': starts, 'segments': segments, 'active_at_end': endpoint.active,
                        'classified_speech_frames': voiced, 'quiet_timer_resets': resets,
                        'max_prior_quiet_frames': max_quiet, 'noise_updates_while_active': active_noise_changes,
                        'noise_floor': endpoint.noise_rms,
                        'rms_p50': ordered[len(ordered)//2] if ordered else 0,
                        'rms_p95': ordered[int((len(ordered)-1)*.95)] if ordered else 0,
                        'energy_start_threshold': max(config.min_rms, endpoint.noise_rms*config.start_ratio),
                        'energy_continuation_threshold': max(config.min_rms/2, endpoint.noise_rms*config.end_ratio)}
        if trace_limit:
            output[name]['last_frames_index_rms_noise_start_end_speech_active_quiet'] = list(trace)
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input-device', type=int, required=True)
    parser.add_argument('--repeats', type=int, default=2, choices=(1, 2, 3))
    parser.add_argument('--trace-frames', type=int, default=0, choices=range(0, 51), metavar='0..50')
    args = parser.parse_args()
    stages = [('Remain silent', 8)]
    for trial in range(1, args.repeats + 1):
        stages += [(f'Trial {trial}: normal voice: Hello Olaf, how are you?', 20),
                   (f'Trial {trial}: quiet voice: My favourite colour is blue.', 20),
                   (f'Trial {trial}: normal voice, natural pause: Hello Olaf, I wanted to ask you something. What is your favourite thing about winter?', 20),
                   (f'Trial {trial}: make one brief non-speech noise, then stay silent', 12),
                   (f'Trial {trial}: make sustained background noise for five seconds, then stay silent', 20)]
    stages.append(('Remain silent', 8))
    with MicrophoneCapture(device=args.input_device, target_rate=16000, gain=1.0) as mic:
        for label, seconds in stages:
            input(f'\n{label}\nPress Enter when ready: ')
            for count in range(5, 0, -1):
                print(f'{count}...', flush=True)
                time.sleep(1)
            mic.discard_pending()
            before = mic.dropped_blocks
            print(f'RECORDING READY: {label} ({seconds} seconds). Speak once, then stay silent.', flush=True)
            pending = array.array('f')
            frames: list[array.array] = []
            deadline = time.monotonic() + seconds
            peak = 0.0
            clipped = samples = 0
            while time.monotonic() < deadline:
                try:
                    block, _, _ = mic.read_with_diagnostics(timeout=.3)
                except TimeoutError:
                    continue
                pending.extend(block)
                while len(pending) >= 320:
                    frame = pending[:320]
                    del pending[:320]
                    peak = max(peak, max(abs(x) for x in frame))
                    clipped += sum(abs(x) >= .999 for x in frame)
                    samples += len(frame)
                    frames.append(frame)
            start_cpu = time.process_time()
            start_wall = time.monotonic()
            results = compare(frames, args.trace_frames)
            print(f'INPUT frames={len(frames)} peak={peak:.6f} clipping={100*clipped/max(1,samples):.3f}% '
                  f'dropped={mic.dropped_blocks-before} compare_cpu={time.process_time()-start_cpu:.3f}s '
                  f'compare_wall={time.monotonic()-start_wall:.3f}s peak_mib={peak_working_set_mib()}', flush=True)
            for name, result in results.items():
                print(f'{name}: {result}', flush=True)
            del frames, pending
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError, ImportError) as exc:
        print(f'Local diagnostic failed ({type(exc).__name__}); check device and optional VAD installation.', file=sys.stderr)
        raise SystemExit(1)
