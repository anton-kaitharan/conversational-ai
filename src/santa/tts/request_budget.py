"""Persistent, fail-closed request accounting for the approved Phase 4 TTS test."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


MAX_REQUESTS = 5
MAX_CHARACTERS = 500
INITIAL_ATTEMPTED_REQUESTS = 1
INITIAL_ATTEMPTED_CHARACTERS = 39


class TTSBudgetError(RuntimeError):
    """The approved remote TTS test allowance cannot safely cover a request."""


def budget_path() -> Path:
    return Path(__file__).resolve().parents[3] / ".cache" / "elevenlabs_test_budget.json"


def _initial_state() -> dict[str, Any]:
    return {
        "version": 1,
        "attempted_requests": INITIAL_ATTEMPTED_REQUESTS,
        "attempted_characters": INITIAL_ATTEMPTED_CHARACTERS,
        "sample_indices": [],
        "pipeline_requests": 0,
    }


def read_budget(path: Path | None = None) -> dict[str, Any]:
    target = path or budget_path()
    if not target.exists():
        return _initial_state()
    try:
        state = json.loads(target.read_text(encoding="utf-8"))
        requests = state["attempted_requests"]
        characters = state["attempted_characters"]
        indices = state["sample_indices"]
        if (state.get("version") != 1 or type(requests) is not int
                or type(characters) is not int or not isinstance(indices, list)
                or not all(type(index) is int and 1 <= index <= 5 for index in indices)
                or len(indices) != len(set(indices))
                or requests < INITIAL_ATTEMPTED_REQUESTS
                or characters < INITIAL_ATTEMPTED_CHARACTERS
                or requests > MAX_REQUESTS or characters > MAX_CHARACTERS):
            raise ValueError("invalid fields")
        # Backward-compatible with the ledger written by the previous CLI version.
        state.setdefault("pipeline_requests", 0)
        if type(state["pipeline_requests"]) is not int or state["pipeline_requests"] < 0:
            raise ValueError("invalid pipeline request count")
        return state
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        raise TTSBudgetError(
            f"Cumulative TTS budget ledger is invalid at {target}; refusing to send requests. "
            "Review or restore the ledger manually; it will not be reset automatically."
        ) from None


def _save_budget(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _locked(path: Path):
    lock_path = path.with_name(path.name + ".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise TTSBudgetError(
            f"Budget ledger is locked at {lock_path}; refusing to risk exceeding the approved limit"
        ) from None
    os.close(lock_fd)
    return lock_path


def budget_snapshot(path: Path | None = None) -> dict[str, Any]:
    target = path or budget_path()
    lock_path = _locked(target)
    try:
        state = read_budget(target)
        if not target.exists():
            _save_budget(target, state)
        return state
    finally:
        lock_path.unlink(missing_ok=True)


def reserve_request(text: str, *, sample_index: int | None = None,
                    path: Path | None = None) -> dict[str, Any]:
    """Atomically account for one request before network I/O; errors still count."""
    target = path or budget_path()
    lock_path = _locked(target)
    try:
        state = read_budget(target)
        requests = int(state["attempted_requests"])
        characters = int(state["attempted_characters"])
        if sample_index is not None and sample_index in state["sample_indices"]:
            raise TTSBudgetError(f"Sample {sample_index} has already been attempted; it will not be retried")
        if requests + 1 > MAX_REQUESTS or characters + len(text) > MAX_CHARACTERS:
            raise TTSBudgetError("Cumulative approved TTS budget is exhausted; no request was sent")
        updated = {
            **state,
            "attempted_requests": requests + 1,
            "attempted_characters": characters + len(text),
            "pipeline_requests": int(state["pipeline_requests"]) + (sample_index is None),
        }
        if sample_index is not None:
            updated["sample_indices"] = list(state["sample_indices"]) + [sample_index]
        _save_budget(target, updated)
        return updated
    finally:
        lock_path.unlink(missing_ok=True)


def remaining_budget(path: Path | None = None) -> tuple[int, int]:
    state = read_budget(path)
    return (
        max(0, MAX_REQUESTS - int(state["attempted_requests"])),
        max(0, MAX_CHARACTERS - int(state["attempted_characters"])),
    )
