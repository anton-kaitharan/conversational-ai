"""Optional WebRTC-only speech classification using the shared endpoint lifecycle."""
from __future__ import annotations

import math
import struct
from array import array

from santa.audio.endpoint import EndpointConfig, EnergyEndpoint


def pcm16_frame(frame: array) -> bytes:
    if len(frame) != 320 or any(not math.isfinite(x) for x in frame):
        raise ValueError('Expected 320 finite samples at 16 kHz')
    return struct.pack('<320h', *(max(-32768, min(32767, round(x * 32768))) for x in frame))


class WebRTCEndpoint(EnergyEndpoint):
    def __init__(self, config: EndpointConfig = EndpointConfig(), *, mode: int = 2) -> None:
        if type(mode) is not int or mode not in range(4):
            raise ValueError('WebRTC mode must be 0, 1, 2 or 3')
        import webrtcvad
        self.mode = mode
        self._vad_type = webrtcvad.Vad
        super().__init__(config)

    def reset(self) -> None:
        super().reset()
        self._vad = self._vad_type(self.mode)

    def classify(self, frame: array, rms: float, threshold: float) -> bool:
        return bool(self._vad.is_speech(pcm16_frame(frame), 16000))
