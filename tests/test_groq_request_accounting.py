"""Exact serialized request accounting for offline provider integration."""
import json

from santa.dialogue.groq import Config, prepare_request, serialize_request


def test_prepared_request_accounts_for_system_history_and_unicode():
    config = Config('synthetic-key', max_completion_tokens=128)
    messages = [{'role': 'system', 'content': 'rules'},
                {'role': 'assistant', 'content': 'Hello!'},
                {'role': 'user', 'content': 'Snowman \u2603'}]
    body, byte_count, tokens = prepare_request(config, messages)
    assert body == serialize_request(config, messages)
    assert byte_count == len(body) and tokens == 128
    assert json.loads(body)['messages'] == messages
