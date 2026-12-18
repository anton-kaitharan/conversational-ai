"""Local FastAPI control surface. Live cloud providers are deliberately disabled."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from collections.abc import Callable, Sequence
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field

from santa.cloud_dashboard.controller import SessionController

DEV_PORTS = (3000, 3001)


class AudioConfig(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    input_device: int | None = Field(default=None, ge=0)
    output_device: int | None = Field(default=None, ge=0)
    gain: float = Field(default=1.0, ge=.1, le=4)
    cached_playback: bool = False
    mode: Literal['mock', 'live'] = 'mock'
    engine: Literal['sequential', 'speculative_streaming'] = 'sequential'
    capture_mode: Literal['manual', 'automatic', 'cloud_wake_mock'] = 'manual'


class CaptureAction(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    action: Literal['start', 'finish']
    generation: int = Field(ge=0)
    capture_id: str | None = Field(default=None, pattern=r'^[0-9a-f]{32}$')


class MockWakeRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    phrase: Literal['Hi Olaf', 'Hey Olaf']


def create_app(controller: SessionController | None = None, *,
               shutdown_hooks: Sequence[Callable[[], Any]] = (), port: int = 8766) -> FastAPI:
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('Dashboard port must be between 1 and 65535')
    control = controller or SessionController()
    origins = {f'http://{host}:{allowed_port}' for allowed_port in (*DEV_PORTS, port)
               for host in ('127.0.0.1', 'localhost')}
    hosts = {f'{host}:{port}' for host in ('127.0.0.1', 'localhost')} | {'testserver'}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        try:
            await asyncio.to_thread(control.shutdown)
        finally:
            failures = []
            for hook in shutdown_hooks:
                try:
                    result = hook()
                    if asyncio.iscoroutine(result):
                        await result
                except Exception as exc:
                    failures.append(type(exc).__name__)
            if failures:
                raise RuntimeError('One or more local dashboard fixture resources failed to close')

    app = FastAPI(title='Olaf local control', lifespan=lifespan)
    app.state.control = control

    @app.middleware('http')
    async def security(request: Request, call_next):
        from starlette.responses import JSONResponse
        if request.headers.get('host', '') not in hosts:
            return JSONResponse({'detail': 'Invalid host'}, status_code=403)
        origin = request.headers.get('origin')
        if origin is not None and origin not in origins:
            return JSONResponse({'detail': 'Invalid origin'}, status_code=403)
        if request.method not in ('GET', 'HEAD', 'OPTIONS') and (origin not in origins or
                not request.headers.get('content-type', '').lower().startswith('application/json')):
            return JSONResponse({'detail': 'Local origin and JSON required'}, status_code=403)
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        if origin in origins:
            response.headers['Access-Control-Allow-Origin'] = origin
            response.headers['Vary'] = 'Origin'
        return response

    @app.options('/{path:path}')
    async def preflight(path: str):
        from starlette.responses import Response
        return Response(status_code=204, headers={'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
                                                    'Access-Control-Allow-Headers': 'Content-Type'})

    @app.get('/api/status')
    def status(): return control.snapshot()

    @app.get('/api/config')
    def config():
        from santa.cloud_dashboard.live_config import configuration_status
        live_status = configuration_status()
        live_status['live_enabled'] = control._live_factory is not None
        return {'audio': control.config(), 'mode': control.config()['mode'],
                'capture': control.config()['capture_mode'], 'playback': 'buffered',
                'engine': control.config()['engine'],
                'inactivity_timeout_seconds': control._inactivity_timeout_seconds,
                'handsfree_mock_available': control.snapshot()['mock_wake_available'],
                'cloud_wake_mock_available': control.snapshot()['cloud_wake_mock_available'],
                'engine_options': control.snapshot()['engine_options'],
                'engine_capabilities': control.snapshot()['engine_capabilities'],
                'providers': {'stt': 'Groq whisper-large-v3-turbo', 'llm': 'Groq openai/gpt-oss-20b',
                              'tts': 'Fish Audio s3-pro-free'},
                'live_enabled': control._live_factory is not None, 'live_configuration': live_status}

    @app.get('/api/devices')
    def devices():
        try:
            import sounddevice as sd
            apis = sd.query_hostapis(); inputs = []; outputs = []
            for index, item in enumerate(sd.query_devices()):
                entry = {'id': index, 'name': str(item['name']), 'host_api': apis[item['hostapi']]['name']}
                if item['max_input_channels']: inputs.append(entry)
                if item['max_output_channels']: outputs.append(entry)
            return {'inputs': inputs, 'outputs': outputs}
        except Exception:
            raise HTTPException(503, 'Audio devices are unavailable') from None

    @app.get('/api/diagnostics')
    def diagnostics():
        from santa.stt.process_memory import peak_working_set_mib
        return {'process_peak_mib': peak_working_set_mib(),
                'budgets': 'Live use requires a separate authorized allowance',
                'provider_status': ('Live mode selected; requests require allowances' if control.config()['mode'] == 'live'
                                    else 'Mock providers; live readiness unverified')}

    @app.get('/api/budget')
    def budget():
        return {'application_allowance': control.budget_status(),
                'live_application_allowance': control.live_budget_status(),
                'provider_billing': 'Not measured; application reservations are not provider billing'}

    @app.get('/api/audio-check')
    def audio_check(): return control.audio_checks.snapshot()

    @app.post('/api/audio-check/{kind}')
    def start_audio_check(kind: str):
        try: return control.start_audio_check(kind)
        except (RuntimeError, ValueError) as exc: raise HTTPException(409, str(exc)) from None

    def operation(name: str):
        try: return getattr(control, name)()
        except (RuntimeError, ValueError) as exc: raise HTTPException(409, str(exc)) from None

    @app.post('/api/start')
    def start(): return operation('start')

    @app.post('/api/capture')
    def capture(body: CaptureAction):
        try: return control.capture(body.action, body.generation, body.capture_id)
        except (RuntimeError, ValueError) as exc: raise HTTPException(409, str(exc)) from None

    @app.post('/api/mock/wake')
    def mock_wake(body: MockWakeRequest):
        try: return control.simulate_mock_wake(body.phrase)
        except (RuntimeError, ValueError) as exc: raise HTTPException(409, str(exc)) from None

    @app.post('/api/reset')
    def reset(): return operation('reset')

    @app.post('/api/stop')
    def stop(): return operation('stop')

    @app.post('/api/config')
    def set_config(body: AudioConfig):
        try: return control.configure(body.model_dump(exclude_unset=True))
        except (RuntimeError, ValueError) as exc: raise HTTPException(409, str(exc)) from None

    @app.websocket('/api/events')
    async def events(socket: WebSocket):
        if socket.headers.get('host', '') not in hosts or socket.headers.get('origin') not in origins:
            await socket.close(code=1008); return
        await socket.accept()
        try:
            while True:
                await socket.send_json({**control.snapshot(), 'budget': control.live_budget_status(),
                                        'mock_budget': control.budget_status()})
                await asyncio.sleep(.5)
        except (WebSocketDisconnect, RuntimeError, OSError):
            pass
    exported = Path(__file__).resolve().parents[3] / 'frontend' / 'out'
    if exported.is_dir():
        from fastapi.staticfiles import StaticFiles
        app.mount('/', StaticFiles(directory=exported, html=True), name='frontend')
    return app


app = create_app()
