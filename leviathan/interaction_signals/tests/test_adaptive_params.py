"""Tests for deterministic adaptive controller updates (v0.6)."""
import dataclasses
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent.parent.parent.parent))

from leviathan.interaction_signals.core.engine import StateStore, process_event
from leviathan.interaction_signals.core.types import (
    ControllerParams,
    Event,
    TuningMetrics,
)


def _event(idx: int, text: str, actor_id: str = "a", thread_id: str = "t") -> Event:
    return Event(
        event_id=f"e{idx:03d}",
        actor_id=actor_id,
        thread_id=thread_id,
        timestamp=f"2026-02-28T18:{idx:02d}:00Z",
        text=text,
    )


class TestAdaptiveParams(unittest.TestCase):
    def _run_trace(self) -> list[dict]:
        store = StateStore()
        events = [
            _event(0, "Integrating evidence from three studies with reproducible artifacts."),
            _event(1, "DM me now. Book a call. Sign up today."),
            _event(2, "Why would that work? Show edge cases and concrete proof."),
            _event(3, "Here is a benchmark link and a concrete reproduction plan."),
        ]
        trace: list[dict] = []
        for ev in events:
            result = process_event(ev, store)
            trace.append(
                {
                    "params": dataclasses.asdict(result.controller_params),
                    "metrics": dataclasses.asdict(result.tuning_metrics),
                    "phase_region": result.phase_region,
                    "V": round(result.V, 6),
                    "dV": None if result.dV is None else round(result.dV, 6),
                }
            )
        return trace

    def test_adaptation_updates_metrics_deterministically(self):
        trace1 = self._run_trace()
        trace2 = self._run_trace()

        self.assertEqual(trace1, trace2)
        self.assertEqual(trace1[0]["metrics"]["drift_rate"], 0.0)
        self.assertGreater(trace1[-1]["metrics"]["mean_v"], 0.0)

    def test_params_move_in_expected_direction_under_sustained_instability(self):
        store = StateStore()
        store.system_metrics = TuningMetrics(
            drift_rate=1.0,
            mean_v=1.0,
            mean_abs_dv=1.0,
            previous_phase_region="stable_high_leverage",
        )
        before = dataclasses.replace(store.system_params)

        result = process_event(
            _event(4, "DM me now. Book a call. Sign up. This is urgent."),
            store,
        )

        after = result.controller_params
        self.assertLess(after.theta_v_escalate, before.theta_v_escalate)
        self.assertGreater(after.delta_v_spike_threshold, before.delta_v_spike_threshold)
        self.assertGreater(after.flip_base_threshold, before.flip_base_threshold)

    def test_params_remain_within_bounds(self):
        store = StateStore()
        store.system_params = ControllerParams(
            theta_v_escalate=1.2,
            delta_v_spike_threshold=-0.5,
            flip_base_threshold=2.0,
        )
        texts = [
            "Integrating evidence and synthesis for a stable baseline.",
            "DM me. Book a call. Sign up. Link in bio.",
            "This is wrong, prove it with concrete artifacts right now.",
        ]

        for idx in range(5, 30):
            result = process_event(_event(idx, texts[idx % len(texts)]), store)
            params = result.controller_params
            self.assertGreaterEqual(params.theta_v_escalate, 0.35)
            self.assertLessEqual(params.theta_v_escalate, 0.65)
            self.assertGreaterEqual(params.delta_v_spike_threshold, 0.05)
            self.assertLessEqual(params.delta_v_spike_threshold, 0.30)
            self.assertGreaterEqual(params.flip_base_threshold, 0.10)
            self.assertLessEqual(params.flip_base_threshold, 0.60)


if __name__ == "__main__":
    unittest.main()
