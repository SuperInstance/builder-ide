# Plan: the general contractor in the real night (the prop night)

**Worktree** `/home/proart/lm-wt/gc-prop-night`, branch `gc-prop-night` (from
builder-ide `main` at `daba9ae`).

**The gap.** `gc` is wired into the core through `core/svc/gc_bridge.py` (the
fail-open bridge) and `core/svc/gc_night.py` (`GcNightSeam`, the seam that
finds contracts through the core store's **work orders**). `NightRunner`
takes an optional `gc: GcSeam` (`core/night/runner.py:74-87`) and reports the
burn through it; gc's 80 % stop line then cuts the task
(`core/night/runner.py:717-763`).

The only production night — the prop night (`core/genbatch/night.py::run_prop_night`,
driven by `core/genbatch/__main__.py`) — builds its `NightRunner` with **no**
gc and has no work orders: its tasks come from a `NightPlan`. So gc never
runs in a real night.

**The goal.** Make every real prop night a set of gc contracts, end to end:
the night's tasks become gc jobs, the seat bids and is awarded, the burn is
checkpointed through the runner's existing hook (so the 80 % stop line cuts a
prop task the same way), each contract is closed at the morning with a
three-valued verdict from the prop critic, and the morning says so. On by
default, fail open, `--no-gc` to turn it off.

**Global constraints (bind every task).**

1. **Nothing is invented.** Every number the seam hands gc comes from the
   plan, the cost model or the measured clock. A number that does not say
   where it came from is a number somebody typed.
2. **Reuse `core/svc/gc_bridge.py`.** Do not write a second subprocess path.
   Extend the bridge additively where a gap forces it.
3. **Do not change gc's Rust code** (`tools/gc/src/`) — the CLI already
   carries every flag this work needs. If a gap is found, stop and report it.
4. **Fail open.** A missing binary, a failing gc, an unreadable ledger: the
   night carries on exactly as it did before gc existed, and nothing raises.
5. **The seam stays behind the runner's protocol.** `core/night/runner.py`
   must not change: the burn flows through the existing `_report_gc_burn`
   hook.
6. **No new packages.** Nothing installed into
   `/home/proart/projects/builder-ide/.venv-local` or anywhere else.
7. **No new audit-event types.** `core/night/events.py` is closed. gc's
   records ride in gc's own ledger.
8. **Every package a task touches keeps its README current**
   (`core/genbatch/README.md`, `core/night/cost/README.md`,
   `core/svc/README.md`).
9. **Documentation explains mechanisms; it never claims.** No
   "breakthrough", "ah-ha", "game-changer" anywhere.
10. **Do not edit `.baseline-fails.txt`.** Do not touch the top-level
    `README.md` (the director owns it).
11. **Tests run with**
    `/home/proart/projects/builder-ide/.venv-local/bin/python -m pytest -q
    -p no:cacheprovider`.

## The facts the work stands on (measured, not assumed)

### gc's CLI (`tools/gc/src/main.rs`)

- `gc job new --title T --class C --scope S --external-id ID
  --estimate-min M --budget-min M --deadline-min M [--accept-metric NAME
  --accept-at V] [--stop-ratio R] [--json]`. `--estimate-min`,
  `--budget-min` and `--deadline-min` must all be **> 0**. `--accept-metric`
  + `--accept-at` makes the job **metric-kind**; `--accept-cmd` makes it
  cmd-kind; neither makes it report-kind.
- `gc bid --job J --sub SEAT [--crew-min X] [--job-min Y] [--confidence C]
  --submit [--json]`. **Without `--crew-min` gc computes the bid** from the
  seat's track record, falling back to its prior (estimate × 1.25). **With
  `--crew-min` the seat states the bid by hand** and `job_min` defaults to
  it. `--submit` writes the row; without it, it is a dry run.
- `gc award --job J --auto [--json]` — gc picks the best eligible bid. There
  is no `--seat` to choose the winner.
- `gc checkpoint --job J --crew-used-min X [--check auto|pass|fail|
  inconclusive] [--metric name=value] [--json]`. The body carries `burn`
  (`crew_used_min / effective_bid_min`), `stop_required`, `check`,
  `metrics` and `forecast`.
- `gc close --job J --crew-min X [--job-min Y] [--metric name=value]
  [--goal-line TEXT] [--accepted] [--failed] [--check inconclusive]
  [--json]`. The body carries `acceptance_verdict` (`pass` / `fail` /
  `inconclusive`), `actual_crew_min`, `effective_bid_min`, `overrun_min`.
- **gc never measures anything.** The caller supplies the metric value with
  `--metric NAME=VALUE`; gc only compares it with the job's `--accept-at`
  (`value >= threshold` → pass, else fail; no value → inconclusive). On a
  metric-kind job `--accepted` / `--failed` are **refused** — gc decides.
  `--check inconclusive` is allowed on every kind.
- The stop rule: `stop_required = burn >= stop_ratio && check.verdict !=
  Pass`. The default `stop_ratio` is **0.8**. After a stop fires, gc
  **refuses the next checkpoint** on that job until the desk records a
  change order.
- A refusal exits **1**, prints `gc: <message>` on stderr and prints **no
  JSON**.
- The ledger is one JSON object per line: `{"seq", "ts", "kind", "body",
  "prev", "hash"}`. The row kinds are `job.new`, `bid.new`, `award`,
  `checkpoint`, `close`, `change-order`, `cancel`, `retool`.
- Classes are free-form strings; there is no class registry.

### The prop night (`core/genbatch/`)

- `core/genbatch/schedule.py::NightPlan` (a dataclass, **not** the other
  `NightPlan` in `core/night/cost/admission.py`). `plan.tasks` is the queue:
  for every request an `img:<request id>` task (the picture) and a
  `prop:<request id>` task (the mesh), the image stages first. Each `Task`
  carries `cost_estimate` (the p50 ask), `rail` (the p95 ceiling), `kind`
  (the cost model's job kind, e.g. `prop.image`, `prop.mesh.512`) and
  `owner_character` (`prop-maker`).
- `plan.model_for(task_id)` → the generator's name: `sd_xl_base_1.0` for the
  image stage, `trellis2` for the mesh stage.
- `core/genbatch/night.py::_rails_for(plan)` → the night's rails: the sum of
  the tasks' asks, × 1.5, plus a margin.
- The prop critic (`core/genbatch/critic.py`) returns a **graded** score
  0→1 plus a reason. There is no "kept"/"rejected" string in
  `core/genbatch/`: **"kept" is the runner's task state** (`kept` /
  `reverted` / `cut`, written as a `night.task.state` event and read back as
  `NightReport.tasks[].state`).
- The runner reports the burn **after** the attempt and **before** the critic
  scores (`core/night/runner.py:859` vs `:889-892`), so a checkpoint cannot
  carry the score of the attempt it is reporting. The goal line is therefore
  judged at **close**, not at the checkpoint.

### The cost model (`core/night/cost/`)

- A band carries exactly two quantiles: **p50** and **p95**
  (`core/night/cost/model.py:145-161`). There is **no p80**.
- The raw samples are stored, and `percentile(values, q)`
  (`core/night/cost/model.py:72-88`) is public — so a p80 is computable for a
  **recorded** kind.
- A **derived** kind (`prop.mesh.512`, `prop.mesh.1024`, `prop.goal`,
  `scene.goal`, `plan.intention` — `core/night/cost/model.py:229-230`) has
  no samples of its own: `_derived_band` sums the **parts'** p50 and p95.

---

## Task 1: the bridge's two gaps — a bid the seat states, and a metric at the close

`core/svc/gc_bridge.py` cannot yet do two things this work needs. Both are
additive: existing callers keep working, and no Rust changes.

**1. `GcBridge.award()` must be able to state the bid.**

```python
def award(self, *, external_id: str, seat: str, bid_min: float | None = None) -> dict | None:
```

When `bid_min` is given, pass `--crew-min <value>` to `gc bid` (the seat's
own bid). When it is None, behave exactly as today (gc computes the bid
from the seat's track record, or falls back to its prior). `--crew-min` must
come **before** `--submit` on the command line, because gc's hand-rolled
parser takes the next token as a flag's value unless it starts with `--`.

**2. `GcBridge.close()` must be able to supply a metric.**

```python
def close(
    self,
    *,
    external_id: str,
    crew_min: float,
    verdict: str | None = None,
    job_min: float | None = None,
    goal_line: str | None = None,
    metrics: dict[str, float] | None = None,
) -> dict | None:
```

When `metrics` is given, pass `--metric name=value` for each entry (the same
`_num` formatting the checkpoint already uses). The existing verdict mapping
is **unchanged**: `pass` → `--accepted`, `fail` → `--failed`,
`inconclusive` → `--check inconclusive`, and on a cmd- or metric-kind job
neither `--accepted` nor `--failed` is sent — gc decides from the metric.

**Tests** (`tests/test_gc_bridge.py`, extend it):

- A hand bid reaches gc: with the real binary (skip with a stated reason
  when it is absent), a job awarded with `bid_min=42.0` holds a `bid.new`
  row whose `crew_min` is `42.0` and whose `computed` is `False`; without
  `bid_min` the row's `computed` is `True`.
- A metric reaches gc: closing a metric-kind job with
  `metrics={"prop_kept": 1.0}` and a job opened with
  `--accept-metric prop_kept --accept-at 1.0` writes a `close` row whose
  `acceptance_verdict` is `pass`.
- The existing behaviour is unchanged: `close` without `metrics` writes the
  same rows it wrote before.

Keep the module's docstring honest: it says what the bridge is for, what it
stubs, how to run its tests and how it connects to the rest. Update it if
the new parameters change what the bridge is.

**Files you own:** `core/svc/gc_bridge.py`, `tests/test_gc_bridge.py`,
`core/svc/README.md` (only if the bridge's description changes).

**Report to:** `.superpowers/sdd/2026-11-25-gc-prop-night/task-1-report.md`

---

## Task 2: the cost model's p80

The seat's bid is "the cost model's p80 if available, else gc's prior". The
cost model has **no p80** today: a band carries p50 and p95 only. This task
adds the p80, without inventing it.

**1. `CostModel.p80_minutes(kind, *, scene=None) -> float | None`** in
`core/night/cost/model.py`.

- For a **recorded** kind: the p80 of the kind's recorded samples' wall
  seconds, in minutes — the same `percentile()` helper and the same
  convention (`_estimate` uses it for p50 and p95).
- For a **derived** kind: the **sum of its parts' p80s**, the way
  `_derived_band` sums the parts' p50 and p95. If any part has no p80 of its
  own, the derived kind has none either → `None`.
- `None` when the kind is unknown, has no samples, or has a part with no
  distribution. **Never a made-up number.**
- `prop.mesh.1024` carries the same resolution adjustment the band carries
  (`_at_resolution`): the p80 of `prop.1024` minus the p80 of `prop.512`,
  added to the p80 of the 512³ stage. If either resolution's p80 is
  unavailable, the whole thing is `None`.

Keep the derivation in one place. `_derived_band` already knows each
derived kind's parts — reuse that structure rather than repeating the parts
list in a second place.

**2. `price_p80(kind, *, count=1, scene=None, model=None) -> float | None`**
in `core/night/cost/pricing.py`, next to `price_job`. It returns the p80 in
wall-minutes, **scaled by `count`** the way `price_job` scales its ask and
rail by `count` (three seeds of a prop cost three p50s). It returns `None`
when the model has no p80 for that kind — the caller then falls back.

Add it to `core/night/cost/__init__.py`'s exports if that package re-exports
`price_job`.

**Tests** (`tests/night/test_cost.py`, extend it):

- A recorded kind's p80 is the p80 of its samples: for `prop.image`,
  `p80_minutes("prop.image")` equals
  `percentile([s.wall_seconds for s in record.samples], 0.80) / 60.0`.
- The p80 is at or above the p50 and at or below the p95 for a recorded kind
  with enough samples (the percentile is monotone in q; assert the ordering
  that holds for the recorded data).
- A derived kind's p80 is the sum of its parts' p80s: for `prop.mesh.512`,
  it equals `p80_minutes("prop.night.512") + p80_minutes("mesh.repair") +
  p80_minutes("mesh.measure")` — **when those parts have samples**. Assert
  the equality only where it holds; where a part has no distribution, assert
  `None` instead of a number.
- `price_p80(kind, count=3)` is three times `price_p80(kind, count=1)`.
- An unknown kind returns `None` rather than raising.

**Files you own:** `core/night/cost/model.py`, `core/night/cost/pricing.py`,
`core/night/cost/__init__.py`, `core/night/cost/README.md`,
`tests/night/test_cost.py`.

**Report to:** `.superpowers/sdd/2026-11-25-gc-prop-night/task-2-report.md`

---

## Task 3: the prop night's seam

The new module `core/genbatch/gc_seam.py` holds `PropNightGcSeam` — the
prop night's window onto the general contractor — and `PropContractRow`, the
row the morning shows.

### The contract

Each **plan task** is one gc contract:

| gc | the prop night | from |
|---|---|---|
| `external_id` | the task id (`img:crate`, `prop:crate`) | the plan |
| `--title` | the task's intention | the plan |
| `--scope` | the intention plus `(gc class: <class>)` | the plan |
| `--class` | the task's `kind` (`prop.image`, `prop.mesh.512`); `build-feature` when the task has no kind | the plan |
| `--estimate-min` | the task's `cost_estimate.wall_minutes` — the p50 ask | the plan |
| `--budget-min` | the task's `rail.wall_minutes` — the p95 ceiling | the plan |
| `--deadline-min` | the night's `rails.wall_minutes` | the night's rails |
| acceptance | **metric-kind**: `--accept-metric prop_kept --accept-at 1.0` | this plan |
| the seat (`--sub`) | the generator that runs the task: `plan.model_for(task.id)` | the plan |
| the bid | the cost model's p80 of the task's kind, scaled by the task's seed count; **when the model has no p80, no `--crew-min` at all** and gc's own prior stands | the cost model |
| the award | `gc award --auto` | gc |

### The goal line

The acceptance is the prop critic's keep verdict, expressed as gc's metric
goal line: the metric is `prop_kept`, the threshold is `1.0`. The metric is
**never supplied at a checkpoint** — the critic has not scored the attempt
the checkpoint is reporting (the runner reports the burn before the critic
scores). The metric is supplied at the **close**, where the night's own
record says what the critic decided.

### The three-valued verdict

The verdict comes from the night's own record of the task's state
(`NightReport.tasks[].state`), not from a threshold invented here:

| the task's state | the contract's verdict | the metric |
|---|---|---|
| `kept` — the prop was made and the night kept it | **pass** | `prop_kept = 1.0` |
| `reverted` — the work was tried and failed | **fail** | `prop_kept = 0.0` |
| `cut` — the work was stopped (a rail, or gc's own stop line) | **inconclusive** | none |
| the task never ran | **inconclusive** | none |

`inconclusive` is gc's own third value: "it could not be judged" — not a
missed goal line.

### The seam's shape

```python
GC_METRIC = "prop_kept"       # the metric the keep verdict is measured as
GC_ACCEPT_AT = 1.0            # the threshold: kept is 1.0, rejected is 0.0

class PropNightGcSeam:
    def __init__(self, bridge, plan, *, rails, seat_for=None) -> None: ...
    def open_contracts(self) -> list[dict]: ...
    def award_contracts(self) -> list[dict]: ...
    def contracts_for(self, task_id: str) -> list[dict]: ...
    def checkpoint(self, *, external_id: str, crew_used_min: float) -> dict | None: ...
    def close_contracts(self, states: Mapping[str, str]) -> list[dict]: ...
    def contract_rows(self) -> list[PropContractRow]: ...
```

- `contracts_for(task_id)` returns
  `[{"external_id": task_id, "seat": <the generator>}]` when that task's
  contract was opened, and `[]` otherwise. The runner calls it at
  checkpoint time.
- `checkpoint` forwards to the bridge and **counts the stops**: a body with
  `stop_required` true is one stop, counted against that contract's seat.
- `close_contracts(states)` closes every contract that was opened:
  `crew_min` is the burn the night actually reported for that task (the
  seam's own last checkpoint value; `0.0` for a task that never ran), the
  verdict comes from `states`, the metric comes from the verdict, and
  `goal_line` states the goal in words (e.g. *"the prop critic kept the
  prop: every check passed"*).
- `contract_rows()` reads gc's own report — through
  `core.svc.gc_night.py::reputation_rows`, which is the module that shapes
  gc's numbers, **not** a second copy of it — and joins it with the night's
  own stop count. Every number in a row is gc's; the only number the seam
  adds is the stop count, which is the night's own.

`PropContractRow` (a pydantic model, in `core/genbatch/gc_seam.py`):

```python
class PropContractRow(BaseModel):
    seat: str
    job_class: str
    jobs: int = 0
    on_time: int | None = None
    on_time_total: int | None = None
    inside_bid: float = 0.0
    stops: int = 0
    reputation: float = 0.0
    line: str = ""
```

`reputation_rows(core, seat=..., job_class=...)` wants an object with a `.gc`
attribute. Give it one — a tiny holder around the bridge — rather than
rewriting the shaping.

**Fail open, everywhere.** A missing bridge, a failing gc, an unreadable
ledger: the seam returns an empty answer and logs once. It never raises
into the night.

**Tests** (`tests/genbatch/test_gc_seam.py`, new file) — with a **fake
bridge** (a small object with the same methods as `GcBridge`, recording
what it was asked), so these run with or without the gc binary:

- Opening the contracts writes one job per plan task, with the external id
  = the task id, the class = the task's kind, the estimate = the task's
  ask, the budget = the task's rail and the deadline = the night's rails.
- The seat bids and is awarded: the award names the generator, and the bid
  is the cost model's p80 **when the model has one** — and no bid is stated
  at all when it has not.
- The acceptance is the metric goal line: the job is opened metric-kind
  with `prop_kept` at `1.0`.
- `contracts_for` answers for an opened task and is empty for an unknown one.
- The closes carry the right three-valued verdict: `kept` → pass,
  `reverted` → fail, `cut` → inconclusive, never ran → inconclusive.
- A stop is counted against its seat.

**Files you own:** `core/genbatch/gc_seam.py` (new),
`tests/genbatch/test_gc_seam.py` (new).

**Report to:** `.superpowers/sdd/2026-11-25-gc-prop-night/task-3-report.md`

---

## Task 4: the wiring — the real night, the morning, and the flag

`core/genbatch/night.py` and `core/genbatch/__main__.py` carry the seam into
the real night.

### `run_prop_night`

```python
def run_prop_night(
    *,
    requests: Sequence[PropRequest],
    client,
    templates: Templates,
    ledger: Ledger,
    night_id: str = "night-genbatch",
    rails: Rail | None = None,
    clock: Clock | None = None,
    load_budget: Mapping[str, int] | None = None,
    gc: bool = True,
    gc_bridge: GcBridge | None = None,
) -> PropNightReport:
```

- **The seam exists when the gc binary is found.** Build the bridge (the
  caller's `gc_bridge` if given, else `GcBridge(ledger_path=...)`) and ask
  it `bridge.enabled`. When it is False — or when the bridge cannot be
  built — there is no seam and the night is **exactly** the night it was
  before gc existed.
- **gc's ledger lives beside the prop night's data, not in the repo.** The
  default ledger path is the night ledger's own directory:
  `Path(ledger.path).parent / "gc-ledger.jsonl"` when the ledger has a
  `path` (`SQLiteLedger` does; `InMemoryLedger` does not), and the bridge's
  own default (`$BUILDER_HOME/gc-ledger.jsonl`) otherwise. Never inside the
  repository.
- The seam is handed to the runner as `NightRunner(..., gc=seam)`. **The
  runner itself does not change.**
- After `runner.stop()`, the contracts are **closed** with the night's task
  states (`{card.task_id: card.state for card in core_report.tasks}`), and
  then the rows are read (`seam.contract_rows()`).

### The morning

`PropNightReport` gains:

```python
contracts: list[PropContractRow] = Field(default_factory=list)
```

and `render_text()` gains a short section **only when there are contracts**
(a night with no gc must render byte-for-byte as it did before):

```
The contracts:
  · trellis2 (prop.mesh.512): on time 1 of 1, inside its bid 100%, stops 0
    the reputation (60.0): trellis2: 1 of 1 on time
```

- "on time" is `on_time of on_time_total` when gc knows a denominator, and
  `on time: unknown` when it does not — never a flattering 0 %.
- "inside its bid" is gc's `budget_hit_rate`, as a percentage.
- "stops" is the night's own count of gc's stop-line cuts for that seat.
- "the reputation" is gc's own `reputation` score and gc's own `line`.

### The flag

`python -m core.genbatch --no-gc` turns the contracts off. The flag is
passed to `run_prop_night(gc=False)`. The CLI's help says what it does.

### The tests (`tests/genbatch/test_gc_seam.py`, extend the file Task 3 wrote)

**The fakes.** Reuse `FakeComfy`, `_templates` and `_requests` from
`tests/genbatch/test_night.py` — **import** them from that module
(`from tests.genbatch.test_night import FakeComfy, _templates, _requests`)
rather than writing a second ComfyUI fake. `FakeComfy` is the *existing*
box: its image prompt takes 28 s and its mesh prompt 100 s, while the cost
model says the image stage costs 16.7 s (p50) — so on that box **gc cuts
the image task**, which is the point of one of the tests below.

For the other test the box has to be **faster than the model**, so that gc
never cuts anything. Get there with a **thin subclass of the existing
fake** — the same fake on a quicker box — that calls
`super().run_prompt(...)` and rebuilds the returned `PromptResult` with a
shorter `wall_seconds` and a `split` scaled to match (`PromptResult` and
`LaneSplit` are dataclasses/pydantic models; check their shape in
`core/genbatch/comfy.py` and `core/genbatch/models.py` and rebuild them
accordingly). A wall time of about **5 s** per prompt keeps every task
under gc's stop line: the tightest is the image stage, whose bid is
`p80(prop.image) × seeds` and whose stop line is at 80 % of it.

- **A whole scripted prop night with gc.** With the **real gc binary**
  (skip with a stated reason when it is absent, the way
  `tests/test_gc_integration.py` does), on the existing (slower) box:
  - gc's ledger holds a `job.new`, a `bid.new` and an `award` row per task,
    with the external id = the task id;
  - a burn past 80 % of the bid **cuts the task**: the night's task state
    for that task is `cut`, and the cut's reason names gc's stop line
    ("stop line" and "% of the bid");
  - the `close` rows carry the right three-valued verdict: `pass` for a
    kept task, `inconclusive` for a cut one;
  - the report's contracts section renders and carries gc's numbers (a seat
    row, an on-time count, an inside-bid rate, a stop count).
- **The same night with no gc binary is byte-for-byte the old report.**
  Run the **fast** night twice — once with a bridge whose binary does not
  exist (`GcBridge(binary=<a path that does not exist>, ledger_path=<tmp>)`,
  so the seam is never built) and once with the real gc binary — and
  assert:
  - the no-gc run has **no contracts** and its rendered text carries **no
    contracts section**;
  - the two rendered texts are **byte-for-byte identical** once the
    contracts section is taken out of the gc run's report and the two
    wall-clock timestamps are pinned to the same constant. The timestamps
    are the wall clock, not the feature: pin them by rewriting the report
    model's `generated_at` **and** its `night.generated_at` (the core
    report's own stamp) to a fixed value in both runs before rendering.
    With the timestamps pinned, the comparison is on the rendered bytes.
  - the fast night must not be cut by gc in the gc run — otherwise the two
    runs differ in more than the contracts, and the test says so.
- **`--no-gc` turns it off**: `python -m core.genbatch --no-gc` runs the
  same night with no contracts. Drive it through
  `core.genbatch.__main__.main(["--requests", ..., "--out", ...,
  "--no-gc", "--trellis-root", ..., "--comfy-url", "http://127.0.0.1:1"])`
  — a closed port, so the night fails fast and deterministically — and
  assert the report it leaves has no contracts.

**Files you own:** `core/genbatch/night.py`, `core/genbatch/__main__.py`,
`tests/genbatch/test_gc_seam.py`, `core/genbatch/README.md`.

**Report to:** `.superpowers/sdd/2026-11-25-gc-prop-night/task-4-report.md`

---

## The done check

From the worktree root:

```
cd tools/gc && cargo build --release        # so the gc tests do not skip
cd ../.. && /home/proart/projects/builder-ide/.venv-local/bin/python -m pytest -q \
    -p no:cacheprovider --continue-on-collection-errors
```

The FAILED/ERROR set must equal `.baseline-fails.txt` — zero new failures.

## What the Thor must verify on a real night

- the night's contracts appear in gc's ledger with the task ids as their
  external ids;
- the burn is checkpointed and the 80 % stop line cuts a task when the box
  is slower than the model's p80;
- the morning's contracts section carries gc's own numbers.

## Open questions (for the fold report, not for a decision now)

- The seat for a prop contract is the **generator** (`trellis2`,
  `sd_xl_base_1.0`), not a builder character: a prop night has no engineer
  seat, and the brief says "the seat = the executor/generator name".
- A prop contract's bid is the cost model's p80 of the task's kind, which
  for the mesh stage is the **sum of its parts' p80s** — the same way the
  band sums their p50s and p95s.
- The goal line is judged at the close, not at the checkpoint: the runner
  reports the burn before the critic scores.
