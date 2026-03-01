"""Compatibility wrappers for Leviathan runtime registration."""
from __future__ import annotations

from .tasks import LeviathanTaskConfig, LeviathanTaskRuntime, register_leviathan_tasks

# Backward-compat aliases for existing imports.
LeviathanRuntime = LeviathanTaskRuntime


def register_leviathan_runtime(*, clock, ledger_path=None, log_fn=print):
    config = LeviathanTaskConfig(ledger_path=ledger_path or LeviathanTaskConfig().ledger_path)
    return register_leviathan_tasks(clock=clock, config=config)


__all__ = [
    "LeviathanRuntime",
    "LeviathanTaskConfig",
    "LeviathanTaskRuntime",
    "register_leviathan_runtime",
    "register_leviathan_tasks",
]

