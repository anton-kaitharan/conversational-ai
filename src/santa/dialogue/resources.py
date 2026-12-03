"""Lightweight Windows physical-memory reading and model-load safety check."""

from __future__ import annotations

import ctypes
import os
from dataclasses import dataclass


GIB = 1024**3


@dataclass(frozen=True)
class MemoryStatus:
    available_gib: float
    total_gib: float
    available_commit_gib: float = 0.0
    commit_limit_gib: float = 0.0

    @property
    def committed_gib(self) -> float:
        """System commit charge, distinct from paging-file bytes written to disk."""
        return max(0.0, self.commit_limit_gib - self.available_commit_gib)


def memory_status() -> MemoryStatus | None:
    if os.name != "nt":
        return None

    class MemoryStatusEx(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = MemoryStatusEx()
    status.dwLength = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return MemoryStatus(
        status.ullAvailPhys / GIB,
        status.ullTotalPhys / GIB,
        status.ullAvailPageFile / GIB,
        status.ullTotalPageFile / GIB,
    )


def require_memory(minimum_free_gib: float) -> MemoryStatus:
    status = memory_status()
    if status is None:
        raise RuntimeError("Cannot read available Windows RAM; refusing to load the local model safely")
    if status.available_gib < minimum_free_gib:
        raise RuntimeError(
            f"Only {status.available_gib:.2f} GiB RAM is free of {status.total_gib:.2f} GiB; "
            f"at least {minimum_free_gib:.1f} GiB is required before loading the model. "
            "Close unnecessary applications and retry."
        )
    return status
