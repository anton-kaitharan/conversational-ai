"""The shared Fish builder preserves the existing on-wire request bodies."""
import json

from santa.tts.fish_audio import VOICE_ID, serialize_tts_request


def test_buffered_and_streaming_match_existing_json_serialization():
    text = "Hello, Olaf! \u2603"
    assert serialize_tts_request(text, VOICE_ID) == json.dumps(
        {'text': text, 'reference_id': VOICE_ID, 'format': 'wav'}).encode('utf-8')
    assert serialize_tts_request(text, VOICE_ID, streaming=True) == json.dumps(
        {'text': text, 'reference_id': VOICE_ID, 'format': 'pcm', 'sample_rate': 44100}
    ).encode('utf-8')
