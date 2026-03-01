# Leviathan

## Problem Statement
AI deployments suffer silent unhandled states, causal drift, and non-deterministic feedback loops across systems, leading to compounding unobservable divergence.

## System Purpose
Leviathan serves as the primary governance and decision layer. It establishes a unified, deterministic framework enforcing interaction signal bounds, state stability, and required epistemic hygiene spanning operations.

## Core Components
- `/core`: Operational phase space geometry, state transition logic, and strictly bounded adaptation.
- `/diagnostic/causality`: Tools maintaining and logging epistemic causality mapping to enforce structured hypothesis vetting.
- `/cli`: Deterministic utility runtimes for offline and live event processing.

## Current Capabilities
- Converts organic linguistic variance into reliable state matrices over time.
- Geometrically represents conversational volatility via Lyapunov metrics.
- Rejects non-deterministic noise using clamped parameter stabilization.
- Generates reproducible trace ledgers for full subsystem verification.

## Deterministic Guarantees
The system avoids probabilistic variation. Re-evaluating the same sequence of interaction signatures generates strictly identical structural adaptations, policy gate states, and hash-resolvable output ledgers guaranteeing runtime determinism.

## The Causal Ledger
Observability telemetry natively identifies symptoms; it does not assign origin. Leviathan forces operators to explicitly write out the mechanics producing divergence against falsifiable bounds using continuous versioned causal logs. This terminates "causal drift" across teams assessing shared anomalies.

## CLI Usage Example
```bash
# Process a stream of interaction events into deterministic ledger JSONL
python -m leviathan.interaction_signals.cli.run_stream --emit-actions --ledger stability_audit.jsonl

# Initialize a new Causal Ledger artifact for an identified incident ID
python -m leviathan.diagnostic.causality.cli init-ledger "inc_beta_0891"
```
