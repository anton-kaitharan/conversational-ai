"""Injected openers cannot bypass the current loopback-only restriction."""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from santa.stt.groq import Budget, GroqSTT, GroqSTTConfig, wav_from_pcm
from santa.dialogue.groq import Config, Session
from santa.tts.fish_audio import FishAudioClient


class TransportAuthorizationGaps(unittest.TestCase):
    def test_stt_injected_opener_must_not_run_without_authorization(self):
        opener = Mock(side_effect=RuntimeError('fixture stopped'))
        with self.assertRaisesRegex(RuntimeError, 'only loopback'):
            GroqSTT(GroqSTTConfig('fake'), Budget(1, 1, 10), opener=opener).transcribe(wav_from_pcm(b'\0\0' * 16000))
        opener.assert_not_called()

    def test_llm_injected_opener_must_not_run_without_authorization(self):
        opener = Mock(side_effect=RuntimeError('fixture stopped'))
        with self.assertRaisesRegex(RuntimeError, 'only loopback'):
            Session(Config('fake'), opener=opener).respond('Hello')
        opener.assert_not_called()

    def test_fish_injected_opener_must_not_run_without_authorization(self):
        opener = Mock(side_effect=RuntimeError('fixture stopped'))
        with self.assertRaisesRegex(RuntimeError, 'only loopback'):
            FishAudioClient('fake', opener=opener).synthesize('Hello')
        opener.assert_not_called()


if __name__ == '__main__': unittest.main()
