import array
import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from santa.audio.endpoint import EndpointConfig
from santa.audio.webrtc_endpoint import WebRTCEndpoint, pcm16_frame
from santa.audio.cloud_session import CloudAudioSession, State


class WebRTCEndpointTests(unittest.TestCase):
    def test_pcm16_shape_clipping_and_finite(self):
        frame = array.array('f', [0] * 320)
        frame[0], frame[1] = 2, -2
        data = pcm16_frame(frame)
        self.assertEqual(len(data), 640)
        self.assertEqual(data[:4], b'\xff\x7f\x00\x80')
        frame[2] = float('nan')
        with self.assertRaises(ValueError):
            pcm16_frame(frame)

    @unittest.skipUnless(importlib.util.find_spec('webrtcvad'), 'optional WebRTC VAD is not installed')
    def test_invalid_modes_and_actual_silence(self):
        for mode in range(4):
            endpoint = WebRTCEndpoint(mode=mode)
            for _ in range(100):
                self.assertIsNone(endpoint.feed([0.0] * 320))
            self.assertFalse(endpoint.active)
        with self.assertRaises(ValueError):
            WebRTCEndpoint(mode=4)

    @unittest.skipUnless(importlib.util.find_spec('webrtcvad'), 'optional WebRTC VAD is not installed')
    def test_no_energy_gate_and_shared_lifecycle(self):
        endpoint = WebRTCEndpoint(EndpointConfig(min_rms=.1), mode=1)
        with patch.object(endpoint, 'classify', side_effect=[True] * 15 + [False] * 60):
            result = None
            for _ in range(75):
                result = endpoint.feed([0.0001] * 320) or result
        self.assertIsNotNone(result)
        session = CloudAudioSession(endpoint=endpoint)
        token = session.start()
        session.state = State.SPEAKING
        self.assertIsNone(session.feed([.2] * 320))
        self.assertTrue(session.playback_complete(token))
        self.assertEqual(session.state, State.COOLDOWN)
        session.stop()


if __name__ == '__main__':
    unittest.main()
