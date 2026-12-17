"""Standalone accounted streaming session lifecycle, loopback only."""
import asyncio
import json
import threading

import pytest

from websockets.asyncio.server import serve

from santa.speculation.accounted_flux import make_accounted_flux
from santa.speculation.contracts import CancellationToken
from santa.speculation.deepgram_flux import FluxConfig
from santa.speculation.session_runner import StreamingSessionRunner
from santa.speculation.stream_budget import StreamBudget
from santa.speculation.websocket_transport import DeepgramWebSocketTransport
from test_coordinator_fish_authorization import setup, wav
from test_coordinator_groq_authorization import response


async def _make_live_mock_runner(tmp_path, port, *, fish_provider=None, llm_provider=None):
    fish_calls, llm_calls = [], []
    fish_function = fish_provider or (lambda _request: wav())
    llm_function = llm_provider or (lambda _request: response())
    ledger, llm_id, tts_id, coordinator, playback = setup(tmp_path, fish_function)
    coordinator._fish_fake = lambda request: (fish_calls.append(request),
        fish_function(request))[1]
    coordinator._groq_fake = lambda request: (llm_calls.append(request),
        llm_function(request))[1]
    turn_id, generation = await coordinator.begin_turn()
    stt_id = ledger.authorize(scope='mock', provider='stt', requests=1,
        input_units=1000, output_units=10000, confirmed=True)
    config = FluxConfig(endpoint=f'ws://127.0.0.1:{port}/v2/listen')
    budget = StreamBudget(ledger)
    capability = budget.reserve(stt_id, session=turn_id, generation=generation,
        max_audio_ms=1000, max_bytes=32000, max_lifetime_ms=5000,
        destination=config.websocket_url(), model=config.model)
    stream = make_accounted_flux(transport=DeepgramWebSocketTransport(), budget=budget,
        capability=capability, session=turn_id, generation=generation,
        current_generation=lambda: generation, api_key='dummy-loopback-key', config=config)
    runner = StreamingSessionRunner(coordinator, stream)
    return ledger, llm_id, tts_id, coordinator, playback, llm_calls, fish_calls, runner, turn_id, generation


async def _send_one_frame_and_eager(runner, turn_id, generation):
    await runner.start()
    await runner.submit_pcm(b'\0\0' * 1280, generation=generation)
    await runner.finish_audio(generation=generation)


def _flux_event(sequence, event, text='hello'):
    return json.dumps({'type': 'TurnInfo', 'sequence_id': sequence,
        'turn_index': 0, 'event': event, 'transcript': text})


def test_accounted_runner_commits_one_authorized_loopback_turn(tmp_path):
    async def scenario():
        llm_calls, fish_calls, server_audio = [], [], []
        draft_ready = asyncio.Event()
        ledger, llm_id, tts_id, coordinator, playback = setup(
            tmp_path, lambda request: (fish_calls.append(request), wav())[1])
        coordinator._groq_fake = lambda request: (llm_calls.append(request), response())[1]
        turn_id, generation = await coordinator.begin_turn()
        stt_id = ledger.authorize(scope='mock', provider='stt', requests=1,
            input_units=1000, output_units=10000, confirmed=True)

        async def flux_server(socket):
            while True:
                message = await socket.recv()
                if isinstance(message, bytes):
                    server_audio.append(message)
                elif json.loads(message)['type'] == 'ForceEndTurn':
                    break
            await socket.send(json.dumps({'type': 'Connected', 'sequence_id': 0}))
            await socket.send(json.dumps({'type': 'TurnInfo', 'sequence_id': 1,
                'turn_index': 0, 'event': 'EagerEndOfTurn', 'transcript': 'hello'}))
            await coordinator.wait_for_draft()
            draft_ready.set()
            await socket.send(json.dumps({'type': 'TurnInfo', 'sequence_id': 2,
                'turn_index': 0, 'event': 'EndOfTurn', 'transcript': 'hello'}))
            assert json.loads(await socket.recv()) == {'type': 'CloseStream'}

        async with serve(flux_server, '127.0.0.1', 0, compression=None) as server:
            port = server.sockets[0].getsockname()[1]
            config = FluxConfig(endpoint=f'ws://127.0.0.1:{port}/v2/listen')
            budget = StreamBudget(ledger)
            capability = budget.reserve(stt_id, session=turn_id, generation=generation,
                max_audio_ms=1000, max_bytes=32000, max_lifetime_ms=5000,
                destination=config.websocket_url(), model=config.model)
            stream = make_accounted_flux(transport=DeepgramWebSocketTransport(),
                budget=budget, capability=capability, session=turn_id, generation=generation,
                current_generation=lambda: generation, api_key='dummy-loopback-key', config=config)
            runner = StreamingSessionRunner(coordinator, stream)
            await runner.start()
            pcm = b'\x00\x00' * 1280
            await runner.submit_pcm(pcm, generation=generation)
            await runner.finish_audio(generation=generation)
            await runner.wait_complete(timeout=3)
            assert draft_ready.is_set()

        assert server_audio == [pcm]
        assert len(llm_calls) == len(fish_calls) == len(playback.handoffs) == 1
        assert len(coordinator.history) == 1
        assert coordinator.history[0].user_text == 'hello'
        assert ledger.status(llm_id)['used_requests'] == 1
        assert ledger.status(tts_id)['used_requests'] == 1
        assert runner.buffer_bytes == 0
        assert stream._transport_closed
        assert runner._reader.done() and runner._writer.done()
    asyncio.run(scenario())


def test_runner_rejects_stale_generation_and_overflow_cleans_up(tmp_path):
    async def scenario():
        ledger, _llm_id, _tts_id, coordinator, _playback = setup(tmp_path, lambda _r: wav())
        turn_id, generation = await coordinator.begin_turn()
        stt_id = ledger.authorize(scope='mock', provider='stt', requests=1,
            input_units=1000, output_units=10000, confirmed=True)
        config = FluxConfig(endpoint='ws://127.0.0.1:1/v2/listen')
        budget = StreamBudget(ledger)
        capability = budget.reserve(stt_id, session=turn_id, generation=generation,
            max_audio_ms=1000, max_bytes=32000, max_lifetime_ms=5000,
            destination=config.websocket_url(), model=config.model)
        stream = make_accounted_flux(transport=DeepgramWebSocketTransport(), budget=budget,
            capability=capability, session=turn_id, generation=generation,
            current_generation=lambda: generation, api_key='dummy-loopback-key', config=config)
        runner = StreamingSessionRunner(coordinator, stream, queue_frames=1)
        with __import__('pytest').raises(RuntimeError, match='stale'):
            await runner.submit_pcm(b'\0\0' * 1280, generation=generation + 1)
        await runner.submit_pcm(b'\0\0' * 1280, generation=generation)
        with __import__('pytest').raises(RuntimeError, match='queue is full'):
            await runner.submit_pcm(b'\0\0' * 1280, generation=generation)
        assert runner._closed and runner.buffer_bytes == 0
        assert coordinator.state.status.value == 'cancelled'
    asyncio.run(scenario())


@pytest.mark.parametrize('stage', ['groq', 'fish'])
def test_runner_stop_during_provider_work_discards_late_result(tmp_path, stage):
    async def scenario():
        provider_started, provider_release, provider_finished = (
            threading.Event(), threading.Event(), threading.Event())

        def blocked_llm(_request):
            provider_started.set()
            provider_release.wait(3)
            provider_finished.set()
            return response()

        def blocked_fish(_request):
            provider_started.set()
            provider_release.wait(3)
            provider_finished.set()
            return wav()

        async def server(socket):
            while True:
                message = await socket.recv()
                if isinstance(message, str) and json.loads(message)['type'] == 'ForceEndTurn':
                    break
            await socket.send(json.dumps({'type': 'Connected', 'sequence_id': 0}))
            await socket.send(_flux_event(1, 'EagerEndOfTurn'))
            await socket.wait_closed()

        async with serve(server, '127.0.0.1', 0, compression=None) as ws_server:
            port = ws_server.sockets[0].getsockname()[1]
            ledger, llm_id, tts_id, coordinator, playback, llm_calls, fish_calls, runner, turn, gen = \
                await _make_live_mock_runner(tmp_path, port,
                    llm_provider=blocked_llm if stage == 'groq' else None,
                    fish_provider=blocked_fish if stage == 'fish' else None)
            await _send_one_frame_and_eager(runner, turn, gen)
            assert await asyncio.to_thread(provider_started.wait, 2)
            await asyncio.wait_for(runner.stop(reason=f'test_cancel_{stage}'), 1.0)
            provider_release.set()
            assert await asyncio.to_thread(provider_finished.wait, 2)
            assert runner._reader.done() and runner._writer.done()
            turn_state = coordinator._turn
            assert turn_state.draft.task.done()
            assert not playback.handoffs and coordinator.history == ()
            assert ledger.status(llm_id)['used_requests'] == 1
            assert ledger.status(tts_id)['used_requests'] == (1 if stage == 'fish' else 0)
            assert len(llm_calls) == 1
            assert len(fish_calls) == (1 if stage == 'fish' else 0)
            assert runner.buffer_bytes == 0 and runner.stream._transport_closed
            snapshot = coordinator._budget.capacity_snapshot()
            assert snapshot['llm']['protected_requests'] == 0
            assert snapshot['tts']['protected_requests'] == 0
            assert turn_state.status.value == 'cancelled'
    asyncio.run(scenario())


def test_runner_stop_while_awaiting_authoritative_commit_is_bounded(tmp_path):
    async def scenario():
        llm_started, provider_release, provider_finished = (
            threading.Event(), threading.Event(), threading.Event())
        allow_eot = asyncio.Event()

        def blocked_llm(_request):
            llm_started.set()
            provider_release.wait(3)
            provider_finished.set()
            return response()

        async def server(socket):
            while True:
                message = await socket.recv()
                if isinstance(message, str) and json.loads(message)['type'] == 'ForceEndTurn':
                    break
            await socket.send(json.dumps({'type': 'Connected', 'sequence_id': 0}))
            await socket.send(_flux_event(1, 'EagerEndOfTurn'))
            await allow_eot.wait()
            await socket.send(_flux_event(2, 'EndOfTurn'))
            await socket.wait_closed()

        async with serve(server, '127.0.0.1', 0, compression=None) as ws_server:
            port = ws_server.sockets[0].getsockname()[1]
            ledger, llm_id, tts_id, coordinator, playback, _llm_calls, _fish_calls, runner, turn, gen = \
                await _make_live_mock_runner(tmp_path, port, llm_provider=blocked_llm)
            await _send_one_frame_and_eager(runner, turn, gen)
            assert await asyncio.to_thread(llm_started.wait, 2)
            allow_eot.set()
            await asyncio.wait_for(runner._reader, 2)
            turn_state = coordinator._turn
            assert turn_state.eot_task is not None and not turn_state.eot_task.done()
            waiting = asyncio.create_task(runner.wait_complete(timeout=8))
            await asyncio.wait_for(runner._terminal_waiting.wait(), 1)
            await asyncio.wait_for(runner.stop(reason='stop_during_commit'), 1.0)
            with pytest.raises(RuntimeError, match='Flux turn did not complete'):
                await asyncio.wait_for(waiting, 1.0)
            provider_release.set()
            assert await asyncio.to_thread(provider_finished.wait, 2)
            assert turn_state.eot_task.done() and turn_state.draft.task.done()
            assert not playback.handoffs and coordinator.history == ()
            assert ledger.status(llm_id)['used_requests'] == 1
            assert ledger.status(tts_id)['used_requests'] == 0
            snapshot = coordinator._budget.capacity_snapshot()
            assert snapshot['llm']['protected_requests'] == 0
            assert snapshot['tts']['protected_requests'] == 0
            assert runner.buffer_bytes == 0 and runner.stream._transport_closed
            assert runner._reader.done() and runner._writer.done()
    asyncio.run(scenario())


def test_runner_disconnect_before_authoritative_eot_invalidates_speculation(tmp_path):
    async def scenario():
        llm_started, provider_release, provider_finished = (
            threading.Event(), threading.Event(), threading.Event())
        disconnect = asyncio.Event()

        def blocked_llm(_request):
            llm_started.set()
            provider_release.wait(3)
            provider_finished.set()
            return response()

        async def server(socket):
            while True:
                message = await socket.recv()
                if isinstance(message, str) and json.loads(message)['type'] == 'ForceEndTurn':
                    break
            await socket.send(json.dumps({'type': 'Connected', 'sequence_id': 0}))
            await socket.send(_flux_event(1, 'EagerEndOfTurn'))
            await disconnect.wait()
            await socket.close(code=1011, reason='synthetic_disconnect')

        async with serve(server, '127.0.0.1', 0, compression=None) as ws_server:
            port = ws_server.sockets[0].getsockname()[1]
            ledger, llm_id, tts_id, coordinator, playback, llm_calls, fish_calls, runner, turn, gen = \
                await _make_live_mock_runner(tmp_path, port, llm_provider=blocked_llm)
            await _send_one_frame_and_eager(runner, turn, gen)
            assert await asyncio.to_thread(llm_started.wait, 2)
            disconnect.set()
            with pytest.raises(RuntimeError, match='Flux turn did not complete'):
                await asyncio.wait_for(runner.wait_complete(timeout=3), 4)
            provider_release.set()
            assert await asyncio.to_thread(provider_finished.wait, 2)
            assert runner._reader.done() and runner._writer.done()
            assert runner.stream._transport_closed and runner.buffer_bytes == 0
            assert coordinator.state.status.value == 'failed'
            assert coordinator.state.reason_code in {'stream_closed', 'stream_failure'}
            assert not playback.handoffs and coordinator.history == ()
            assert len(llm_calls) == 1 and len(fish_calls) == 0
            assert ledger.status(llm_id)['used_requests'] == 1
            assert ledger.status(tts_id)['used_requests'] == 0
            snapshot = coordinator._budget.capacity_snapshot()
            assert snapshot['llm']['protected_requests'] == 0
            assert snapshot['tts']['protected_requests'] == 0
    asyncio.run(scenario())


def test_runner_propagates_pending_commit_task_failure(tmp_path):
    async def scenario():
        llm_started, provider_release, provider_finished = (
            threading.Event(), threading.Event(), threading.Event())
        allow_eot = asyncio.Event()

        def blocked_llm(_request):
            llm_started.set()
            provider_release.wait(3)
            provider_finished.set()
            return response()

        async def server(socket):
            while True:
                message = await socket.recv()
                if isinstance(message, str) and json.loads(message)['type'] == 'ForceEndTurn':
                    break
            await socket.send(json.dumps({'type': 'Connected', 'sequence_id': 0}))
            await socket.send(_flux_event(1, 'EagerEndOfTurn'))
            await allow_eot.wait()
            await socket.send(_flux_event(2, 'EndOfTurn'))
            await socket.wait_closed()

        async with serve(server, '127.0.0.1', 0, compression=None) as ws_server:
            port = ws_server.sockets[0].getsockname()[1]
            ledger, llm_id, tts_id, coordinator, playback, llm_calls, fish_calls, runner, turn, gen = \
                await _make_live_mock_runner(tmp_path, port, llm_provider=blocked_llm)
            await _send_one_frame_and_eager(runner, turn, gen)
            assert await asyncio.to_thread(llm_started.wait, 2)
            allow_eot.set()
            await asyncio.wait_for(runner._reader, 2)
            assert coordinator._turn.eot_task is not None

            async def broken_commit(*_args):
                raise RuntimeError('synthetic_commit_failure')

            coordinator._finalize_eot = broken_commit
            provider_release.set()
            assert await asyncio.to_thread(provider_finished.wait, 2)
            with pytest.raises(RuntimeError, match='synthetic_commit_failure'):
                await asyncio.wait_for(runner.wait_complete(timeout=3), 4)
            assert coordinator._turn.eot_task.done()
            assert not playback.handoffs and coordinator.history == ()
            assert len(llm_calls) == len(fish_calls) == 1
            assert ledger.status(llm_id)['used_requests'] == 1
            assert ledger.status(tts_id)['used_requests'] == 1
            assert runner._reader.done() and runner._writer.done()
            assert runner.stream._transport_closed and runner.buffer_bytes == 0
            snapshot = coordinator._budget.capacity_snapshot()
            assert snapshot['llm']['protected_requests'] == 0
            assert snapshot['tts']['protected_requests'] == 0
    asyncio.run(scenario())
