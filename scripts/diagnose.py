"""Read-only, standard-library environment diagnostics for Conversational Santa."""

from __future__ import annotations

import ctypes
import importlib.util
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path


def format_bytes(value: int) -> str:
    gib = value / (1024**3)
    return f"{gib:.2f} GiB"


def physical_memory() -> int | None:
    if os.name != "nt":
        return None

    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = MemoryStatus()
    status.dwLength = ctypes.sizeof(status)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return int(status.ullTotalPhys)
    return None


def windows_drives() -> list[str]:
    if os.name == "nt":
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        return [f"{chr(65 + index)}:\\" for index in range(26) if mask & (1 << index)]
    return ["/"]


def command_version(command: str, args: list[str]) -> str:
    executable = shutil.which(command)
    if not executable:
        return "not found on PATH"
    try:
        result = subprocess.run(
            [executable, *args], capture_output=True, text=True, timeout=8, check=False
        )
        output = (result.stdout or result.stderr).strip().splitlines()
        return output[0] if output else f"available (exit {result.returncode})"
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"available, version check failed: {exc}"


def audio_devices() -> list[str]:
    if os.name != "nt":
        return ["Windows endpoint enumeration is unavailable on this OS"]
    try:
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Get-CimInstance Win32_SoundDevice | ForEach-Object { $_.Name }",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        names = [line.strip() for line in result.stdout.splitlines() if line.strip()]
        return names or ["No audio devices reported by Windows CIM"]
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [f"Could not query Windows audio devices: {exc}"]


def audio_endpoints() -> list[str]:
    try:
        if importlib.util.find_spec("sounddevice") is None:
            return ["Not enumerated: install is intentionally deferred; Windows device inventory is shown above"]
        import sounddevice

        return [str(device) for device in sounddevice.query_devices()]
    except (ImportError, OSError, RuntimeError) as exc:
        return [f"Could not enumerate PortAudio endpoints: {exc}"]


def windows_caption() -> str | None:
    if os.name != "nt":
        return None
    try:
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "(Get-CimInstance Win32_OperatingSystem).Caption",
            ],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        return result.stdout.strip() or None
    except (OSError, subprocess.TimeoutExpired):
        return None


def main() -> int:
    print("Conversational Santa environment diagnostics (read-only)")
    print(f"OS: {windows_caption() or platform.platform()} ({platform.platform()})")
    print(f"Python: {sys.version.split()[0]} ({sys.executable})")
    print(f"Workspace: {Path(__file__).resolve().parents[1]}")
    memory = physical_memory()
    print(f"Physical RAM: {format_bytes(memory) if memory else 'unavailable'}")

    print("\nDrive space:")
    for drive in windows_drives():
        try:
            usage = shutil.disk_usage(drive)
            print(f"  {drive} free={format_bytes(usage.free)} total={format_bytes(usage.total)}")
        except OSError as exc:
            print(f"  {drive} unavailable: {exc}")

    print("\nTools:")
    for name, args in (("uv", ["--version"]), ("git", ["--version"]), ("ollama", ["--version"])):
        print(f"  {name}: {command_version(name, args)}")
    print(f"  nvidia-smi: {command_version('nvidia-smi', ['--query-gpu=name,memory.total', '--format=csv,noheader'])}")

    print("\nOptional Python packages:")
    for package in ("sounddevice", "faster_whisper", "kokoro", "silero_vad", "serial", "onnxruntime", "torch"):
        try:
            found = importlib.util.find_spec(package) is not None
        except (ImportError, ValueError):
            found = False
        print(f"  {package}: {'available' if found else 'not installed'}")

    print("\nWindows audio devices:")
    for device in audio_devices():
        print(f"  {device}")
    print("\nPortAudio input/output endpoints:")
    for endpoint in audio_endpoints():
        print(f"  {endpoint}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
