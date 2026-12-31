# BRIEF: hysteresis-d1: give core/hysteresis its first real caller

Item 3 of `docs/research/liquid-study.md` Part 3. Read that item, plus:
- `core/hysteresis/README.md` and `docs/lab/exp-hysteresis-gate.md` (the gate, measured on synthetic traces);
- `core/judge/` (just merged: the confidence gate as policy, the escalation ladder, `StandingGate`);
- `docs/lab/exp-judge-tiles-coldstart.md`.

**The data:** real d1 probability traces recorded on the Thor by the liquid study are in `.traces/` (`exp_c_trace_*.json`, `exp_c_hysteresis_*.json`). Read the study's §4.3 for how they were made.

## The job (tests first)
1. **Replay the real d1 traces** through `core/hysteresis` across a sweep of (upper, lower, dwell). Measure flicker count, decision latency, and agreement with the ground truth the study recorded. Compare with a single threshold, and with `core/judge`'s current τ gate. Pick the configuration by a stated rule (fewest flickers subject to a latency bound), as a parameter with a default.
2. **Wire it:** where a judgment drives a state that persists across ticks (`StandingGate` in `core/judge`, the escalation trigger of the ladder), route it through the hysteresis gate with the chosen configuration. Tests cover:
   - a wandering confidence no longer flips the standing state;
   - a real drop still escalates within the latency bound.
3. **Write** `docs/lab/exp-hysteresis-d1.md` (hypothesis, the traces, the sweep table, the choice and why, reproduce, verdict). Update the READMEs of `core/hysteresis` and `core/judge`.

Commit small, well-messaged commits on this branch; do not push; don't edit the top README. No hardware runs needed (the traces are recorded); a local venv here. Groq is available for cheap LLM calls (`~/lm-ops/gq.py`), though this job shouldn't need it. No sub-agents.

## DOCUMENTATION RULE (Casey, 2026-10-31): explain mechanisms, never claim
In every README and doc you write, **never** use "breakthrough", "ah-ha", "game-changer" or similar labels, verdict lines included (rewrite e.g. "Verdict: BREAKTHROUGH" as a plain finding). Let engineers reach that understanding themselves. For each result, explain:
1. **the hardware fact** (e.g. sm_110 tensor cores take e2m1 with per-16 UE4M3 block scales);
2. **why the previous path could not use it** (e.g. it dequantised to BF16 first and never touched the FP4 units);
3. **what the new path does differently;**
4. **the measured numbers,** with the box state beside them;
5. **what it makes possible,** built up to the concrete applications in our products.
