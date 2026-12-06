"""Measure isolated VAD worker startup and first microphone audio block.

This diagnostic does not run Whisper, Qwen, TTS, save audio, or contact a network
service. It observes the existing listener worker and stops it as soon as the
first input block is received.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from threading import Event

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from santa.audio.capture import list_input_devices  # noqa: E402
from santa.dialogue.resources import memory_status  # noqa: E402
import santa.voice.cli  # noqa: E402,F401 -- reproduce the CLI import path without starting its input thread
from santa.voice.workers import SequentialStageRunner, StageWorkerError  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-device", type=int, default=2)
    args = parser.parse_args()
    memory = memory_status()
    if memory is None or memory.available_gib < 3.0:
        available = "unavailable" if memory is None else f"{memory.available_gib:.2f} GiB"
        print(json.dumps({"ready": False, "blocked": f"Listener worker requires 3.0 GiB free RAM; current: {available}"}))
        return 2
    device = next((item for item in list_input_devices() if item.index == args.input_device), None)
    if device is None:
        print(json.dumps({"ready": False, "error": f"Input device {args.input_device} is not present"}))
        return 2

    events: list[dict[str, object]] = []
    first_audio = Event()
    runner = SequentialStageRunner(input_device=args.input_device)
    started = time.perf_counter()

    def on_event(name: str) -> None:
        elapsed = runner.startup_stage_timings.get(name)
        if name == "worker_process_started":
            elapsed = runner.startup_stage_timings.get("worker_process_creation")
        events.append({"event": name, "elapsed_seconds": elapsed,
                       "observed_seconds": round(time.perf_counter() - started, 3)})
        if name == "input_ready":
            first_audio.set()

    def poll() -> str | None:
        return "quit" if first_audio.is_set() else None

    try:
        result = runner.listen_once(on_event=on_event, on_poll=poll)
    except (StageWorkerError, OSError, RuntimeError) as exc:
        print(json.dumps({"ready": False, "device": device.name,
                          "events": events, "error": f"{type(exc).__name__}: {exc}"}))
        return 1

    print(json.dumps({
        "ready": first_audio.is_set(),
        "device": {"id": device.index, "name": device.name, "host_api": device.host_api,
                   "supported_sample_rates": device.supported_sample_rates},
        "events": events,
        "worker_stage_elapsed_seconds": runner.startup_stage_timings,
        "worker_creation_seconds": runner.startup_stage_timings.get("worker_process_creation"),
        "worker_result": result.get("control"),
        "audio_saved": False,
        "total_seconds": round(time.perf_counter() - started, 3),
    }, ensure_ascii=False))
    return 0 if first_audio.is_set() else 1


if __name__ == "__main__":
    raise SystemExit(main())
