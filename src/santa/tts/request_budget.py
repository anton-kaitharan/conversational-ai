"""Persistent, fail-closed request accounting for the approved Phase 4 TTS test."""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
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


def additional_allowance_path(base: Path | None = None) -> Path:
    historical = base or budget_path()
    if base is None:
        return historical.with_name("elevenlabs_additional_allowances.json")
    return historical.with_name(f"{historical.stem}_additional_allowances.json")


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


def read_additional_allowances(path: Path | None = None) -> dict[str, Any]:
    """Read separately approved allowance records; missing means none are approved."""
    target = path or additional_allowance_path()
    if not target.exists():
        return {"version": 1, "allowances": []}
    try:
        state = json.loads(target.read_text(encoding="utf-8"))
        records = state["allowances"]
        if state.get("version") != 1 or not isinstance(records, list):
            raise ValueError("invalid format")
        ids: set[str] = set()
        active = 0
        for record in records:
            if not isinstance(record, dict):
                raise ValueError("invalid record")
            allowance_id = record["id"]
            created_at = record["created_at"]
            approval_method = record["approval_method"]
            limits = (record["authorized_requests"], record["authorized_characters"])
            used = (record["consumed_requests"], record["consumed_characters"])
            samples = record["sample_indices"]
            status = record["status"]
            if (not isinstance(allowance_id, str) or not allowance_id or allowance_id in ids
                    or not isinstance(created_at, str) or not created_at
                    or approval_method != "operator typed confirmation"
                    or any(type(value) is not int or value < 0 for value in (*limits, *used))
                    or limits[0] < 1 or limits[1] < 1 or used[0] > limits[0] or used[1] > limits[1]
                    or not isinstance(samples, list)
                    or not all(type(index) is int and 1 <= index <= 5 for index in samples)
                    or len(samples) != len(set(samples))
                    or status not in {"active", "exhausted"}):
                raise ValueError("invalid fields")
            ids.add(allowance_id)
            if status == "active":
                active += 1
                if used[0] >= limits[0] or used[1] >= limits[1]:
                    raise ValueError("active allowance is already exhausted")
        if active > 1:
            raise ValueError("multiple active allowances")
        return state
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        raise TTSBudgetError(
            f"Additional allowance ledger is invalid at {target}; refusing remote TTS. "
            "The ledger will not be reset automatically."
        ) from None


def _save_budget(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def create_additional_allowance(
    requests: int,
    characters: int,
    *,
    confirmed: bool = False,
    path: Path | None = None,
) -> dict[str, Any]:
    """Append one explicitly confirmed allowance without altering historical usage."""
    if type(requests) is not int or requests < 1:
        raise ValueError("additional request limit must be a positive integer")
    if type(characters) is not int or characters < 1:
        raise ValueError("additional character limit must be a positive integer")
    if confirmed is not True:
        raise TTSBudgetError("Additional allowance is not active without explicit operator confirmation")
    target = path or additional_allowance_path()
    lock_path = _locked(target)
    try:
        state = read_additional_allowances(target)
        active = next((item for item in state["allowances"] if item["status"] == "active"), None)
        if active is not None:
            raise TTSBudgetError("An additional allowance is already active; it cannot be silently renewed")
        record = {
            "id": uuid.uuid4().hex,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "authorized_requests": requests,
            "authorized_characters": characters,
            "consumed_requests": 0,
            "consumed_characters": 0,
            "sample_indices": [],
            "status": "active",
            "approval_method": "operator typed confirmation",
        }
        updated = {"version": 1, "allowances": [*state["allowances"], record]}
        _save_budget(target, updated)
        return dict(record)
    finally:
        lock_path.unlink(missing_ok=True)


def allowance_status(path: Path | None = None, *, additional_path: Path | None = None) -> dict[str, Any]:
    """Return aggregate and separate historical/current figures without writing files."""
    historical = read_budget(path)
    additional = read_additional_allowances(additional_path or additional_allowance_path(path))
    records = additional["allowances"]
    active = next((record for record in records if record["status"] == "active"), None)
    history_used_requests = int(historical["attempted_requests"])
    history_used_chars = int(historical["attempted_characters"])
    history_left_requests = max(0, MAX_REQUESTS - history_used_requests)
    history_left_chars = max(0, MAX_CHARACTERS - history_used_chars)
    current_requests = max(0, int(active["authorized_requests"] - active["consumed_requests"])) if active else 0
    current_chars = max(0, int(active["authorized_characters"] - active["consumed_characters"])) if active else 0
    authorized_requests = MAX_REQUESTS + sum(int(item["authorized_requests"]) for item in records)
    authorized_chars = MAX_CHARACTERS + sum(int(item["authorized_characters"]) for item in records)
    consumed_requests = history_used_requests + sum(int(item["consumed_requests"]) for item in records)
    consumed_chars = history_used_chars + sum(int(item["consumed_characters"]) for item in records)
    remaining_requests = history_left_requests + current_requests
    remaining_chars = history_left_chars + current_chars
    last = records[-1] if records else None
    current_record = active or last
    current_status = ("active" if active else "exhausted" if last else "not_authorized")
    available_historical_chars = history_left_chars if history_left_requests else 0
    effective_remaining_chars = available_historical_chars + current_chars
    return {
        "historical": {"authorized_requests": MAX_REQUESTS, "consumed_requests": history_used_requests,
                       "authorized_characters": MAX_CHARACTERS, "consumed_characters": history_used_chars},
        "current": {"status": current_status,
                    "allowance_id": current_record["id"] if current_record else None,
                    "authorized_requests": int(current_record["authorized_requests"]) if current_record else 0,
                    "consumed_requests": int(current_record["consumed_requests"]) if current_record else 0,
                    "authorized_characters": int(current_record["authorized_characters"]) if current_record else 0,
                    "consumed_characters": int(current_record["consumed_characters"]) if current_record else 0,
                    "remaining_requests": current_requests, "remaining_characters": current_chars},
        "authorized_requests": authorized_requests, "requests_consumed": consumed_requests,
        "remaining_requests": remaining_requests,
        "authorized_characters": authorized_chars, "characters_consumed": consumed_chars,
        "remaining_characters": effective_remaining_chars,
        "exhausted": remaining_requests < 1 or remaining_chars < 1,
        "source": "combined application test allowances; separate from ElevenLabs account quota",
        "additional_allowance_count": len(records),
    }


def attempted_sample_indices(path: Path | None = None, *, additional_path: Path | None = None) -> set[int]:
    historical = read_budget(path)
    additional = read_additional_allowances(additional_path or additional_allowance_path(path))
    attempted = set(historical["sample_indices"])
    for record in additional["allowances"]:
        attempted.update(record["sample_indices"])
    return attempted


def _locked(path: Path):
    lock_path = path.with_name(path.name + ".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except (FileExistsError, PermissionError):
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
                    path: Path | None = None, additional_path: Path | None = None) -> dict[str, Any]:
    """Atomically reserve the historical balance or active additive allowance before network I/O."""
    target = path or budget_path()
    lock_path = _locked(target)
    try:
        state = read_budget(target)
        requests = int(state["attempted_requests"])
        characters = int(state["attempted_characters"])
        if sample_index is not None and sample_index in state["sample_indices"]:
            raise TTSBudgetError(f"Sample {sample_index} has already been attempted; it will not be retried")
        if requests < MAX_REQUESTS and characters + len(text) <= MAX_CHARACTERS:
            updated = {**state, "attempted_requests": requests + 1,
                       "attempted_characters": characters + len(text),
                       "pipeline_requests": int(state["pipeline_requests"]) + (sample_index is None)}
            if sample_index is not None:
                updated["sample_indices"] = list(state["sample_indices"]) + [sample_index]
            _save_budget(target, updated)
            return {**updated, "reserved_allowance": "historical"}
    finally:
        lock_path.unlink(missing_ok=True)

    return _reserve_additional_request(
        text, sample_index=sample_index, historical=state, historical_path=target,
        additional_path=additional_path or additional_allowance_path(path),
    )


def _reserve_additional_request(
    text: str,
    *,
    sample_index: int | None,
    historical: dict[str, Any],
    historical_path: Path,
    additional_path: Path,
) -> dict[str, Any]:
    lock_path = _locked(additional_path)
    try:
        state = read_additional_allowances(additional_path)
        if sample_index is not None and sample_index in attempted_sample_indices(
            historical_path, additional_path=additional_path
        ):
            raise TTSBudgetError(f"Sample {sample_index} has already been attempted; it will not be retried")
        active = next((item for item in state["allowances"] if item["status"] == "active"), None)
        if active is None:
            raise TTSBudgetError(
                "Historical allowance is exhausted and no separately authorized additional allowance is active"
            )
        if (active["consumed_requests"] + 1 > active["authorized_requests"]
                or active["consumed_characters"] + len(text) > active["authorized_characters"]):
            raise TTSBudgetError("Active additional TTS allowance cannot cover this request; no request was sent")
        updated_record = {**active, "consumed_requests": active["consumed_requests"] + 1,
                          "consumed_characters": active["consumed_characters"] + len(text)}
        if sample_index is not None:
            updated_record["sample_indices"] = [*active["sample_indices"], sample_index]
        if (updated_record["consumed_requests"] >= updated_record["authorized_requests"]
                or updated_record["consumed_characters"] >= updated_record["authorized_characters"]):
            updated_record["status"] = "exhausted"
        records = [updated_record if item["id"] == active["id"] else item for item in state["allowances"]]
        _save_budget(additional_path, {"version": 1, "allowances": records})
        return {**historical, "reserved_allowance": updated_record["id"],
                "additional_consumed_requests": updated_record["consumed_requests"],
                "additional_consumed_characters": updated_record["consumed_characters"]}
    finally:
        lock_path.unlink(missing_ok=True)


def remaining_budget(path: Path | None = None, *, additional_path: Path | None = None) -> tuple[int, int]:
    state = read_budget(path)
    historical_requests = max(0, MAX_REQUESTS - int(state["attempted_requests"]))
    historical_chars = max(0, MAX_CHARACTERS - int(state["attempted_characters"]))
    historical_chars = historical_chars if historical_requests else 0
    additional = read_additional_allowances(additional_path or additional_allowance_path(path))
    active = next((item for item in additional["allowances"] if item["status"] == "active"), None)
    if active is None:
        return historical_requests, historical_chars
    return (historical_requests + max(0, active["authorized_requests"] - active["consumed_requests"]),
            historical_chars + max(0, active["authorized_characters"] - active["consumed_characters"]))
