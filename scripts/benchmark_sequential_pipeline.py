"""Benchmark STT, local Qwen, and TTS with each native model in its own worker."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

STAGE_PREFLIGHT_GIB = {"vad": 3.0, "asr": 3.0, "llm": 3.5, "tts": 3.8}
RUNTIME_FLOOR_GIB = 2.5
RESOURCE_SNAPSHOTS = []


def _audio(path: Path):
    import numpy as np
    import soundfile as sf

    from santa.audio.capture import resample_mono

    data, rate = sf.read(path, dtype="float32", always_2d=False)
    if getattr(data, "ndim", 1) == 2:
        data = data.mean(axis=1, dtype=np.float32)
    return resample_mono(data, int(rate), 16_000)


def _worker(stage: str, wav: Path, text: str) -> int:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_DATASETS_OFFLINE"] = "1"
    from santa.dialogue.resources import require_memory

    before = require_memory(STAGE_PREFLIGHT_GIB[stage])
    report: dict[str, object] = {
        "stage": stage,
        "free_before_gib": before.available_gib,
        "commit_before_gib": before.committed_gib,
    }
    if stage in {"vad", "asr"}:
        audio = _audio(wav)
        if stage == "vad":
            import numpy as np
            from santa.vad.segmenter import SileroOnnxModel, UtteranceSegmenter

            started = time.perf_counter()
            model = SileroOnnxModel()
            load = time.perf_counter() - started
            segmenter = UtteranceSegmenter(model)
            utterances = segmenter.process(np.concatenate((audio, np.zeros(16_000, dtype=np.float32))))
            report.update(load_s=load, infer_s=time.perf_counter() - started - load,
                          utterances=len(utterances))
        else:
            from santa.asr.engine import FasterWhisperEngine

            engine = FasterWhisperEngine()
            result = engine.transcribe(audio, language="en", sample_rate=16_000)
            report.update(load_s=engine.model_load_seconds, infer_s=result.processing_seconds,
                          rtf=result.real_time_factor, text=result.text,
                          process_peak_mib=(engine.model_memory_peak_bytes or 0) / 1048576)
    elif stage == "llm":
        from santa.dialogue.conversation import SantaConversation
        from santa.dialogue.engine import LLMConfig, OllamaEngine

        base = LLMConfig.from_environment()
        config = LLMConfig(endpoint=base.endpoint, model=base.model,
                           context_size=base.context_size,
                           max_generated_tokens=base.max_generated_tokens,
                           temperature=base.temperature,
                           timeout_seconds=base.timeout_seconds, keep_alive="0")
        engine = OllamaEngine(config)
        if not engine.check_model_available():
            raise RuntimeError(f"Cached Ollama model {config.model!r} is unavailable")
        santa = SantaConversation(engine)
        answer: list[str] = []
        metrics = None
        first_sentence = None
        for event in santa.stream_turn(text):
            if event.text:
                answer.append(event.text)
            if event.metrics:
                metrics = event.metrics
                first_sentence = event.first_sentence_seconds
        if metrics is None:
            raise RuntimeError("Qwen did not return final timing metadata")
        report.update(load_s=metrics.model_load_seconds or 0.0,
                      first_token_s=metrics.first_token_seconds or 0.0,
                      first_sentence_s=first_sentence or 0.0,
                      infer_s=metrics.total_seconds,
                      tok_s=metrics.generation_tokens_per_second or 0.0,
                      text=" ".join(answer))
    else:
        from santa.tts.kokoro import KokoroTTSEngine

        engine = KokoroTTSEngine()
        result = engine.synthesize(text, voice="am_santa", speed=1.0)
        report.update(load_s=engine.model_load_seconds,
                      infer_s=result.metrics.synthesis_seconds,
                      audio_s=result.metrics.audio_seconds,
                      rtf=result.metrics.real_time_factor,
                      process_peak_mib=(result.metrics.process_memory_peak_bytes or 0) / 1048576)

    after = require_memory(RUNTIME_FLOOR_GIB)
    report["free_after_gib"] = after.available_gib
    report["commit_after_gib"] = after.committed_gib
    print(json.dumps(report, ensure_ascii=False))
    return 0


def _run_worker(stage: str, wav: Path, text: str) -> tuple[dict, float]:
    command = [sys.executable, str(Path(__file__).resolve()), "--worker", stage,
               "--wav", str(wav), "--text", text]
    child_env = os.environ.copy()
    child_env["PYTHONIOENCODING"] = "utf-8"
    started = time.perf_counter()
    process = subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, encoding="utf-8",
                               errors="replace", env=child_env)
    last_sample = 0.0
    try:
        while process.poll() is None:
            from santa.dialogue.resources import memory_status

            status = memory_status()
            if status is None or status.available_gib < RUNTIME_FLOOR_GIB:
                _terminate_worker_tree(process)
                if stage == "llm":
                    subprocess.run(["ollama", "stop", "qwen2.5:3b"],
                                   capture_output=True, text=True, timeout=15)
                raise RuntimeError(
                    f"Sequential {stage} worker was terminated: system RAM fell below "
                    f"the {RUNTIME_FLOOR_GIB:.1f} GiB runtime floor"
                )
            now = time.monotonic()
            if now - last_sample >= 1.0:
                from benchmark_santa_llm import host_snapshot

                RESOURCE_SNAPSHOTS.append(host_snapshot())
                last_sample = now
            time.sleep(0.5)
        stdout, stderr = process.communicate(timeout=5)
    except Exception:
        if process.poll() is None:
            _terminate_worker_tree(process)
        raise
    elapsed = time.perf_counter() - started
    if process.returncode != 0:
        raise RuntimeError(f"{stage} worker failed: {stderr[-1200:] or stdout[-1200:]}")
    try:
        report = json.loads(stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"{stage} worker returned no valid metrics: {stdout[-500:]}") from exc
    if stage == "llm":
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            ps = subprocess.run(["ollama", "ps"], capture_output=True, text=True, timeout=5)
            if "qwen2.5:3b" not in ps.stdout:
                break
            time.sleep(0.25)
        else:
            subprocess.run(["ollama", "stop", "qwen2.5:3b"],
                           capture_output=True, text=True, timeout=15)
            raise RuntimeError("Ollama retained Qwen after keep_alive=0; stopped it before the next stage")
    return report, elapsed


def _terminate_worker_tree(process: subprocess.Popen) -> None:
    """Stop only this benchmark's worker and its interpreter child, never other apps."""
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    elif process.poll() is None:
        process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=3)


def _run(args: argparse.Namespace) -> int:
    wavs = sorted((ROOT / "artifacts" / "voice_comparison").glob("*.wav"))
    if not wavs:
        raise RuntimeError("No prerecorded comparison WAVs found under artifacts/voice_comparison")
    if args.wav is not None and not args.wav.exists():
        raise RuntimeError(f"Prerecorded input WAV does not exist: {args.wav}")
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_DATASETS_OFFLINE"] = "1"
    from santa.dialogue.resources import require_memory

    require_memory(3.8)
    runs: list[dict[str, object]] = []
    min_free = float("inf")
    peak_used_commit = 0.0
    for index in range(args.cycles):
        wav = wavs[index % len(wavs)] if args.wav is None else args.wav
        before = require_memory(3.8)
        min_free = min(min_free, before.available_gib)
        vad, vad_wall = _run_worker("vad", wav, "")
        if int(vad.get("utterances", 0)) < 1:
            raise RuntimeError(f"Cycle {index + 1}: Silero VAD found no utterance in {wav.name}")
        asr, asr_wall = _run_worker("asr", wav, "")
        transcript = str(asr.get("text", "")).strip()
        if not transcript:
            raise RuntimeError(f"Cycle {index + 1}: prerecorded speech produced an empty transcript")
        llm, llm_wall = _run_worker("llm", wav, transcript)
        answer = str(llm.get("text", "")).strip()
        if not answer:
            raise RuntimeError(f"Cycle {index + 1}: Qwen returned no speakable answer")
        tts, tts_wall = _run_worker("tts", wav, answer)
        after = require_memory(RUNTIME_FLOOR_GIB)
        min_free = min(min_free, after.available_gib,
                       *(float(row["free_after_gib"]) for row in (vad, asr, llm, tts)))
        peak_used_commit = max(
            peak_used_commit,
            *(float(row[key]) for row in (vad, asr, llm, tts)
              for key in ("commit_before_gib", "commit_after_gib")),
        )
        asr.pop("text", None)
        llm.pop("text", None)
        run = {"vad": vad, "vad_wall_s": vad_wall,
               "asr": asr, "asr_wall_s": asr_wall,
               "llm": llm, "llm_wall_s": llm_wall,
               "tts": tts, "tts_wall_s": tts_wall,
               "free_end_gib": after.available_gib}
        runs.append(run)
        print(
            f"Cycle {index + 1:02d}/{args.cycles}: VAD {vad['infer_s']:.3f}s; "
            f"STT load/infer {asr['load_s']:.2f}/{asr['infer_s']:.2f}s; "
            f"Qwen load/TTFT/first-sentence/total "
            f"{llm['load_s']:.2f}/{llm['first_token_s']:.2f}/"
            f"{llm['first_sentence_s']:.2f}/{llm['infer_s']:.2f}s, {llm['tok_s']:.1f} tok/s; "
            f"TTS load/synth {tts['load_s']:.2f}/{tts['infer_s']:.2f}s, RTF {tts['rtf']:.3f}; "
            f"RAM end {after.available_gib:.2f} GiB"
        )
    llm_times = [float(item["llm"]["infer_s"]) for item in runs]
    end_snapshot = __import__("benchmark_santa_llm").host_snapshot()
    RESOURCE_SNAPSHOTS.append(end_snapshot)
    sampled_free = [s.available_ram_gib for s in RESOURCE_SNAPSHOTS
                    if s.available_ram_gib is not None]
    sampled_commit = [s.committed_gib for s in RESOURCE_SNAPSHOTS
                      if s.committed_gib is not None]
    sampled_vram = [s.used_vram_mib for s in RESOURCE_SNAPSHOTS
                    if s.used_vram_mib is not None]
    if sampled_free:
        min_free = min(min_free, min(sampled_free))
    if sampled_commit:
        peak_used_commit = max(peak_used_commit, max(sampled_commit))
    print(
        f"SEQUENTIAL SUMMARY: cycles={len(runs)}, min-free-RAM={min_free:.2f} GiB, "
        f"peak-system-commit={peak_used_commit:.2f} GiB, "
        f"peak-VRAM={max(sampled_vram) if sampled_vram else 'n/a'} MiB, "
        f"final-free-RAM={end_snapshot.available_ram_gib:.2f} GiB, "
        f"Qwen median total={median(llm_times):.2f}s, "
        "resident overlap=none (each component worker exited before the next started)"
    )
    print("Synthetic test audio only; no visitor recording or transcript file was written.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cycles", type=int, default=10)
    parser.add_argument("--wav", type=Path, help="reuse this prerecorded WAV; default cycles through voice-comparison WAVs")
    parser.add_argument("--text", default="Ho, ho, ho! Merry Christmas!")
    parser.add_argument("--worker", choices=("vad", "asr", "llm", "tts"), help=argparse.SUPPRESS)
    args, _unknown = parser.parse_known_args()
    try:
        if args.cycles <= 0:
            raise ValueError("cycles must be positive")
        if args.worker:
            if args.wav is None:
                raise ValueError("worker requires --wav")
            return _worker(args.worker, args.wav, args.text)
        return _run(args)
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"sequential-benchmark: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
