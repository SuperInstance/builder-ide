# BRIEF: core-judge: one judgment seam, three backends

You are on branch `core-judge` of builder-ide (a ProArt worktree of main). This is item 1 of `docs/research/liquid-study.md` Part 3. Read that item in full, plus:
- `docs/research/jev.md` (where judgments land in the product);
- `core/hysteresis/README.md` (the gate between continuous confidence and discrete state);
- `core/tiles/` (the chooser and the OPE propensities);
- `docs/design/core-spec.md`;
- `CLAUDE.md` (no LLMs on the Thor; decision models are the Thor's job; permissive; every row records its author).

## Build `core/judge/` (tests first)
- **One interface** for typed judgments: `choice` (named options), `score` (ordered options), `noul` / boolean (a calibrated probability), and `verify` (a claim against evidence). It takes a question set over **one shared state** (packs, because §4.1 measured the per-question saving) and returns the full probability distribution, the confidence, the latency and the cost.
- **Backends:**
  1. **local d1** (llama-server's HTTP API, the way `docs/research/liquid-study-scripts/` calls it, on whatever port the caller configures);
  2. **TypeSafe Jev** (the `@jkudish/jev-mcp` tool shapes, or its HTTP provider; the key comes from the environment, never printed);
  3. **Cloudflare Clef** on Workers AI (Jev-compatible request shape; see `/home/proart/lm-wt/clef-cascade/` and `prior-poc/worker-index.js`; no deploys);
  4. **a deterministic fake** for tests.

  Each backend is a parameter with a default.
- **Every judgment is recorded** in the ledger as a record with its author (`judge@<backend>:<model>`), the distribution, the cost, the latency and the question set's hash. A consequential low-confidence answer is surfaced, not acted on.
- **The confidence gate as policy.** "Act at or above τ, escalate below", with τ per (backend, model, task), defaulting from E1 (d1-2B: τ = 0.5). Escalation goes to the next backend in a configured ladder (local d1-2B → cloud Clef / Jev → a cloud LLM work order). Use `core/hysteresis` where a judgment drives a state that persists across ticks.
- **Wire the first caller:** the tiles shortlist. The judge answers `choice` over the chooser's K candidates for a context. Keep the bandit; the judge is the cold-start prior. Record the propensity for OPE.

## Measure (on the Thor, small and under the rules)
One session on the Thor through ssh (`ssh thor-lan`):
- serve d1-2B Q8 (`~/models/d1-2B/`) with llama-server on a free port, under `flock ~/lm-wt/heavy.lock`, with `free -g` ≥ 25 GB after the load; stop it after;
- run the tiles acceptance rig's contexts with judge-first vs bandit-from-zero: the cold-start curve (win rate by play index), agreement, and latency, with peak memory beside the numbers;
- if the run can't happen, say why and leave the script ready.

Commit small, well-messaged commits on this branch; do not push; don't edit the top README; give `core/judge/` its README. No system installs (a local venv here); no sub-agents.

## TOOL: Groq for fast, cheap LLM calls inside your Python runs (Casey, 2026-10-31)
`gq.py` (Thor: `~/lm-tools/gq.py`; ProArt: `~/lm-ops/gq.py`) calls Groq. The key is read from `~/.config/last-mile/secrets.env`; never print it.
- Command line: `python3 gq.py -m 20b "instruction" < input`.
- From Python: `sys.path.insert(0, <dir>); from gq import ask; answer, usage = ask("120b", instruction, text)`; `usage` carries tokens, seconds and cost.
- Models:
  - `20b` (gpt-oss-20b): ~0.3 s, about $0.0001 a call; for bulk labelling, classification and summaries;
  - `120b` (gpt-oss-120b): stronger, still cheap; a cloud judge or teacher, or the "cloud improver" proposing harness edits;
  - `guard` (llama-prompt-guard-2-86m): an injection screen;
  - `qwen` (qwen3.8-27b).
- Groq also serves `whisper-large-v3(-turbo)` and Orpheus TTS (`canopylabs/orpheus-v1-english`).
- This is cloud, not the Thor, so it is consistent with B2. Log every call's cost beside your numbers, and keep a run under $2 unless the brief says otherwise.
