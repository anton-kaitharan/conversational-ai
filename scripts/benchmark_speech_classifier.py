"""Benchmark a single local detector on cached synthetic speech or silence."""
import argparse
import array
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from santa.audio.capture import resample_mono
from santa.audio.endpoint import EndpointConfig, EnergyEndpoint
from santa.audio.webrtc_endpoint import WebRTCEndpoint
from santa.stt.process_memory import peak_working_set_mib


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend', required=True, choices=('energy', 'webrtc3'))
    parser.add_argument('--silence', action='store_true')
    args = parser.parse_args()
    import numpy as np
    import soundfile as sf
    if args.silence:
        signal = np.zeros(16000 * 5, dtype=np.float32)
    else:
        signal, rate = sf.read(ROOT / '.cache/fish-audio-validation/fish_sample_1.wav', dtype='float32', always_2d=True)
        signal = resample_mono(signal.mean(axis=1), rate, 16000)
    signal = np.concatenate((np.zeros(16000, dtype=np.float32), signal, np.zeros(16000 * 3, dtype=np.float32)))
    config = EndpointConfig(min_rms=.0036, trailing_ms=1200)
    endpoint = EnergyEndpoint(config) if args.backend == 'energy' else WebRTCEndpoint(config, mode=3)
    cpu, wall = time.process_time(), time.monotonic()
    starts = resets = 0
    segments = []
    for offset in range(0, len(signal) - 319, 320):
        frame = array.array('f', signal[offset:offset + 320])
        old_active, old_quiet = endpoint.active, endpoint.quiet_frames
        result = endpoint.feed(frame)
        classified = endpoint.last_diagnostic[4]
        starts += int(not old_active and endpoint.active)
        resets += int(old_active and old_quiet > 0 and classified)
        if result:
            segments.append((result.reason, result.duration_ms, result.speech_ms))
    print(f'backend={args.backend} input={"synthetic silence" if args.silence else "cached synthetic speech"} '
          f'audio_seconds={len(signal)/16000:.3f} starts={starts} segments={segments} '
          f'active={endpoint.active} quiet_resets={resets} cpu_seconds={time.process_time()-cpu:.4f} '
          f'wall_seconds={time.monotonic()-wall:.4f} process_peak_mib={peak_working_set_mib()}')


if __name__ == '__main__':
    main()
