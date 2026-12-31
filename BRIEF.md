# BRIEF: tiles-retrieval: the reflex front of the tiles system (seed bank #1, pincher-fit step 1)

You are on branch `tiles-retrieval` of builder-ide (a ProArt worktree of main). Read:
- `docs/research/seeds.md`, top ten #1 (D1): the retrieval front;
- `docs/research/pincher-fit.md`;
- `core/tiles/` (library, chooser, OPE);
- `core/judge/` (with its hysteresis-backed standing gate);
- `core/hysteresis/`;
- `docs/lab/exp-hysteresis-d1.md`;
- `CLAUDE.md`, including the documentation rule: explain mechanisms, never claim.

## Build (tests first)
1. **A retrieval front for `core/tiles`.** Embed (context + trigger) and each tile's description, and retrieve the top K by meaning before the bandit chooses among them.
   - **Embedder:** a parameter with a default. Start with a small local CPU model or a hashing fallback, and record which. Groq is available for a cloud embedding comparison if useful (`~/lm-ops/gq.py`, chat models only). Note that Groq has no embedding model, so prefer a local sentence-embedding model from PyPI, recorded with its licence.
2. **Pincher's score bands on top:**
   - execute directly above `τ_hi`;
   - confirm in the band between;
   - below `τ_lo`, compile: file a request to the cloud author for a new tile.

   Hold the bands steady with `core/hysteresis`, the way `core/judge` holds its escalation.
3. **Propensities:** record them through retrieval plus choice, so the OPE estimators still work.
4. **The deciding experiment** (pincher-fit's E1), offline on the tiles acceptance rig and its logs. Compare:
   - bandit only;
   - retrieval only, the pincher-style similarity;
   - retrieval then bandit.

   Measure the win rate, fast-path coverage (the share of choices made above `τ_hi`), p95 latency, and how fast each improves with plays. Use the OPE estimators for the off-policy comparisons.
5. **A `.nail`-style export** of a tile library plus its chooser state: content-addressed, with provenance. Document the format, and note how it maps to quilt-pincher's `.nail` (our crew's repo, approved to read and use).

Write `docs/lab/exp-tiles-retrieval.md`: mechanisms, numbers with the machine state, reproduce, verdict as a plain finding. Update `core/tiles/README.md`. Commit small, well-messaged commits; do not push; don't edit the top README. Local venv; no system installs; no sub-agents.
