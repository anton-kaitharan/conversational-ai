"""Exercise one already-cached Santa model with network downloads disabled."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

# Fail closed for Hugging Face assets if the selected model is absent locally.
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["HF_DATASETS_OFFLINE"] = "1"

from santa.dialogue.resources import require_memory  # noqa: E402


def _audio(path: Path):
    import numpy as np
    import soundfile as sf

    from santa.audio.capture import resample_mono

    data, rate = sf.read(path, dtype="float32", always_2d=False)
    if getattr(data, "ndim", 1) == 2:
        data = data.mean(axis=1, dtype=np.float32)
    return resample_mono(data, int(rate), 16_000)


def _run(args: argparse.Namespace) -> int:
    minimum = {"tts": 3.8, "asr": 3.0, "vad": 3.0, "llm": 3.5}[args.component]
    before = require_memory(minimum)
    print(f"RAM preflight: {before.available_gib:.2f} GiB free of {before.total_gib:.2f} GiB")

    if args.component == "tts":
        from santa.tts.kokoro import KokoroTTSEngine

        engine = KokoroTTSEngine()
        result = engine.synthesize(args.text, voice="am_santa", speed=1.0)
        destination = engine.save_wav(result, args.output)
        print(
            f"Cached Kokoro with HF offline mode: load={engine.model_load_seconds:.2f}s, "
            f"synthesis={result.metrics.synthesis_seconds:.2f}s, "
            f"audio={result.metrics.audio_seconds:.2f}s; WAV={destination}. "
            "Physical network state was not checked."
        )
        return 0

    if args.component in {"asr", "vad"}:
        if args.wav is None:
            raise ValueError("--wav is required for ASR and VAD checks")
        audio = _audio(args.wav)
        if args.component == "asr":
            from santa.asr.engine import FasterWhisperEngine

            engine = FasterWhisperEngine()
            result = engine.transcribe(audio, language="en", sample_rate=16_000)
            print(
                f"Cached Faster Whisper with HF offline mode: load={engine.model_load_seconds:.2f}s, "
                f"latency={result.processing_seconds:.2f}s, RTF={result.real_time_factor:.3f}, "
                f"transcript={result.text!r}. Physical network state was not checked."
            )
            return 0

        import numpy as np
        from santa.vad.segmenter import SileroOnnxModel, UtteranceSegmenter

        model = SileroOnnxModel()
        segmenter = UtteranceSegmenter(model)
        utterances = segmenter.process(np.concatenate((audio, np.zeros(16_000, dtype=np.float32))))
        print(
            f"Cached Silero VAD verified with HF offline mode: utterances={len(utterances)}, "
            f"durations={[round(len(item.audio) / 16_000, 2) for item in utterances]}s. "
            "Physical network state was not checked."
        )
        return 0

    from santa.dialogue.conversation import SantaConversation
    from santa.dialogue.engine import LLMConfig, OllamaEngine

    config = LLMConfig.from_environment()
    config = LLMConfig(
        endpoint=config.endpoint,
        model=config.model,
        context_size=config.context_size,
        max_generated_tokens=config.max_generated_tokens,
        temperature=config.temperature,
        timeout_seconds=config.timeout_seconds,
        keep_alive="0",  # unload Qwen after the offline smoke test
    )
    engine = OllamaEngine(config)
    if not engine.check_model_available():
        raise RuntimeError(f"Cached Ollama model {config.model!r} is unavailable")
    santa = SantaConversation(engine)
    metrics = None
    answer: list[str] = []
    print("Offline Qwen response: ", end="", flush=True)
    for event in santa.stream_turn(args.text):
        if event.text:
            answer.append(event.text)
            print(event.text, end=" ", flush=True)
        if event.metrics is not None:
            metrics = event.metrics
    if metrics is None or not answer:
        raise RuntimeError("Cached Ollama model did not return a measured response")
    print("\nLocal Ollama loopback inference verified; physical network state was not checked.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--component", required=True, choices=("tts", "asr", "vad", "llm"))
    parser.add_argument("--wav", type=Path, help="local prerecorded WAV for ASR or VAD")
    parser.add_argument("--output", type=Path, default=ROOT / ".models" / "offline-santa.wav")
    parser.add_argument("--text", default="Ho, ho, ho! Merry Christmas, my friend.")
    args = parser.parse_args()
    try:
        return _run(args)
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"offline-verification: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
