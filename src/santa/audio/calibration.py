"""Shared microphone calibration calculations."""

import math


def calibration_levels(raw_noise: float, raw_speech: float) -> tuple[float, float, float]:
    separation_db = 20 * math.log10(max(raw_speech, 1e-9) / max(raw_noise, 1e-9))
    gain = min(4.0, max(0.1, 0.03 / max(raw_speech, 1e-9)))
    speech_target = raw_speech * gain
    threshold = min(0.05, max(0.0001, min(speech_target * 0.5,
                                       max(raw_noise * gain * 2.5, speech_target * 0.12))))
    return separation_db, gain, threshold
