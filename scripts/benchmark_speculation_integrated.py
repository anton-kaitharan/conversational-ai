"""Synthetic integrated mock benchmark; no provider or audio device access."""
import asyncio
import json
import os
import statistics
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tests')]

from santa.speculation.contracts import TranscriptEventKind as Kind
from test_integrated_offline_acceptance import ev, open_session


async def run(iterations=5):
    if os.environ.get('OLAF_OFFLINE_TEST_GUARD') != '1':
        raise RuntimeError('Run the synthetic benchmark under the offline test guard')
    timings = {'hit': [], 'diverged': [], 'baseline': []}
    peak_buffer = 0
    tracemalloc.start()
    (ROOT / '.cache').mkdir(exist_ok=True)
    for mode in timings:
        for _ in range(iterations):
            with tempfile.TemporaryDirectory(dir=ROOT / '.cache') as directory:
                _, _, _, c, audio, _, _, session, turn, gen = await open_session(Path(directory))
                if mode != 'baseline':
                    await session.dispatch(ev(turn, gen, 1, Kind.EAGER_END_OF_TURN, 'hello'))
                    if not await c.wait_for_draft():
                        raise RuntimeError('Synthetic draft failed')
                    peak_buffer = max(peak_buffer, c.state.buffered_bytes)
                start = time.perf_counter_ns()
                await session.dispatch(ev(turn, gen, 2, Kind.END_OF_TURN,
                                          'hello again' if mode == 'diverged' else 'hello'))
                timings[mode].append((time.perf_counter_ns() - start) / 1_000_000)
                if len(audio.handoffs) != 1:
                    raise RuntimeError('Synthetic handoff failed')
                await session.stop()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {'kind': 'synthetic_eot_to_fake_handoff_not_audible_latency', 'iterations_per_mode': iterations,
            'median_ms': {mode: round(statistics.median(values), 3) for mode, values in timings.items()},
            'max_ms': {mode: round(max(values), 3) for mode, values in timings.items()},
            'tracemalloc_peak_bytes': peak, 'peak_private_pcm_bytes': peak_buffer}


if __name__ == '__main__':
    print(json.dumps(asyncio.run(run()), indent=2))


def test_synthetic_integrated_benchmark():
    """Run via the existing pytest environment without installing packages."""
    print(json.dumps(asyncio.run(run()), indent=2))
