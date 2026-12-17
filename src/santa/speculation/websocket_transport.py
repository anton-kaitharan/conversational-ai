"""Bounded Deepgram Flux WebSocket transport using the pinned websockets client."""
from __future__ import annotations

import asyncio
import ipaddress
import json
import ssl
from urllib.parse import parse_qs, urlsplit

from websockets.asyncio.client import connect as _Connect
from websockets.exceptions import ConnectionClosed

from santa.cloud_dashboard.budget import BudgetError
from .deepgram_flux import FLUX_MODEL_ENGLISH
from .stream_budget import StreamPermit


class _NoRedirectConnect(_Connect):
    """Reject every HTTP redirect instead of following another destination."""
    def process_redirect(self, exc: Exception) -> Exception:
        return exc


class DeepgramWebSocketTransport:
    """One authorized, non-reconnecting Flux socket with bounded operations.

    A concrete connection cannot be opened by calling `connect`; the accounted
    wrapper must pass the one-use permit returned by the durable ledger claim.
    Mock scope is restricted to literal loopback. Live scope is restricted to
    Deepgram's documented TLS endpoint.
    """

    def __init__(self, *, operation_timeout: float = 5.0,
                 close_timeout: float = 2.0, max_message_bytes: int = 64 * 1024):
        for value in (operation_timeout, close_timeout):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0.01 <= value <= 60:
                raise ValueError('WebSocket deadlines must be between 0.01 and 60 seconds')
        if type(max_message_bytes) is not int or not 2 <= max_message_bytes <= 1024 * 1024:
            raise ValueError('Invalid WebSocket message limit')
        self.operation_timeout = float(operation_timeout)
        self.close_timeout = float(close_timeout)
        self.max_message_bytes = max_message_bytes
        self._connection = None
        self._permit: StreamPermit | None = None
        self._closed = False

    async def connect(self, _url: str, _headers: dict[str, str]) -> None:
        raise BudgetError('Deepgram socket requires an accounted one-use authorization')

    async def connect_authorized(self, url: str, headers: dict[str, str], permit: StreamPermit) -> None:
        if self._connection is not None or self._closed or not isinstance(permit, StreamPermit):
            raise BudgetError('Deepgram socket is not available')
        if not permit.consume(url):
            raise BudgetError('Deepgram connection authorization is invalid or already used')
        _validate_destination(permit, url)
        if (set(headers) != {'Authorization'} or not isinstance(headers.get('Authorization'), str)
                or not headers['Authorization'].startswith('Token ')
                or len(headers['Authorization']) <= len('Token ')
                or '\r' in headers['Authorization'] or '\n' in headers['Authorization']):
            raise BudgetError('Deepgram authorization header is invalid')
        self._permit = permit
        parsed = urlsplit(url)
        try:
            # Explicitly disable environment proxy discovery. TLS verification is
            # left enabled with the platform trust store for all WSS connections.
            socket = _NoRedirectConnect(
                url,
                additional_headers=headers,
                user_agent_header='ConversationalOlaf/1.0',
                open_timeout=self.operation_timeout,
                ping_interval=20,
                ping_timeout=20,
                close_timeout=self.close_timeout,
                max_size=self.max_message_bytes,
                max_queue=16,
                write_limit=32 * 1024,
                compression=None,
                proxy=None,
                ssl=ssl.create_default_context() if parsed.scheme == 'wss' else None,
            )
            self._connection = await asyncio.wait_for(socket, timeout=self.operation_timeout)
        except asyncio.CancelledError:
            self._closed = True
            raise
        except Exception:
            self._closed = True
            raise RuntimeError('Deepgram WebSocket connection failed') from None

    async def send_binary(self, data: bytes) -> None:
        connection = self._require_connection()
        if not isinstance(data, bytes) or not data or len(data) > 2560 or len(data) % 2:
            raise BudgetError('Invalid Flux PCM16 frame')
        await self._operation(connection.send(data))

    async def send_text(self, data: str) -> None:
        connection = self._require_connection()
        try:
            value = json.loads(data)
        except (TypeError, json.JSONDecodeError):
            raise BudgetError('Invalid Flux control message') from None
        if value not in ({'type': 'ForceEndTurn'}, {'type': 'CloseStream'}):
            raise BudgetError('Unsupported Flux control message')
        await self._operation(connection.send(data))

    async def receive(self) -> str | bytes | None:
        connection = self._require_connection()
        try:
            return await self._operation(connection.recv())
        except ConnectionClosed:
            return None

    def _require_connection(self):
        if self._closed or self._connection is None:
            raise RuntimeError('Deepgram WebSocket is closed')
        return self._connection

    async def _operation(self, awaitable):
        try:
            return await asyncio.wait_for(awaitable, timeout=self.operation_timeout)
        except asyncio.TimeoutError:
            await self.close()
            raise TimeoutError('Deepgram WebSocket operation timed out') from None

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        connection, self._connection = self._connection, None
        if connection is None:
            return
        try:
            await asyncio.wait_for(connection.close(), timeout=self.close_timeout)
        except asyncio.CancelledError:
            transport = getattr(connection, 'transport', None)
            if transport is not None:
                transport.abort()
            raise
        except Exception:
            transport = getattr(connection, 'transport', None)
            if transport is not None:
                transport.abort()
            raise RuntimeError('Deepgram WebSocket close timed out or failed') from None


def _validate_destination(permit: StreamPermit, url: str) -> None:
    parsed = urlsplit(url)
    query = parse_qs(parsed.query, keep_blank_values=True)
    if (parsed.path != '/v2/listen' or parsed.fragment or parsed.username or parsed.password
            or query.get('model') != [FLUX_MODEL_ENGLISH]
            or query.get('encoding') != ['linear16'] or query.get('sample_rate') != ['16000']):
        raise BudgetError('Flux endpoint configuration is invalid')
    if permit.scope == 'live':
        valid = parsed.scheme == 'wss' and parsed.hostname == 'api.deepgram.com' and parsed.port is None
    elif permit.scope == 'mock':
        try:
            valid = (parsed.scheme in {'ws', 'wss'} and parsed.port is not None
                     and parsed.hostname is not None
                     and ipaddress.ip_address(parsed.hostname).is_loopback)
        except ValueError:
            valid = False
    else:
        valid = False
    if not valid:
        raise BudgetError('Flux destination does not match authorization scope')
