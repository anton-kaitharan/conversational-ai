"""Read-only, model-free release preflight for Conversational Santa."""

from __future__ import annotations

import importlib.metadata
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def _check(name: str, status: str, detail: str) -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _read_env_file() -> dict[str, str]:
    """Read local values for validation without changing the environment or displaying them."""
    path = ROOT / ".env"
    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                name, value = line.split("=", 1)
                values[name.strip().removeprefix("export ")] = value.strip().strip("\"'")
    except OSError:
        return {}
    return values


def _ollama_models(expected_model: str) -> tuple[bool, str]:
    """Query only local Ollama model metadata; never send an inference request."""
    request = urllib.request.Request("http://127.0.0.1:11434/api/tags", method="GET")
    try:
        with urllib.request.urlopen(request, timeout=1.5) as response:
            payload = json.loads(response.read(1_000_000))
        models = [item.get("name", "") for item in payload.get("models", [])]
        found = any(name == expected_model or name.split(":", 1)[0] == expected_model.split(":", 1)[0]
                    for name in models)
        return found, f"Local Ollama reachable; configured Qwen model {'available' if found else 'not listed'}"
    except (OSError, ValueError, urllib.error.URLError):
        return False, "Local Ollama is not responding; no model was started"


def collect_checks() -> list[dict[str, str]]:
    checks: list[dict[str, str]] = []

    python_ok = sys.implementation.name == "cpython" and sys.version_info[:2] == (3, 11)
    checks.append(_check("Python environment", "PASS" if python_ok else "BLOCKED",
                         f"{sys.implementation.name} {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}; "
                         f"uv {'available' if shutil.which('uv') else 'not found'}"))

    ignored = subprocess.run(["git", "check-ignore", "-q", ".env"], cwd=ROOT,
                             capture_output=True, check=False)
    tracked = subprocess.run(["git", "ls-files", "--error-unmatch", ".env"], cwd=ROOT,
                             capture_output=True, text=True, check=False)
    if (ROOT / ".env").is_file() and ignored.returncode == 0 and tracked.returncode != 0:
        checks.append(_check("Secrets", "PASS", ".env exists, is ignored, and is not tracked"))
    else:
        checks.append(_check("Secrets", "WARNING", ".env missing or Git ignore/tracking state needs review"))
    file_values = _read_env_file()
    values = {name: os.environ.get(name, file_values.get(name, "")) for name in
              ("ELEVENLABS_API_KEY", "ELEVENLABS_VOICE_ID", "ELEVENLABS_MODEL_ID")}
    missing = [name for name, value in values.items() if not value.strip()]
    provider = os.environ.get("TTS_PROVIDER", file_values.get("TTS_PROVIDER", "auto")).strip().lower()
    config_valid = (not missing and provider in {"auto", "elevenlabs", "kokoro"}
                    and values["ELEVENLABS_MODEL_ID"].strip() == "eleven_flash_v2_5"
                    and len(values["ELEVENLABS_VOICE_ID"].strip()) >= 10)
    checks.append(_check("TTS configuration", "PASS" if config_valid else "BLOCKED",
                         "Required values are populated and model/voice fields are structurally valid" if config_valid else
                         ("Missing values: " + ", ".join(missing) if missing else
                          "Model or voice configuration is not compatible with the approved setup")))

    try:
        from santa.dialogue.resources import memory_status
        from santa.asr.engine import cached_model_snapshot, resolve_model_download_root
        from santa.voice.cli import (PERFORMANCE_MIN_FREE_VRAM_MIB,
                                     PERFORMANCE_MIN_RAM_GIB,
                                     SEQUENTIAL_QWEN_MIN_RAM_GIB)
        memory = memory_status()
        if memory is None:
            checks.append(_check("Memory gates", "BLOCKED", "Windows physical RAM reading unavailable"))
        else:
            gates = (f"available {memory.available_gib:.2f}/{memory.total_gib:.2f} GiB; "
                     f"sequential Qwen >= {SEQUENTIAL_QWEN_MIN_RAM_GIB:.1f} GiB; "
                     f"performance >= {PERFORMANCE_MIN_RAM_GIB:.1f} GiB and "
                     f">= {PERFORMANCE_MIN_FREE_VRAM_MIB} MiB free VRAM; runtime floor 2.5 GiB")
            status = "BLOCKED" if memory.available_gib < SEQUENTIAL_QWEN_MIN_RAM_GIB else "PASS"
            checks.append(_check("Memory gates", status, gates + "; current auto/sequential activation " +
                                 ("is blocked" if status == "BLOCKED" else "passes its RAM preflight")))
        from santa.dashboard.control import gpu_status
        gpu = gpu_status()
        if gpu.get("available"):
            checks.append(_check("GPU", "PASS", f"{gpu['name']}: {gpu['used_mib']}/{gpu['total_mib']} MiB used"))
        else:
            checks.append(_check("GPU", "WARNING", "nvidia-smi unavailable; performance mode cannot be verified"))
    except Exception as exc:
        checks.append(_check("Resources", "WARNING", f"Read-only resource check failed ({type(exc).__name__})"))

    cache_env = {**file_values, **os.environ}
    asr_model = cache_env.get("SANTA_ASR_MODEL", "Systran/faster-whisper-base")
    cache = resolve_model_download_root(asr_model, env=cache_env, project_root=ROOT)
    whisper_snapshot = cached_model_snapshot(asr_model, cache)
    kokoro_roots = (cache / "hub", cache)
    kokoro = any((candidate / "models--hexgrad--Kokoro-82M").is_dir() for candidate in kokoro_roots)
    cache_status = "PASS" if whisper_snapshot else "BLOCKED"
    checks.append(_check("Model cache", cache_status,
                         f"Faster Whisper download_root: {cache}; valid Base snapshot: "
                         f"{whisper_snapshot if whisper_snapshot else 'not found'}; "
                         f"Kokoro {'present' if kokoro else 'missing (optional)'}; files inspected only"))

    required_distributions = ("faster-whisper", "silero-vad", "onnxruntime", "kokoro",
                              "sounddevice", "soundfile")
    versions = []
    absent = []
    for distribution in required_distributions:
        try:
            versions.append(f"{distribution} {importlib.metadata.version(distribution)}")
        except importlib.metadata.PackageNotFoundError:
            absent.append(distribution)
    checks.append(_check("Installed dependencies", "PASS" if not absent else "BLOCKED",
                         ", ".join(versions) if not absent else "Missing: " + ", ".join(absent)))

    try:
        import sounddevice as sd
        inputs = sum(1 for item in sd.query_devices() if int(item["max_input_channels"]) > 0)
        outputs = sum(1 for item in sd.query_devices() if int(item["max_output_channels"]) > 0)
        checks.append(_check("Audio inventory", "PASS" if inputs and outputs else "BLOCKED",
                             f"{inputs} input and {outputs} output endpoints enumerated; no stream opened"))
    except Exception as exc:
        checks.append(_check("Audio inventory", "WARNING", f"Enumeration unavailable ({type(exc).__name__})"))

    expected_model = os.environ.get("SANTA_LLM_MODEL", file_values.get("SANTA_LLM_MODEL", "qwen2.5:3b"))
    ready, detail = _ollama_models(expected_model)
    checks.append(_check("Local Qwen readiness", "PASS" if ready else "BLOCKED", detail))
    dashboard_request = urllib.request.Request("http://127.0.0.1:8765/api/status", method="GET")
    try:
        with urllib.request.urlopen(dashboard_request, timeout=1.0) as response:
            dashboard_status = json.loads(response.read(64_000))
        state = dashboard_status.get("state", "unknown")
        dashboard_check_status = "WARNING" if state == "ERROR" else "PASS"
        checks.append(_check("Dashboard readiness", dashboard_check_status,
                             f"Loopback dashboard responds; current state {state}"))
    except (OSError, ValueError, urllib.error.URLError):
        checks.append(_check("Dashboard readiness", "NOT-TESTED",
                             "Dashboard is not listening on 127.0.0.1:8765; no server was started"))
    for drive in ("C:\\", "E:\\"):
        try:
            usage = shutil.disk_usage(drive)
            checks.append(_check(f"Storage {drive[0]}:", "PASS",
                                 f"{usage.free / 1024**3:.2f} GiB free of {usage.total / 1024**3:.2f} GiB"))
        except OSError:
            checks.append(_check(f"Storage {drive[0]}:", "NOT-TESTED", "Drive is unavailable"))

    try:
        from santa.tts.request_budget import allowance_status
        allowance = allowance_status()
        historical = allowance["historical"]
        current = allowance["current"]
        exhausted = allowance["exhausted"]
        checks.append(_check(
            "ElevenLabs application allowance", "WARNING" if exhausted else "PASS",
            f"Historical {historical['consumed_requests']}/{historical['authorized_requests']} requests, "
            f"{historical['consumed_characters']}/{historical['authorized_characters']} chars; "
            f"additional allowance {current['status']} "
            f"({current['consumed_requests']}/{current['authorized_requests']} requests, "
            f"{current['consumed_characters']}/{current['authorized_characters']} chars); "
            f"combined {allowance['requests_consumed']}/{allowance['authorized_requests']} requests, "
            f"{allowance['characters_consumed']}/{allowance['authorized_characters']} chars; "
            "application-only, separate from provider quota, read-only",
        ))
    except Exception:
        checks.append(_check("ElevenLabs application allowance", "BLOCKED",
                             "Ledger unavailable or invalid; remote requests must remain blocked"))

    checks.append(_check("Live acceptance", "NOT-TESTED",
                         "No AI inference, live ElevenLabs request, physical microphone, or speaker test was run"))
    return checks


def main() -> int:
    checks = collect_checks()
    print("Santa release preflight (read-only; no models loaded; no external TTS requests)\n")
    for check in checks:
        print(f"[{check['status']}] {check['name']}: {check['detail']}")
    blocked = sum(item["status"] == "BLOCKED" for item in checks)
    print(f"\nSummary: {len(checks)} checks, {blocked} blocked. BLOCKED means do not activate.")
    return 1 if blocked else 0


if __name__ == "__main__":
    raise SystemExit(main())
