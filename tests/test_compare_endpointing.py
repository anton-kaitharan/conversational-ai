import array
import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location('compare_endpointing', Path(__file__).resolve().parents[1] / 'scripts' / 'compare_endpointing.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ComparisonTests(unittest.TestCase):
    def test_identical_frames_distinguish_pause_lengths(self):
        def frames(amplitude, count):
            return [array.array('f', [amplitude] * 320) for _ in range(count)]
        signal = frames(0.0002, 30) + frames(0.05, 25) + frames(0.0002, 40) + frames(0.05, 25) + frames(0.0002, 90)
        result = module.compare_frames(signal)
        self.assertEqual(len(result[600]['segments']), 2)
        self.assertEqual(len(result[1000]['segments']), 1)
        self.assertEqual(result[1000]['segments'][0]['quiet_run_ms'], 1000)
        self.assertEqual(len(result), 5)

    def test_silence_has_no_activation(self):
        signal = [array.array('f', [0.0002] * 320) for _ in range(200)]
        for result in module.compare_frames(signal).values():
            self.assertEqual(result['starts'], 0)
            self.assertEqual(result['segments'], [])


if __name__ == '__main__':
    unittest.main()
