"""Single-instance lock for Leviathan runtime processes.

The lock is implemented with atomic file creation and a JSON sidecar metadata
file. Metadata is used to diagnose lock ownership and stale lock reclaim.
"""
from __future__ import annotations

import csv
import json
import os
import re
import socket
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class LockAcquireError(RuntimeError):
    """Raised when an exclusive runtime lock cannot be acquired safely."""


@dataclass
class LockHandle:
    """Handle for an acquired runtime lock."""

    lock_path: Path
    metadata_path: Path
    _fd: int
    _released: bool = False

    def release(self) -> None:
        """Release lock and metadata files."""
        if self._released:
            return
        self._released = True

        try:
            os.close(self._fd)
        except OSError:
            pass

        _unlink_if_exists(self.metadata_path)
        _unlink_if_exists(self.lock_path)


def _now_iso_utc() -> str:
    timestamp = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    return timestamp.replace("+00:00", "Z")


def _unlink_if_exists(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        return


def _metadata_path(lock_path: Path) -> Path:
    return lock_path.with_name(f"{lock_path.name}.json")


def _read_metadata(path: Path) -> dict[str, Any] | None:
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError:
        return None

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    return payload


def _lock_age_seconds(lock_path: Path) -> float | None:
    try:
        stat = lock_path.stat()
    except FileNotFoundError:
        return None
    except OSError:
        return None
    return max(0.0, datetime.now(timezone.utc).timestamp() - stat.st_mtime)


def _pid_alive_windows(pid: int) -> bool | None:
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            check=False,
            encoding="utf-8",
            errors="ignore",
        )
    except OSError:
        return None

    if proc.returncode != 0:
        return None

    output = proc.stdout or ""
    for line in output.splitlines():
        striped = line.strip()
        if not striped:
            continue
        if striped.upper().startswith("INFO:"):
            return False
        try:
            row = next(csv.reader([striped]))
        except Exception:
            continue
        if len(row) >= 2 and re.fullmatch(r"\d+", row[1] or "") and int(row[1]) == pid:
            return True

    return False


def _pid_alive(pid: int) -> bool | None:
    if pid <= 0:
        return False

    if os.name == "nt":
        return _pid_alive_windows(pid)

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return None
    return True


def _build_metadata() -> dict[str, Any]:
    return {
        "argv": list(sys.argv),
        "host": socket.gethostname(),
        "pid": os.getpid(),
        "python": sys.executable,
        "started_at": _now_iso_utc(),
    }


def _write_metadata(path: Path, payload: dict[str, Any]) -> None:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    tmp_path = path.with_name(f"{path.name}.tmp.{os.getpid()}")
    try:
        tmp_path.write_text(encoded + "\n", encoding="utf-8")
        os.replace(tmp_path, path)
    finally:
        _unlink_if_exists(tmp_path)


def _create_lock(lock_path: Path, metadata_path: Path) -> LockHandle:
    fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        os.write(fd, f"{os.getpid()}\n".encode("ascii"))
        try:
            os.fsync(fd)
        except OSError:
            pass
        _write_metadata(metadata_path, _build_metadata())
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        _unlink_if_exists(metadata_path)
        _unlink_if_exists(lock_path)
        raise
    return LockHandle(lock_path=lock_path, metadata_path=metadata_path, _fd=fd)


def _stale_decision(
    *,
    lock_path: Path,
    metadata_path: Path,
    ttl_seconds: int,
) -> tuple[bool | None, str]:
    age_seconds = _lock_age_seconds(lock_path)
    if age_seconds is None:
        return None, "lock file disappeared during staleness check"

    payload = _read_metadata(metadata_path)
    if payload is None:
        if age_seconds > ttl_seconds:
            return True, (
                f"metadata missing_or_invalid and lock age={age_seconds:.0f}s exceeds ttl={ttl_seconds}s"
            )
        return None, (
            f"metadata missing_or_invalid and lock age={age_seconds:.0f}s within ttl={ttl_seconds}s"
        )

    pid_value = payload.get("pid")
    host_value = payload.get("host")

    if not isinstance(pid_value, int):
        if age_seconds > ttl_seconds:
            return True, (
                f"metadata pid invalid and lock age={age_seconds:.0f}s exceeds ttl={ttl_seconds}s"
            )
        return None, (
            f"metadata pid invalid and lock age={age_seconds:.0f}s within ttl={ttl_seconds}s"
        )

    current_host = socket.gethostname()
    if isinstance(host_value, str) and host_value and host_value != current_host:
        if age_seconds > ttl_seconds:
            return True, (
                f"lock host={host_value} differs from current host={current_host}; "
                f"age={age_seconds:.0f}s exceeds ttl={ttl_seconds}s"
            )
        return None, (
            f"lock host={host_value} differs from current host={current_host}; "
            f"age={age_seconds:.0f}s within ttl={ttl_seconds}s"
        )

    pid_alive = _pid_alive(pid_value)
    if pid_alive is True:
        return False, f"lock held by live pid={pid_value}"
    if pid_alive is False:
        return True, f"lock pid={pid_value} is not alive"
    return None, f"unable to determine liveness for pid={pid_value}"


def _reclaim_stale(lock_path: Path, metadata_path: Path) -> None:
    _unlink_if_exists(metadata_path)
    _unlink_if_exists(lock_path)


def acquire_lock(lock_path: Path, ttl_seconds: int) -> LockHandle:
    """
    Acquire an exclusive lock for daemon single-instance safety.

    Returns a lock handle that must be released.
    Raises LockAcquireError when the lock is currently held or cannot be safely reclaimed.
    """
    if ttl_seconds < 0:
        raise ValueError("ttl_seconds must be >= 0")

    lock_path.parent.mkdir(parents=True, exist_ok=True)
    metadata_path = _metadata_path(lock_path)

    try:
        return _create_lock(lock_path, metadata_path)
    except FileExistsError:
        decision, detail = _stale_decision(
            lock_path=lock_path,
            metadata_path=metadata_path,
            ttl_seconds=ttl_seconds,
        )
        if decision is False:
            raise LockAcquireError(f"lock already held: {detail}")
        if decision is None:
            raise LockAcquireError(f"lock exists and staleness is unknown: {detail}")

        _reclaim_stale(lock_path, metadata_path)
        try:
            return _create_lock(lock_path, metadata_path)
        except FileExistsError as exc:
            raise LockAcquireError(
                "lock already held by another process during stale reclaim"
            ) from exc

