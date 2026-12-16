"""Short operator-triggered audio checks; only numeric results are retained."""
from __future__ import annotations

import math
import threading
import time
from pathlib import Path


class AudioChecks:
    def __init__(self):
        self._lock = threading.Lock()
        self._thread = None
        self._result = {'state': 'idle'}
        self._noise = None
        self._cancel = threading.Event()

    def snapshot(self):
        with self._lock:
            return dict(self._result)

    def start(self, kind, config):
        if kind not in ('noise', 'speech', 'speaker'):
            raise ValueError('Unknown audio check')
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise RuntimeError('An audio check is already running')
            if kind == 'speech' and self._noise is None:
                raise RuntimeError('Measure background noise first')
            self._cancel.clear()
            self._result = {'state': 'starting', 'kind': kind}
            self._thread = threading.Thread(target=self._run, args=(kind, dict(config)), daemon=True)
            self._thread.start()

    def busy(self):
        with self._lock:
            return bool(self._thread and self._thread.is_alive())

    def shutdown(self):
        self._cancel.set()
        thread = self._thread
        if thread: thread.join(timeout=6)

    def _run(self, kind, config):
        from santa.audio.session_lock import SessionLock
        try:
            with SessionLock():
                if kind == 'speaker':
                    from santa.audio.cloud_runtime import SoundDevicePlayback
                    path = Path(__file__).resolve().parents[3] / '.cache' / 'fish-audio-validation' / 'fish_sample_1.wav'
                    if not path.is_file() or path.stat().st_size > 10 * 1024 * 1024:
                        raise RuntimeError('Cached speaker sample is unavailable')
                    player = SoundDevicePlayback(config['output_device'])
                    with self._lock: self._result = {'state': 'playing', 'kind': kind}
                    player.play(path.read_bytes(), cancel=self._cancel)
                    result = {'state': 'complete', 'kind': kind, 'audio': player.last_info}
                else:
                    from santa.audio.capture import MicrophoneCapture
                    from santa.audio.calibration import calibration_levels
                    total = energy = raw_energy = clipped = peak = 0.0
                    with MicrophoneCapture(device=config['input_device'], target_rate=16000, gain=config['gain']) as mic:
                        with self._lock: self._result = {'state': 'recording', 'kind': kind}
                        deadline = time.monotonic() + 5
                        while time.monotonic() < deadline and not self._cancel.is_set():
                            try: _, _, d = mic.read_with_diagnostics(timeout=.5)
                            except TimeoutError: continue
                            n = int(d['sample_count'])
                            total += n
                            energy += float(d['rms_after_gain']) ** 2 * n
                            raw_energy += float(d['raw_rms']) ** 2 * n
                            clipped += float(d['clipping_percent']) * n / 100
                            peak = max(peak, float(d['peak_after_gain']))
                        dropped = mic.dropped_frames
                        rate, channels = mic.source_rate, mic.channels
                    if self._cancel.is_set(): raise RuntimeError('Audio check stopped')
                    if not total: raise RuntimeError('No microphone audio arrived')
                    raw = math.sqrt(raw_energy / total)
                    result = {'state': 'complete', 'kind': kind, 'raw_rms': raw,
                              'rms': math.sqrt(energy / total), 'peak': peak,
                              'clipping_percent': 100 * clipped / total, 'dropped_frames': dropped,
                              'source_rate': rate, 'channels': channels}
                    if kind == 'noise': self._noise = raw
                    else:
                        separation, gain, threshold = calibration_levels(self._noise, raw)
                        result.update({'noise_rms': self._noise, 'separation_db': separation,
                                       'recommended_gain': gain, 'recommended_rms': threshold})
                with self._lock: self._result = result
        except Exception:
            with self._lock:
                self._result = {'state': 'error', 'kind': kind,
                                'error': 'Audio check failed. Check the selected device and stop other audio sessions.'}
