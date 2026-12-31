# BRIEF: judge-calibration: one definition of confidence, and Brier tracking (seed bank #2)

You are on branch `judge-calibration` of builder-ide (a ProArt worktree of main). Read:
- `docs/research/seeds.md`, top ten #2 (B15): Brier-score calibration tracking, and one definition of confidence to compute it against;
- `core/judge/` (its gate uses τ = 0.5 for d1-2B; the hysteresis standing gate);
- `docs/lab/exp-judge-tiles-coldstart.md`, `docs/lab/exp-hysteresis-d1.md`, `docs/lab/exp-clef-cascade.md` (Clef's lopsided booleans, the teacher-student plateau);
- `docs/research/liquid-study.md` (d1-2B's errors all below 0.5);
- `CLAUDE.md`, including the documentation rule: explain mechanisms, never claim.

## Build (tests first)
1. **One definition of confidence** across the backends (d1, Jev, Clef, the fake):
   - from each backend's returned distribution, define confidence the same way (e.g. the top probability, or the margin; choose, justify and document);
   - record which definition every ledger row used.
2. **Calibration tracking.** Per (backend, model, task) record:
   - the Brier score;
   - expected calibration error over reliability bins;
   - the reliability curve.

   Compute it from the ledger's judgment rows once outcomes are known (the tiles' outcomes, the critic's verdicts, the owner's keep). A nightly job writes a calibration report; the morning report carries one line per drifting model.
3. **Recalibration as a parameter:**
   - temperature scaling or isotonic regression fitted per (backend, task) on held-out outcomes, with the gate's τ read from the calibrated scale;
   - Clef's lopsided booleans are the test case.

   A recalibration is kept only if it improves held-out Brier; the paired-gate idea from the cascade.
4. **Measure** on the data we have (the tiles rig, the cold-start run, liquid-study's d1 traces, clef-cascade's results files in `docs/lab/clef-cascade-scripts/` or `/home/proart/lm-wt/clef-cascade/results`). Report each model's Brier and ECE before and after recalibration.

Write `docs/lab/exp-judge-calibration.md` (mechanisms, numbers with the machine state, reproduce, verdict as a plain finding) and update `core/judge/README.md`. Commit small, well-messaged commits; do not push; don't edit the top README. Local venv; no system installs. Groq is available (`~/lm-ops/gq.py`). No sub-agents.

## CONTINUE (director, 2026-10-31 22:10): merge main into this branch
The director's merge into main conflicts in `core/judge/README.md`, `core/judge/judge.py` and `core/judge/models.py`, because judge-fixes landed on main first. Do these, then stop:
1. `git merge main` in this worktree (main is at the shared repo's `main`). Resolve the conflicts so **both** sides' behaviour survives: judge-fixes' fixes and your calibration (one confidence definition, the calibrated τ, `confidence_definition` on verdict rows). Do not drop either side's tests.
2. Run the full suite. It must not regress from main's count (1,656 passing on the Thor; the 2 `pxr` collection errors are pre-existing).
3. Review feedback to fold into `docs/lab/exp-judge-calibration.md`:
   - (a) bootstrap 95% intervals for the Brier improvements and the two anti-correlated AUCs;
   - (b) state plainly that the split is time-ordered (older half fits, newer half scores);
   - (c) a short table of the pre-calibration accuracy, Brier and ECE per cell next to the post numbers.
4. **The decoy-first finding matters beyond the judge:** d1 confidence is 0.87 when the prompt names the decoy first and it is wrong every time. Add a section, "What it means for the τ gate". Propose a fix and measure it if it is cheap on recorded data, for example randomised or both-order prompts with the confidence averaged over the two orders.
Commit with full messages. Do not push.
