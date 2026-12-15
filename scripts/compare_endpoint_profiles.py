"""Compare endpoint profiles with controlled in-memory signal fixtures."""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from santa.audio.endpoint import EndpointConfig, EnergyEndpoint
from santa.stt.process_memory import peak_working_set_mib

PROFILES = {
    "baseline": EndpointConfig(min_rms=0.0036),
    "conservative": EndpointConfig(min_rms=0.005, pre_roll_ms=500, min_speech_ms=400, trailing_ms=800),
}
CASES = {
    "silence": [(0.0002, 100)],
    "short spike": [(0.0002, 30), (0.08, 3), (0.0002, 60)],
    "weak short phrase": [(0.0002, 30), (0.0042, 16), (0.0002, 50)],
    "normal short phrase": [(0.0002, 30), (0.04, 16), (0.0002, 50)],
    "pause within speech": [(0.0002, 30), (0.04, 25), (0.0002, 30), (0.04, 25), (0.0002, 50)],
}


def main():
    wall, cpu = time.perf_counter(), time.process_time()
    for name, config in PROFILES.items():
        for case, segments in CASES.items():
            detector = EnergyEndpoint(config)
            results = []
            for level, count in segments:
                for _ in range(count):
                    result = detector.feed([level] * detector.frame_samples)
                    if result:
                        results.append(result)
            print(f"{name} | {case} | finalized={len(results)} | "
                  f"speech_ms={[r.speech_ms for r in results]} | trailing={config.trailing_ms} ms")
    print(f"CPU {time.process_time()-cpu:.3f}s, wall {time.perf_counter()-wall:.3f}s, "
          f"peak RAM {peak_working_set_mib()} MiB.")


if __name__ == "__main__":
    main()
