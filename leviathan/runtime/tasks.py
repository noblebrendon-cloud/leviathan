"""Clock-governed Leviathan runtime tasks."""
from __future__ import annotations

import dataclasses
import io
import json
import os
import shutil
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

from signal_agent.core.clock.clock import SystemClock
from leviathan.cli.leviathan_cli import run_pipeline
from leviathan.interaction_signals.cli.summarize_ledger import main as summarize_ledger_main
from leviathan.interaction_signals.core.engine import StateStore

_SUPPORTED_SUFFIXES = {".txt", ".json"}


@dataclasses.dataclass(frozen=True)
class LeviathanTaskConfig:
    inbox_dir: Path = Path("runtime/inbox")
    processed_dir: Path = Path("runtime/processed")
    ledger_path: Path = Path("signal_agent/leviathan/interaction_signals/ledger.jsonl")
    actor_id: str = "cli_user"
    thread_id: str = "cli_thread"
    ingest_interval_seconds: float = 1.0
    integrity_interval_seconds: float = 30.0
    adaptive_update_interval_seconds: float = 60.0
    stability_snapshot_interval_seconds: float = 120.0
    max_files_per_tick: int = 64


def _stable_round(value: float | None) -> float | None:
    if value is None:
        return None
    return round(float(value), 6)


def _next_processed_path(processed_dir: Path, filename: str) -> Path:
    candidate = processed_dir / filename
    if not candidate.exists():
        return candidate

    src = Path(filename)
    for index in range(1, 10_000):
        alt = processed_dir / f"{src.stem}.dup{index}{src.suffix}"
        if not alt.exists():
            return alt
    raise RuntimeError(f"unable to allocate processed path for {filename}")


def _move_to_processed(src: Path, processed_dir: Path) -> Path:
    dst = _next_processed_path(processed_dir, src.name)
    shutil.move(str(src), str(dst))
    return dst


def _iter_inbox_files(inbox_dir: Path) -> list[Path]:
    candidates = [p for p in inbox_dir.iterdir() if p.is_file() and p.suffix.lower() in _SUPPORTED_SUFFIXES]
    return sorted(candidates, key=lambda p: p.name)


def _load_event_file(path: Path, default_actor: str, default_thread: str) -> tuple[str, str, str]:
    suffix = path.suffix.lower()
    if suffix == ".txt":
        text = path.read_text(encoding="utf-8")
        return text, default_actor, default_thread

    if suffix == ".json":
        data: Any = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("json event must be an object")

        text = data.get("text")
        actor = data.get("actor", data.get("actor_id", default_actor))
        thread = data.get("thread", data.get("thread_id", default_thread))

        event_obj = data.get("event")
        if isinstance(event_obj, dict):
            text = event_obj.get("text", text)
            actor = event_obj.get("actor_id", actor)
            thread = event_obj.get("thread_id", thread)

        if not isinstance(text, str) or not text.strip():
            raise ValueError("json event missing non-empty text")
        if not isinstance(actor, str) or not actor.strip():
            actor = default_actor
        if not isinstance(thread, str) or not thread.strip():
            thread = default_thread
        return text, actor, thread

    raise ValueError(f"unsupported file suffix: {path.suffix}")


class LeviathanTaskRuntime:
    """Deterministic in-memory runtime for clock-governed Leviathan tasks."""

    def __init__(self, config: LeviathanTaskConfig, log_fn=print) -> None:
        self.config = config
        self._log = log_fn
        self.store = StateStore()
        self._seq = 1
        self._controller_snapshot: dict[str, Any] | None = None
        self._last_stability_snapshot: dict[str, Any] | None = None

        self.config.inbox_dir.mkdir(parents=True, exist_ok=True)
        self.config.processed_dir.mkdir(parents=True, exist_ok=True)
        self.config.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        self.config.ledger_path.touch(exist_ok=True)

    @property
    def sequence(self) -> int:
        return self._seq

    def _record_last_result(self, payload: dict[str, Any]) -> None:
        controller = payload.get("controller", {})
        policy = payload.get("policy", {})
        event = payload.get("event", {})
        self._last_stability_snapshot = {
            "event_id": event.get("event_id"),
            "V": controller.get("V"),
            "dV": controller.get("dV"),
            "mode": payload.get("signal", {}).get("mode"),
            "reasons": policy.get("reasons", []),
        }

    def process_inbox_once(self) -> None:
        """Process at most max_files_per_tick inbox files and return immediately."""
        limit = max(1, int(self.config.max_files_per_tick))
        processed_count = 0
        for file_path in _iter_inbox_files(self.config.inbox_dir):
            if processed_count >= limit:
                break
            try:
                text, actor, thread = _load_event_file(
                    file_path, self.config.actor_id, self.config.thread_id
                )
                payload = run_pipeline(
                    text=text,
                    actor_id=actor,
                    thread_id=thread,
                    store=self.store,
                    seq=self._seq,
                    ledger_path=self.config.ledger_path,
                )
                self._seq += 1
                self._record_last_result(payload)
                _move_to_processed(file_path, self.config.processed_dir)
                self._log(f"[Leviathan] processed event: {file_path.name}")
                self._log("[Leviathan] ledger append ok")
            except Exception as exc:
                self._log(f"[Leviathan] failed event: {file_path.name} ({exc})")
                error_dst = self.config.processed_dir / f"{file_path.stem}.error{file_path.suffix}"
                if error_dst.exists():
                    error_dst = _next_processed_path(self.config.processed_dir, error_dst.name)
                shutil.move(str(file_path), str(error_dst))
            processed_count += 1

    def ledger_integrity_sweep(self) -> None:
        """Run deterministic ledger parser as integrity check."""
        if not self.config.ledger_path.exists():
            return
        sink = io.StringIO()
        with redirect_stdout(sink), redirect_stderr(sink):
            code = summarize_ledger_main(
                [
                    "--ledger",
                    str(self.config.ledger_path),
                    "--top-dyads",
                    "1",
                    "--top-actors",
                    "1",
                ]
            )
        if code != 0:
            raise RuntimeError(f"ledger integrity check failed with code={code}")

    def adaptive_update(self) -> None:
        """Snapshot deterministic adaptive controller state."""
        params = dataclasses.asdict(self.store.system_params)
        metrics = dataclasses.asdict(self.store.system_metrics)
        self._controller_snapshot = {
            "controller_params": {k: _stable_round(v) if isinstance(v, float) else v for k, v in params.items()},
            "tuning_metrics": {k: _stable_round(v) if isinstance(v, float) else v for k, v in metrics.items()},
        }

    def stability_snapshot(self) -> None:
        """Emit a deterministic stability snapshot update log."""
        if self._last_stability_snapshot is None:
            self._last_stability_snapshot = {"status": "idle"}
        self._log("[Leviathan] stability update complete")

    def flush_ledger(self) -> None:
        self.config.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with self.config.ledger_path.open("ab") as handle:
            handle.flush()
            os.fsync(handle.fileno())

    def shutdown(self) -> None:
        self.flush_ledger()


def _safe_task(name: str, fn, log_fn):
    def _wrapped() -> None:
        try:
            fn()
        except Exception as exc:
            log_fn(f"[Leviathan] task {name} failed: {exc}")

    return _wrapped


def _normalize_config(config: LeviathanTaskConfig | dict[str, Any] | None) -> LeviathanTaskConfig:
    if config is None:
        return LeviathanTaskConfig()
    if isinstance(config, LeviathanTaskConfig):
        return config
    if not isinstance(config, dict):
        raise TypeError("config must be LeviathanTaskConfig, dict, or None")

    kwargs = dict(config)
    for key in ("inbox_dir", "processed_dir", "ledger_path"):
        if key in kwargs and kwargs[key] is not None:
            kwargs[key] = Path(kwargs[key])
    return LeviathanTaskConfig(**kwargs)


def register_leviathan_tasks(clock: SystemClock, config: LeviathanTaskConfig | dict[str, Any] | None):
    """Register Leviathan as clock-governed deterministic service tasks."""
    cfg = _normalize_config(config)
    runtime = LeviathanTaskRuntime(cfg)

    clock.register_task(
        "leviathan_inbox_ingest",
        cfg.ingest_interval_seconds,
        _safe_task("leviathan_inbox_ingest", runtime.process_inbox_once, print),
    )
    clock.register_task(
        "leviathan_ledger_integrity",
        cfg.integrity_interval_seconds,
        _safe_task("leviathan_ledger_integrity", runtime.ledger_integrity_sweep, print),
    )
    clock.register_task(
        "leviathan_adaptive_update",
        cfg.adaptive_update_interval_seconds,
        _safe_task("leviathan_adaptive_update", runtime.adaptive_update, print),
    )
    clock.register_task(
        "leviathan_stability_snapshot",
        cfg.stability_snapshot_interval_seconds,
        _safe_task("leviathan_stability_snapshot", runtime.stability_snapshot, print),
    )
    clock.register_shutdown_hook(runtime.shutdown)
    return runtime
