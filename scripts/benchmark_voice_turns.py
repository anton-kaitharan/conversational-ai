"""Run repeated, prerecorded local turns with Kokoro synthesis but no speaker output."""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from santa.config import load_dotenv  # noqa: E402
from santa.dialogue.conversation import ConversationConfig, ConversationSession, SantaConversation  # noqa: E402
from santa.dialogue.engine import LLMConfig, LLMError, OllamaEngine  # noqa: E402
from santa.dialogue.resources import memory_status, require_memory  # noqa: E402
from santa.voice.cli import _generate, _gpu_memory_snapshot  # noqa: E402
from santa.voice.workers import SequentialStageRunner  # noqa: E402


def _system_counter_sample() -> float | None:
    """Read one system-wide Pages/sec sample; this is not process-attributed paging."""
    try:
        import subprocess

        result = subprocess.run(
            ["typeperf", r"\Memory\Pages/sec", "-sc", "1"],
            capture_output=True, text=True, timeout=5, check=True,
        )
        rows = [line for line in result.stdout.splitlines() if line.startswith('"')]
        if len(rows) < 2:
            return None
        value = rows[-1].rsplit(",", 1)[-1].strip().strip('"')
        return float(value.replace(",", "."))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wav", type=Path,
                        default=ROOT / "artifacts" / "voice_comparison" / "am_santa_speed_1.wav")
    parser.add_argument("--turns", type=int, default=10)
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "phase5" / "sequential_benchmark.json")
    args = parser.parse_args()
    if not 1 <= args.turns <= 20:
        parser.error("--turns must be between 1 and 20")
    if not args.wav.is_file():
        parser.error(f"prerecorded WAV not found: {args.wav}")

    require_memory(4.0)
    load_dotenv()
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_DATASETS_OFFLINE"] = "1"

    base = LLMConfig.from_environment()
    config = LLMConfig(
        endpoint=base.endpoint, model=base.model, context_size=base.context_size,
        max_generated_tokens=base.max_generated_tokens, temperature=base.temperature,
        timeout_seconds=base.timeout_seconds, keep_alive="0",
    )
    llm = OllamaEngine(config)
    if not llm.check_model_available():
        raise LLMError(f"Local Ollama model {config.model!r} is not installed")
    session = ConversationSession(ConversationConfig.from_environment(
        context_size=config.context_size, max_generated_tokens=config.max_generated_tokens,
    ))
    conversation = SantaConversation(llm, session=session)
    runner = SequentialStageRunner(tts_provider="kokoro", play_audio=False)

    start_ram = memory_status()
    rows: list[dict[str, float | int | None]] = []
    vram_peak = 0
    paging_samples: list[float] = []
    for index in range(1, args.turns + 1):
        turn_start = time.perf_counter()
        listen = runner.listen_once(wav=args.wav)
        transcript = runner.transcribe(listen["audio"])
        if not transcript.text.strip() or transcript.rejected_reason:
            raise RuntimeError(f"Turn {index} prerecorded audio did not produce usable English speech")
        _response, llm_metrics = _generate(conversation, transcript.text)
        tts = runner.speak(_response, lambda: None)
        ram = memory_status()
        gpu = _gpu_memory_snapshot()
        sampled_vram = llm_metrics.peak_vram_used_mib or (gpu[0] if gpu else None)
        if sampled_vram:
            vram_peak = max(vram_peak, sampled_vram)
        turn_elapsed = time.perf_counter() - turn_start
        pages = _system_counter_sample()
        if pages is not None:
            paging_samples.append(pages)
        row = {
            "turn": index,
            "endpoint_seconds": listen["endpoint_seconds"],
            "vad_load_seconds": listen["vad_load_seconds"],
            "vad_worker_seconds": listen.get("worker_roundtrip_seconds"),
            "vad_peak_working_set_mib": ((listen.get("process_memory_peak_bytes") or 0) / 1024**2),
            "asr_load_seconds": transcript.model_load_seconds,
            "asr_inference_seconds": transcript.processing_seconds,
            "asr_worker_seconds": getattr(transcript, "worker_roundtrip_seconds", None),
            "asr_peak_working_set_mib": ((transcript.process_memory_peak_bytes or 0) / 1024**2),
            "llm_load_seconds": llm_metrics.model_load_seconds,
            "llm_ttft_seconds": llm_metrics.first_token_seconds,
            "llm_response_seconds": llm_metrics.total_seconds,
            "llm_tokens_per_second": llm_metrics.generation_tokens_per_second,
            "tts_load_seconds": tts.get("load_seconds"),
            "tts_synthesis_seconds": tts.get("synthesis_seconds"),
            "tts_synthesis_call_seconds": tts.get("synthesis_call_seconds"),
            "tts_import_seconds": tts.get("import_seconds"),
            "kokoro_dependency_import_seconds": tts.get("dependency_import_seconds"),
            "kokoro_pipeline_setup_seconds": tts.get("pipeline_setup_seconds"),
            "tts_config_seconds": tts.get("config_seconds"),
            "tts_engine_construct_seconds": tts.get("engine_construct_seconds"),
            "tts_worker_elapsed_seconds": tts.get("worker_elapsed_seconds"),
            "tts_worker_seconds": tts.get("worker_roundtrip_seconds"),
            "tts_worker_startup_seconds": tts.get("worker_startup_seconds"),
            "tts_worker_overhead_seconds": tts.get("worker_overhead_seconds"),
            "tts_peak_working_set_mib": ((tts.get("process_memory_peak_bytes") or 0) / 1024**2),
            "turn_seconds_no_playback": turn_elapsed,
            "available_ram_gib": ram.available_gib if ram else None,
            "commit_charge_gib": ram.committed_gib if ram else None,
            "minimum_available_ram_gib": min(
                [value for value in (
                    runner.minimum_available_gib,
                    llm_metrics.min_available_ram_gib,
                    listen.get("available_ram_after_vad_load_gib"),
                    getattr(transcript, "available_ram_after_gib", None),
                ) if value is not None], default=None,
            ),
            "vram_used_mib": sampled_vram,
            "pages_per_second_system_sample": pages,
        }
        rows.append(row)
        print(
            f"[BENCH {index}/{args.turns}] turn={row['turn_seconds_no_playback']:.2f}s "
            f"VAD={row['vad_load_seconds']:.2f}s ASR={row['asr_load_seconds']:.2f}/"
            f"{row['asr_inference_seconds']:.2f}s Qwen={row['llm_load_seconds']}/"
            f"{row['llm_response_seconds']:.2f}s Kokoro={row['tts_load_seconds']:.2f}/"
            f"{row['tts_synthesis_seconds']:.2f}s freeRAM={row['available_ram_gib']:.2f}GiB"
        )

    end_ram = memory_status()
    report = {
        "mode": "sequential",
        "playback": "disabled; Kokoro synthesized each response locally without speaker output",
        "network": "Hugging Face offline; ElevenLabs provider disabled by kokoro mode; Ollama localhost only",
        "input_wav": str(args.wav),
        "turns": rows,
        "summary": {
            "turn_seconds_median_no_playback": statistics.median(row["turn_seconds_no_playback"] for row in rows),
            "minimum_available_ram_gib": min((row["minimum_available_ram_gib"] for row in rows if row["minimum_available_ram_gib"] is not None), default=None),
            "starting_available_ram_gib": start_ram.available_gib if start_ram else None,
            "ending_available_ram_gib": end_ram.available_gib if end_ram else None,
            "minimum_commit_charge_gib": min((row["commit_charge_gib"] for row in rows if row["commit_charge_gib"] is not None), default=None),
            "maximum_commit_charge_gib": max((row["commit_charge_gib"] for row in rows if row["commit_charge_gib"] is not None), default=None),
            "peak_sampled_vram_mib": vram_peak or None,
            "pages_per_second_sample_count": len(paging_samples),
            "pages_per_second_sample_max_system_wide": max(paging_samples, default=None),
        },
        "privacy": "recognized text and generated responses are not written to the report",
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"[REPORT] {args.output}")
    print(f"[SUMMARY] {json.dumps(report['summary'], sort_keys=True)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
