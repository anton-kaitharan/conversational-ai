"""One-use authorization immediately before a provider submission.

The production allowlist is exact and requires an explicit execution permit
and a matching live-scope capability. This is not a sandbox for Python code.
"""
from __future__ import annotations

import hmac
import json
from email import policy
from email.parser import BytesParser
import urllib.request
from pathlib import Path

from santa.cloud_dashboard.budget import BudgetLedger
from santa.cloud_dashboard import network_guard

_REMOTE = {'stt': 'https://api.groq.com/openai/v1/audio/transcriptions',
           'llm': 'https://api.groq.com/openai/v1/chat/completions',
           'tts': 'https://api.fish.audio/v1/tts'}



class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


class BoundOpener:
    """Claim an exact request binding once, then submit through a fixed opener."""

    def __init__(self, binding, provider: str, endpoint: str):
        self.binding, self.provider, self.endpoint = binding, provider, endpoint

    def check_destination(self, url):
        if url != self.endpoint: raise RuntimeError('Request destination does not match authorization')
        remote_enabled = len(self.binding) == 4 and self.binding[3] is True
        if not (remote_enabled and _REMOTE.get(self.provider) == url):
            network_guard.require_loopback(url)

    def __call__(self, request, timeout):
        self.check_destination(request.full_url)
        if request.full_url != self.endpoint or request.get_method() != 'POST':
            raise RuntimeError('Request destination does not match authorization')
        payload = _request_binding(self.provider, self.endpoint, request)
        path, capability, ledger_timeout = self.binding[:3]
        BudgetLedger(Path(path), timeout_seconds=ledger_timeout).claim_bound(
            capability, provider=self.provider, payload=payload)
        return urllib.request.build_opener(_NoRedirect()).open(request, timeout=timeout)


def _request_binding(provider, endpoint, request):
    """Derive the ledger binding from the actual outgoing request, not a callback."""
    from santa.cloud_dashboard.live_budget import fish_binding, stt_binding
    if not isinstance(request.data, bytes) or len(request.data) > 20 * 1024 * 1024:
        raise RuntimeError('Invalid request payload')
    content_type = request.get_header('Content-type', '')
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result: raise ValueError('Duplicate JSON field')
            result[key] = value
        return result
    try:
        if provider == 'llm':
            body = json.loads(request.data, object_pairs_hook=unique_object)
            if (content_type != 'application/json' or body.get('model') != 'openai/gpt-oss-20b'
                    or body.get('reasoning_effort') != 'low' or body.get('stream') is not True
                    or body.get('include_reasoning') is not False
                    or set(body) != {'model', 'messages', 'stream', 'stream_options', 'include_reasoning',
                                     'reasoning_effort', 'temperature', 'max_completion_tokens'}
                    or body.get('stream_options') != {'include_usage': True}
                    or type(body.get('max_completion_tokens')) is not int
                    or not 1 <= body['max_completion_tokens'] <= 512):
                raise ValueError
            return endpoint.encode('utf-8') + b'\0' + request.data
        if provider == 'tts':
            from santa.tts.fish_audio import MODEL_ID, VOICE_ID
            data = json.loads(request.data, object_pairs_hook=unique_object)
            streaming = data.get('format') == 'pcm'
            fields = {'text', 'reference_id', 'format'} | ({'sample_rate'} if streaming else set())
            if (content_type != 'application/json' or request.get_header('Model') != MODEL_ID
                    or set(data) != fields or data.get('reference_id') != VOICE_ID
                    or not isinstance(data.get('text'), str) or not data['text'].strip()
                    or data.get('format') not in ('wav', 'pcm')
                    or (streaming and data.get('sample_rate') != 44100)):
                raise ValueError
            canonical = {'text': data['text'], 'reference_id': VOICE_ID, 'format': data['format']}
            if streaming: canonical['sample_rate'] = 44100
            if not hmac.compare_digest(json.dumps(canonical).encode('utf-8'), request.data): raise ValueError
            return fish_binding(data['text'], VOICE_ID, MODEL_ID, streaming=streaming, endpoint=endpoint)
        if provider == 'stt':
            from santa.stt.groq import GroqSTTConfig, multipart
            prefix = 'multipart/form-data; boundary='
            if not content_type.startswith(prefix): raise ValueError
            boundary = content_type[len(prefix):]
            message = BytesParser(policy=policy.default).parsebytes(
                ('Content-Type: ' + content_type + '\r\nMIME-Version: 1.0\r\n\r\n').encode() + request.data)
            if not message.is_multipart(): raise ValueError
            fields = {}
            for part in message.iter_parts():
                name = part.get_param('name', header='content-disposition')
                if name not in ('model', 'response_format', 'language', 'prompt', 'file') or name in fields:
                    raise ValueError
                fields[name] = part.get_payload(decode=True)
            if fields.get('response_format') != b'json' or not isinstance(fields.get('file'), bytes):
                raise ValueError
            config = GroqSTTConfig('x', fields['model'].decode(), fields.get('language', b'').decode(),
                                   fields.get('prompt', b'').decode())
            config.validate()
            expected, expected_type = multipart(fields['file'], config, boundary=boundary)
            if expected_type != content_type or not hmac.compare_digest(expected, request.data): raise ValueError
            return stt_binding(fields['file'], config, endpoint)
    except (ValueError, TypeError, KeyError, UnicodeError, AttributeError):
        raise RuntimeError('Request payload does not match authorization') from None
    raise RuntimeError('Unsupported provider')


def require_authorized_destination(url: str, opener) -> None:
    if type(opener) is BoundOpener:
        opener.check_destination(url)
    else:
        network_guard.require_loopback(url)
