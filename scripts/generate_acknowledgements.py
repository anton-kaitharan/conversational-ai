"""Generate short acknowledgement clips with the already cached local Kokoro model."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from santa.config import load_dotenv  # noqa: E402
from santa.dialogue.resources import require_memory  # noqa: E402
from santa.tts.kokoro import KokoroTTSEngine, TTSConfig  # noqa: E402


CLIPS = {
    "ho_ho_ho.wav": "Ho, ho, ho!",
    "hmm_let_me_think.wav": "Hmm, let me think!",
    "well_well.wav": "Well, well!",
    "let_me_see.wav": "Let me see!",
}


def main() -> int:
    load_dotenv()
    require_memory(4.0)
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_DATASETS_OFFLINE"] = "1"
    cache = Path(os.environ.get("SANTA_ACKNOWLEDGEMENT_DIR", ROOT / ".cache" / "acknowledgements"))
    cache.mkdir(parents=True, exist_ok=True)
    config = TTSConfig.from_environment()
    engine = KokoroTTSEngine(config)
    for name, text in CLIPS.items():
        target = cache / name
        if target.is_file():
            print(f"[CACHED] {name}: already present")
            continue
        require_memory(2.5)
        result = engine.synthesize(text, voice="am_santa", speed=1.0)
        engine.save_wav(result, target)
        print(f"[CACHED] {name}: {result.audio_seconds:.2f}s audio, RTF={result.metrics.real_time_factor:.3f}")
    print(f"[DONE] Local acknowledgement clips saved under {cache}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
