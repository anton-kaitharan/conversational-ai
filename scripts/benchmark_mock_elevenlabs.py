"""Resource-safe benchmark of chunked ElevenLabs-shaped PCM with no service requests."""

from __future__ import annotations

import ctypes
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from santa.dialogue.resources import memory_status  # noqa: E402
from santa.tts.mock_stream import speak_mock_stream  # noqa: E402


class _NullOutput:
    def __init__(self, **_kwargs):
        pass

    def start(self):
        pass

    def write(self, _chunk):
        pass

    def stop(self):
        pass

    def close(self):
        pass


def _process_working_set() -> tuple[int | None, int | None]:
    if sys.platform != "win32":
        return None, None
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    values = Counters()
    values.cb = ctypes.sizeof(values)
    kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True)
    psapi = ctypes.WinDLL("psapi.dll", use_last_error=True)
    kernel.GetCurrentProcess.argtypes = []
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD,
    ]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    ok = psapi.GetProcessMemoryInfo(
        kernel.GetCurrentProcess(), ctypes.byref(values), values.cb,
    )
    return (int(values.WorkingSetSize), int(values.PeakWorkingSetSize)) if ok else (None, None)


def _gpu_snapshot() -> tuple[int, int] | None:
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=2, check=True,
        )
        used, total = (int(value.strip()) for value in result.stdout.splitlines()[0].split(",", 1))
        return used, total
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        return None


def main() -> int:
    turns = 20
    free = memory_status()
    gpu_start = _gpu_snapshot()
    started = time.perf_counter()
    rows = []
    free_samples = [free.available_gib] if free else []
    for _ in range(turns):
        rows.append(speak_mock_stream(
            output_device=None, on_audio_handoff=lambda: None,
            output_factory=_NullOutput,
            first_chunk_delay_seconds=0.15, chunk_count=6, frames_per_chunk=1024,
        ))
        current = memory_status()
        if current:
            free_samples.append(current.available_gib)
    elapsed = time.perf_counter() - started
    current_ws, peak_ws = _process_working_set()
    after = memory_status()
    gpu_end = _gpu_snapshot()
    warm_rows = rows[1:]
    report = {
        "mode": "mock ElevenLabs-shaped silent PCM; null output; zero network requests; no ML imports",
        "turns": turns,
        "cold_mock_ttfa_seconds": rows[0]["first_audio_seconds"],
        "cold_mock_stream_total_seconds": rows[0]["synthesis_seconds"],
        "warm_median_mock_ttfa_seconds": statistics.median(float(row["first_audio_seconds"]) for row in warm_rows),
        "warm_median_mock_stream_total_seconds": statistics.median(float(row["synthesis_seconds"]) for row in warm_rows),
        "warm_median_mock_rtf": statistics.median(float(row["real_time_factor"]) for row in warm_rows),
        "elapsed_seconds": elapsed,
        "system_available_ram_before_gib": free.available_gib if free else None,
        "system_available_ram_after_gib": after.available_gib if after else None,
        "minimum_sampled_available_ram_gib": min(free_samples, default=None),
        "process_working_set_mib": current_ws / 1024**2 if current_ws else None,
        "process_peak_working_set_mib": peak_ws / 1024**2 if peak_ws else None,
        "requests": sum(int(row["api_request_count"]) for row in rows),
        "gpu_memory_used_start_end_mib": [gpu_start[0], gpu_end[0]] if gpu_start and gpu_end else None,
        "gpu_memory_total_mib": gpu_end[1] if gpu_end else None,
        "gpu_models_loaded": 0,
        "limitations": "Synthetic silence and null sink measure Python/stream plumbing only; not ElevenLabs, device, Qwen, or end-to-end latency.",
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
