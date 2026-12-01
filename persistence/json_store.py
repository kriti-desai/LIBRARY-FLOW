"""
JSON Persistence Layer for LIBRARY FLOW.

Handles reliable loading and atomic saving of all library state:
- Books
- Students
- Book requests
- Active allocations
- Waiting lists
- Transaction history & undo stack
- Simulation records
- Engine metadata (active policy, logical tick, ID counters)
"""

from __future__ import annotations

import copy
import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


logger = logging.getLogger(__name__)

DEFAULT_DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "library_data.json"


def create_empty_state() -> dict[str, Any]:
    """Return a clean default state dictionary matching the persistence schema."""
    return {
        "books": [],
        "students": [],
        "requests": [],
        "active_allocations": [],
        "waiting_lists": {},
        "transactions": [],
        "undo_stack": [],
        "scenarios": [],
        "simulation_records": [],
        "meta": {
            "active_policy": "FIFO",
            "tick_counter": 0,
            "request_seq": 0,
            "allocation_seq": 0,
            "tx_seq": 0,
            "sim_seq": 0,
            "scenario_seq": 0,
        },
    }


class JsonStore:
    """File-backed JSON persistence store with atomic writes."""

    def __init__(self, file_path: str | Path = DEFAULT_DATA_FILE) -> None:
        self.file_path = Path(file_path)

    def _validate_and_normalize_state(self, loaded: Any) -> dict[str, Any]:
        """Validate loaded JSON root, top-level types, and critical records."""
        if not isinstance(loaded, dict):
            raise ValueError("Persisted JSON root must be an object.")

        default_state = create_empty_state()
        list_keys = (
            "books",
            "students",
            "requests",
            "active_allocations",
            "transactions",
            "undo_stack",
            "scenarios",
            "simulation_records",
        )
        for key in list_keys:
            if key not in loaded or loaded[key] is None:
                loaded[key] = copy.deepcopy(default_state[key])
            elif not isinstance(loaded[key], list):
                raise ValueError(f"Persisted field '{key}' must be a list.")
            else:
                for idx, item in enumerate(loaded[key]):
                    if not isinstance(item, dict):
                        raise ValueError(f"Item {idx} in '{key}' must be an object.")

        for idx, book in enumerate(loaded["books"]):
            if not isinstance(book.get("book_id"), str) or not book["book_id"].strip():
                raise ValueError(f"Book record {idx} is missing a valid 'book_id'.")
            for int_field in ("total_copies", "available_copies", "request_count"):
                if int_field in book and (
                    isinstance(book[int_field], bool) or not isinstance(book[int_field], int)
                ):
                    raise ValueError(f"Book record {idx} has invalid '{int_field}'.")
            for str_field in ("title", "author", "category"):
                if str_field in book and not isinstance(book[str_field], str):
                    raise ValueError(f"Book record {idx} has invalid '{str_field}'.")

        for idx, student in enumerate(loaded["students"]):
            if not isinstance(student.get("student_id"), str) or not student["student_id"].strip():
                raise ValueError(f"Student record {idx} is missing a valid 'student_id'.")
            for int_field in ("borrowing_limit", "priority"):
                if int_field in student and (
                    isinstance(student[int_field], bool) or not isinstance(student[int_field], int)
                ):
                    raise ValueError(f"Student record {idx} has invalid '{int_field}'.")
            for str_field in ("name", "department"):
                if str_field in student and not isinstance(student[str_field], str):
                    raise ValueError(f"Student record {idx} has invalid '{str_field}'.")

        for idx, tx in enumerate(loaded["undo_stack"]):
            if not isinstance(tx.get("type"), str) or not tx["type"].strip():
                raise ValueError(f"Undo record {idx} is missing a valid 'type'.")
            if not isinstance(tx.get("book_id"), str) or not tx["book_id"].strip():
                raise ValueError(f"Undo record {idx} is missing a valid 'book_id'.")

        if "waiting_lists" not in loaded or loaded["waiting_lists"] is None:
            loaded["waiting_lists"] = {}
        elif not isinstance(loaded["waiting_lists"], dict):
            raise ValueError("Persisted field 'waiting_lists' must be an object.")
        else:
            for book_id, entries in loaded["waiting_lists"].items():
                if not isinstance(book_id, str) or not isinstance(entries, list):
                    raise ValueError("Waiting list mapping must map book_id strings to lists.")
                for idx, entry in enumerate(entries):
                    if not isinstance(entry, dict):
                        raise ValueError(f"Waiting entry {idx} for '{book_id}' must be an object.")
                    if not isinstance(entry.get("student_id"), str) or not entry["student_id"].strip():
                        raise ValueError(
                            f"Waiting entry {idx} for '{book_id}' is missing a valid 'student_id'."
                        )
                    bp = entry.get("base_priority")
                    if isinstance(bp, bool) or not isinstance(bp, (int, float)):
                        raise ValueError(
                            f"Waiting entry {idx} for '{book_id}' has invalid 'base_priority'."
                        )
                    et = entry.get("enqueue_tick")
                    if isinstance(et, bool) or not isinstance(et, int):
                        raise ValueError(
                            f"Waiting entry {idx} for '{book_id}' has invalid 'enqueue_tick'."
                        )
                    if "seq" in entry and (
                        isinstance(entry["seq"], bool) or not isinstance(entry["seq"], int)
                    ):
                        raise ValueError(f"Waiting entry {idx} for '{book_id}' has invalid 'seq'.")

        if "meta" not in loaded or loaded["meta"] is None:
            loaded["meta"] = copy.deepcopy(default_state["meta"])
        elif not isinstance(loaded["meta"], dict):
            raise ValueError("Persisted field 'meta' must be an object.")
        else:
            merged_meta = copy.deepcopy(default_state["meta"])
            merged_meta.update(loaded["meta"])
            if not isinstance(merged_meta.get("active_policy"), str):
                raise ValueError("Persisted field 'meta.active_policy' must be a string.")
            for seq_key in (
                "tick_counter",
                "request_seq",
                "allocation_seq",
                "tx_seq",
                "sim_seq",
                "scenario_seq",
            ):
                val = merged_meta.get(seq_key)
                if isinstance(val, bool) or not isinstance(val, int):
                    raise ValueError(f"Persisted field 'meta.{seq_key}' must be an integer.")
            loaded["meta"] = merged_meta

        return loaded

    def _preserve_corrupt_backup(self, raw_bytes: bytes) -> Path:
        """Write and verify a timestamped quarantine backup of corrupt store bytes."""
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup_path = self.file_path.with_name(f"{self.file_path.name}.corrupt.{timestamp}.bak")
        suffix = 1
        while backup_path.exists():
            backup_path = self.file_path.with_name(
                f"{self.file_path.name}.corrupt.{timestamp}_{suffix}.bak"
            )
            suffix += 1

        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(
            prefix=".library_flow_corrupt_",
            suffix=".tmp",
            dir=str(self.file_path.parent),
        )
        try:
            with os.fdopen(fd, "wb") as tmp_file:
                tmp_file.write(raw_bytes)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())
            os.replace(tmp_path, backup_path)
        except Exception:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            raise

        if not backup_path.is_file() or backup_path.read_bytes() != raw_bytes:
            raise OSError(f"Failed to verify corrupt JSON backup at '{backup_path}'.")
        return backup_path

    def load(self) -> dict[str, Any]:
        """
        Load persisted library state from disk.
        Initializes and persists a fresh default JSON file if missing or empty.
        Quarantines corrupt non-empty data to a verified backup before recovery.
        """
        if not self.file_path.exists():
            default_state = create_empty_state()
            self.save(default_state)
            return default_state

        try:
            raw_bytes = self.file_path.read_bytes()
        except OSError as exc:
            logger.warning(
                "Failed to read persistence file '%s'; leaving original untouched: %s",
                self.file_path,
                exc,
            )
            raise

        if not raw_bytes.strip():
            default_state = create_empty_state()
            self.save(default_state)
            return default_state

        try:
            raw_text = raw_bytes.decode("utf-8").strip()
            loaded = json.loads(raw_text)
            return self._validate_and_normalize_state(loaded)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError) as exc:
            try:
                backup_path = self._preserve_corrupt_backup(raw_bytes)
            except Exception as backup_exc:
                logger.warning(
                    "Corrupt JSON detected in '%s' (%s), and backup preservation failed (%s); "
                    "leaving original file untouched.",
                    self.file_path,
                    exc,
                    backup_exc,
                )
                raise

            logger.warning(
                "Corrupt JSON detected in '%s' (%s). Quarantined original data to '%s' "
                "and initialized a clean default state.",
                self.file_path,
                exc,
                backup_path,
            )
            default_state = create_empty_state()
            self.save(default_state)
            return default_state

    def save(self, state: dict[str, Any]) -> None:
        """
        Atomically persist library state to JSON on disk.
        Writes to a temporary file in the target directory before replacing.
        """
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(state, indent=2, ensure_ascii=False)

        fd, tmp_path = tempfile.mkstemp(
            prefix=".library_flow_",
            suffix=".tmp",
            dir=str(self.file_path.parent),
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as tmp_file:
                tmp_file.write(serialized)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())
            os.replace(tmp_path, self.file_path)
        except Exception:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            raise

    def reset(self) -> dict[str, Any]:
        """Reset persisted storage to a clean empty state and return it."""
        empty = create_empty_state()
        self.save(empty)
        return empty
