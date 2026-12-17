"""Measure a synthetic local Flux WebSocket turn; never contacts a provider."""
from __future__ import annotations

import asyncio
import ctypes
import json
import os
import statistics
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from types import SimpleNamespace

from websockets.asyncio.server import serve

from santa.cloud_dashboard.budget import BudgetLedger
from santa.speculation.accounted_flux import make_accounted_flux
from santa.speculation.accounted_session import AccountedSpeculationSession
from santa.speculation.contracts import CancellationToken
from santa.speculation.deepgram_flux import FluxConfig
from santa.speculation.stream_budget import StreamBudget
from santa.speculation.websocket_transport import DeepgramWebSocketTransport


def process_peak_rss_bytes() -> int | None:
    if os.name == 'nt':
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD),
                ('PeakWorkingSetSize', ctypes.c_size_t), ('WorkingSetSize', ctypes.c_size_t),
                ('QuotaPeakPagedPoolUsage', ctypes.c_size_t), ('QuotaPagedPoolUsage', ctypes.c_size_t),
                ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t), ('QuotaNonPagedPoolUsage', ctypes.c_size_t),
                ('PagefileUsage', ctypes.c_size_t), ('PeakPagefileUsage', ctypes.c_size_t)]

        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        handle = kernel32.GetCurrentProcess()
        if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return int(counters.PeakWorkingSetSize)
        return None
    import resource
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(value if sys.platform == 'darwin' else value * 1024)


async def run(iterations: int = 10) -> dict[str, object]:
    dispatch_samples: list[float] = []
    timing_samples: dict[str, list[float]] = {
        'constructor': [], 'connect_handshake': [], 'event_receive_and_mapping': [],
        'cleanup': [], 'cancel_to_cleanup': [], 'cpu': [],
    }
    metrics: dict[str, object] = {}
    frames_received = 0
    dispatched_total = 0
    coordinator_dispatch_total = 0
    peak_allocated = 0

    async def handler(socket):
        nonlocal frames_received
        while True:
            message = await socket.recv()
            if isinstance(message, bytes):
                frames_received += 1
                continue
            if message == '{"type": "ForceEndTurn"}':
                break
        await socket.send(json.dumps({'type': 'Connected', 'sequence_id': 0}))
        await socket.send(json.dumps({'type': 'TurnInfo', 'sequence_id': 1,
            'turn_index': 0, 'event': 'EndOfTurn', 'transcript': 'synthetic'}))
        await socket.recv()  # CloseStream

    async def idle_handler(socket):
        await socket.wait_closed()

    for _ in range(iterations):
        with tempfile.TemporaryDirectory() as directory:
            ledger = BudgetLedger(Path(directory) / 'bench.sqlite3')
            allowance = ledger.authorize(scope='mock', provider='stt', requests=2,
                input_units=2000, output_units=10000, confirmed=True)
            async with serve(handler, '127.0.0.1', 0, compression=None) as server:
                port = server.sockets[0].getsockname()[1]
                config = FluxConfig(endpoint=f'ws://127.0.0.1:{port}/v2/listen')
                budget = StreamBudget(ledger)
                cap = budget.reserve(allowance, session='bench', generation=1,
                    max_audio_ms=1000, max_bytes=32000, max_lifetime_ms=5000,
                    destination=config.websocket_url(), model=config.model)
                transport = DeepgramWebSocketTransport(operation_timeout=1, close_timeout=1)
                ctor_start = time.perf_counter()
                adapter = make_accounted_flux(transport=transport, budget=budget,
                    capability=cap, session='bench', generation=1,
                    current_generation=lambda: 1, api_key='synthetic', config=config)
                ctor_ms = (time.perf_counter() - ctor_start) * 1000
                tracemalloc.start()
                cpu_start = time.process_time()
                connect_start = time.perf_counter()
                await adapter.open(CancellationToken())
                connect_ms = (time.perf_counter() - connect_start) * 1000
                for _frame in range(iterations):
                    await adapter.send_audio(b'\0\0' * 1280, CancellationToken())
                await adapter.end_audio(CancellationToken())
                class DispatchSink:
                    state = SimpleNamespace(turn_id='bench', generation=1)

                    def __init__(self):
                        self.events = 0

                    async def handle_event(self, _event):
                        self.events += 1
                        return None

                session = AccountedSpeculationSession(DispatchSink(), adapter)
                event_start = time.perf_counter()
                delivery_delays_ns = []
                async for event in adapter.events():
                    delivered_ns = time.perf_counter_ns()
                    await session.dispatch(event)
                    delivery_delays_ns.append(time.perf_counter_ns() - delivered_ns)
                event_receive_ms = (time.perf_counter() - event_start) * 1000
                dispatch_count = len(delivery_delays_ns)
                dispatch_total_ns = sum(delivery_delays_ns)
                dispatch_max_ns = max(delivery_delays_ns, default=0)
                dispatch_mean_ms = dispatch_total_ns / max(1, dispatch_count) / 1_000_000
                dispatch_max_ms = dispatch_max_ns / 1_000_000
                cleanup_start = time.perf_counter()
                await adapter.close()
                cleanup_ms = (time.perf_counter() - cleanup_start) * 1000
                async with serve(idle_handler, '127.0.0.1', 0, compression=None) as cancel_server:
                    cancel_port = cancel_server.sockets[0].getsockname()[1]
                    cancel_config = FluxConfig(endpoint=f'ws://127.0.0.1:{cancel_port}/v2/listen')
                    cancel_cap = budget.reserve(allowance, session='bench-cancel', generation=1,
                        max_audio_ms=1000, max_bytes=32000, max_lifetime_ms=5000,
                        destination=cancel_config.websocket_url(), model=cancel_config.model)
                    cancel_adapter = make_accounted_flux(transport=DeepgramWebSocketTransport(
                        operation_timeout=1, close_timeout=1), budget=budget, capability=cancel_cap,
                        session='bench-cancel', generation=1, current_generation=lambda: 1,
                        api_key='synthetic', config=cancel_config)
                    await cancel_adapter.open(CancellationToken())
                    receive_started = asyncio.Event()
                    connection = cancel_adapter.transport.transport._connection
                    original_recv = connection.recv

                    async def blocked_receive():
                        receive_started.set()
                        return await original_recv()

                    connection.recv = blocked_receive
                    receive_task = asyncio.create_task(anext(cancel_adapter.events()))
                    await receive_started.wait()
                    cancel_start = time.perf_counter()
                    await cancel_adapter.cancel()
                    await asyncio.gather(receive_task, return_exceptions=True)
                    cancel_ms = (time.perf_counter() - cancel_start) * 1000
                cpu_seconds = time.process_time() - cpu_start
                _, allocated_this_iteration = tracemalloc.get_traced_memory()
                peak_allocated = max(peak_allocated, allocated_this_iteration)
                tracemalloc.stop()
                dispatch_samples.append(dispatch_mean_ms)
                timing_samples['constructor'].append(ctor_ms)
                timing_samples['connect_handshake'].append(connect_ms)
                timing_samples['event_receive_and_mapping'].append(event_receive_ms)
                timing_samples['cleanup'].append(cleanup_ms)
                timing_samples['cancel_to_cleanup'].append(cancel_ms)
                timing_samples['cpu'].append(cpu_seconds)
                dispatched_total += session.coordinator.events
                coordinator_dispatch_total += dispatch_count
                metrics = {
                    'process_peak_rss_bytes_since_start': process_peak_rss_bytes(),
                    'max_pcm_queue_bytes': max(int(metrics.get('max_pcm_queue_bytes', 0)),
                                               adapter.peak_pcm_buffer_bytes),
                    'provider_network': False,
                }
    summary = {f'{name}_median_ms': round(statistics.median(values), 3)
               for name, values in timing_samples.items()}
    summary.update({f'{name}_max_ms': round(max(values), 3)
                    for name, values in timing_samples.items()})
    summary.update({
        'event_delivery_to_coordinator_dispatch_median_ms': round(statistics.median(dispatch_samples), 6),
        'event_delivery_to_coordinator_dispatch_max_ms': round(max(dispatch_samples), 6),
        'event_delivery_to_coordinator_dispatch_total_ns': sum(
            round(value * 1_000_000) for value in dispatch_samples),
        'coordinator_dispatch_events': coordinator_dispatch_total,
        'dispatched_events': dispatched_total,
        'received_binary_frames': frames_received,
        'python_tracemalloc_peak_bytes': peak_allocated,
    })
    return {'iterations': iterations, **summary, **metrics}


if __name__ == '__main__':
    print(json.dumps(asyncio.run(run()), indent=2))
