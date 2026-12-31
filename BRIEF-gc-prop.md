# Brief: put general-contractor in the real night (the prop night)

Worktree `/home/proart/lm-wt/gc-prop-night`, branch `gc-prop-night` (from builder-ide `main`).
You are the lead: plan, spawn subagents for independent pieces, review, integrate.

## The gap (read `docs/fold-report-2026-11-24-gc.md` §4 first)
gc is wired in through `core/svc/gc_bridge.py` and `core/svc/gc_night.py`. `NightRunner`
(`core/night/runner.py`) accepts an optional `gc: GcSeam` (protocol near line 78: 
`contracts_for(task_id)` and a burn report). The only seam implementation, `GcNightSeam`,
finds contracts through the core store's **work orders**. But the only production night,
the prop night (`core/genbatch/night.py::run_prop_night`, driven by
`core/genbatch/__main__.py`), builds a `NightRunner` with **no** gc and has no work orders:
its tasks come from a `NightPlan`. So gc never runs in a real night.

## Goal
Make every real prop night a set of gc contracts, end to end:
1. **A prop-night seam** (e.g. `core/genbatch/gc_seam.py::PropNightGcSeam`) implementing the
   runner's `GcSeam` protocol without work orders: at night start, each plan task becomes a
   gc job (external id = task id; class `build-feature` or a better-fitting gc class; the
   acceptance = the prop critic's keep verdict expressed as gc's metric goal line; estimate =
   the plan's own per-task cost estimate from the cost model — never invented), the seat
   that runs it bids (the seat = the executor/generator name; bid = the cost model's p80 if
   available, else gc's prior), and the award is recorded. Burn checkpoints flow through
   the runner's existing hook, so the 80 % stop line cuts a prop task the same way.
2. **Close** each contract when the night ends, with gc's three-valued verdict from the
   critic (kept → pass, rejected → fail, no verdict / crashed → inconclusive) and actuals
   from the measured clock.
3. **Report**: `PropNightReport` (and its `render_text`) gains a short contracts section:
   per seat — on time, inside bid, stops, and the reputation line from gc's report.
4. **On by default, fail open**: `run_prop_night` creates the seam when the gc binary is
   found (via the existing bridge lookup) and behaves exactly as before when it is not.
   A `--no-gc` flag on `python -m core.genbatch` turns it off. gc's ledger lives beside the
   prop store's data, not in the repo.
5. Reuse `gc_bridge.py`; do not duplicate subprocess code. Do not change gc's Rust code
   unless a CLI gap forces it (then add tests there too, keep `cargo test --release` green).

## Done check (paste evidence into FOLD-REPORT.md)
- From the worktree root:
  `/home/proart/projects/builder-ide/.venv-local/bin/python -m pytest -q -p no:cacheprovider --continue-on-collection-errors`
  → the FAILED/ERROR set equals `.baseline-fails.txt` (Thor-only libraries). Zero new failures.
  Build gc first (`cd tools/gc && cargo build --release`) so the gc tests do not skip.
- New tests: the seam with a scripted prop night (the genbatch tests already have fakes —
  reuse them): jobs/bids/awards written, a burn past 80 % cuts the task, closes carry the
  right three-valued verdict, the report section renders; and the same night with no gc
  binary is byte-for-byte the old report.
- Do not edit `.baseline-fails.txt`. Do not install packages into the shared venv.
- Commit on `gc-prop-night` in small, described commits (body = why). Do not push. Do not merge.
- `FOLD-REPORT.md` at the worktree root: what changed, evidence, what the Thor must verify
  on a real night (exact commands), open questions. End with `STATUS: DONE` or
  `STATUS: BLOCKED: <reason>`.
