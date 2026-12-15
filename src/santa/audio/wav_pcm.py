"""Small in-memory PCM WAV helpers."""

import io
import wave

SAMPLE_RATE = 16_000


def wav_from_pcm(samples: bytes) -> bytes:
    """Wrap mono little-endian PCM16 at 16 kHz in a WAV container."""
    if not samples or len(samples) % 2:
        raise ValueError("Audio must contain complete 16-bit PCM samples")
    result = io.BytesIO()
    with wave.open(result, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SAMPLE_RATE)
        out.writeframes(samples)
    return result.getvalue()
