# Fold report: the general contractor in the real night (the prop night)

**Branch** `gc-prop-night` (worktree `/home/proart/lm-wt/gc-prop-night`) — on top
of builder-ide `main` at `daba9ae`. Not pushed. Not merged.

**The plan** is `docs/superpowers/plans/2026-11-25-gc-prop-night.md`; the seats'
own reports and the review packages are under
`.superpowers/sdd/2026-11-25-gc-prop-night/`.

---

## 1. The gap this closes

`gc` (tools/gc) was wired into builder-ide's night for **work orders** only.
`NightRunner` takes an optional `gc: GcSeam` (`core/night/runner.py:74-87`) and
reports the burn through it; gc's 80 % stop line then cuts the task. The only
seam implementation, `GcNightSeam` (`core/svc/gc_night.py`), finds contracts
through the core store's **work orders** — and the only production night, the
prop night (`core/genbatch/night.py::run_prop_night`), has no work orders: its
tasks come from a `NightPlan`. So gc never ran in a real night. This is the
gap §4 of `docs/fold-report-2026-11-24-gc.md` named.

**What is built now**: a prop night's plan tasks become gc contracts, end to
end — opened at night start, bid and awarded, checkpointed through the
runner's existing hook, closed at the morning with a three-valued verdict from
the prop critic, and shown in the morning's report.

---

## 2. What changed

### 2.1 The bridge can state a bid and take a measured metric

`core/svc/gc_bridge.py` — two additive parameters, no Rust changes:

- `GcBridge.award(..., bid_min: float | None = None)` — with `bid_min`, gc is
  told the seat's own commitment (`gc bid --crew-min`); without it, gc
  computes the bid from the seat's track record and falls back to its prior,
  exactly as before.
- `GcBridge.close(..., metrics: dict[str, float] | None = None)` — the
  caller's measured numbers go over as `--metric name=value`, and gc decides
  the verdict from the metric its goal line names.

The verdict mapping is unchanged: `pass` → `--accepted`, `fail` → `--failed`,
`inconclusive` → `--check inconclusive`, and on a cmd- or metric-kind job
neither `--accepted` nor `--failed` is sent — gc refuses them there and
decides for itself.

### 2.2 The cost model has a p80

`core/night/cost/model.py` gained `CostModel.p80_minutes(kind, scene=None) ->
float | None`, and `core/night/cost/pricing.py` gained
`price_p80(kind, count=1, ...) -> float | None`.

A band carries p50 and p95; the raw samples were already stored, so the p80 is
the same percentile over the same samples at `q = 0.80`, in the model's own
`percentile()` convention. A **derived** kind (`prop.mesh.512`,
`prop.mesh.1024`, `prop.goal`, `scene.goal`) has no samples of its own, so its
p80 is the **sum of its parts' p80s** — the way the band already sums the
parts' p50 and p95. The parts list was lifted into one place
(`CostModel._derived_spec`) so the band and the p80 cannot be built out of
different parts; the review proved every band's p50/p95 **byte-identical** to
`HEAD` for all 20 kinds and four scenes.

**There is no fallback.** A kind with no measured distribution (an unknown
kind, a kind with no samples, `plan.intention` — whose band is the owner's
attention *estimate*) has no p80, and the answer is `None`: a percentile no
measurement supports does not exist.

The p80s this work uses (wall-minutes):

| kind | p50 | **p80** | p95 |
|---|---|---|---|
| `prop.image` | 0.2781 | **0.36725** | 0.4269 |
| `prop.mesh.512` | 3.0685 | **3.57723** | 3.8890 |
| `prop.mesh.1024` | 4.1604 | **4.65250** | 4.9559 |

### 2.3 The prop night's seam

`core/genbatch/gc_seam.py` — new. `PropNightGcSeam` is the prop night's
window onto gc; `PropContractRow` is the row the morning shows.

| gc | the prop night | from |
|---|---|---|
| `external_id` | the task id (`img:crate`, `prop:crate`) | the plan |
| `--title` / `--scope` | the task's intention / the intention plus `(gc class: <class>)` | the plan |
| `--class` | the task's `kind` (`prop.image`, `prop.mesh.512`); `build-feature` when the task has no kind | the plan |
| `--estimate-min` | the task's ask — the p50 | the plan |
| `--budget-min` | the task's rail — the p95 | the plan |
| `--deadline-min` | the night's rails | the night's rails |
| the acceptance | **metric-kind**: `--accept-metric prop_kept --accept-at 1.0` | this plan |
| the seat (`--sub`) | the generator that runs the task — `sd_xl_base_1.0`, `trellis2` | the plan |
| the bid | the cost model's p80 of the task's kind × the task's seed count; **no `--crew-min` at all** when the model has no p80, and gc's own prior stands | the cost model |
| the award | `gc award --auto` | gc |
| the checkpoint | the night's cumulative burn, through the runner's existing hook | the night |
| the close | the three-valued verdict below, with the measured burn as the actual | the night's own record |

**The goal line is the prop critic's keep verdict, expressed as gc's metric
goal line.** The metric is `prop_kept` at a threshold of `1.0`. It is
**never supplied at a checkpoint**: the runner reports the burn *before* the
critic scores the attempt it is reporting (`core/night/runner.py:859` vs
`:889-892`), so a checkpoint could only carry an older attempt's score. It is
supplied at the **close**, where the night's own record says what the critic
decided. gc measures the metric and compares it with the threshold — gc
refuses `--accepted`/`--failed` on a metric-kind job, so the verdict is gc's.

**The three-valued verdict** comes from the night's own task state, not from a
threshold invented here:

| the task's state | the contract's verdict | the metric |
|---|---|---|
| `kept` — the prop was made and the night kept it | **pass** | `prop_kept = 1.0` |
| `reverted` — the work was tried and failed | **fail** | `prop_kept = 0.0` |
| `cut` — the work was stopped (a rail, or gc's own stop line) | **inconclusive** | none |
| the task never ran | **inconclusive** | none |

`inconclusive` is gc's own third value: *it could not be judged*, not a
missed goal line.

**Fail open, everywhere.** A missing bridge, a failing gc, an unreadable
ledger: the seam answers empty, logs the failure kind once, and never raises
into the night.

### 2.4 The wiring

`core/genbatch/night.py` — `run_prop_night` gained `gc: bool = True` and
`gc_bridge: GcBridge | None = None`:

- the seam is built **only when the gc binary is found** (`bridge.enabled`);
  when it is not, there is no seam, no checkpoint, no cut and no contracts
  section — the night is exactly the night it was before this work;
- the seam is handed to the runner as `NightRunner(..., gc=seam)`.
  **The runner does not change** — the burn flows through the existing
  `_report_gc_burn` hook, so gc's 80 % stop line cuts a prop task the same
  way it cuts a work-order task;
- after the night, the contracts are **closed** with the night's task states
  (`kept` → pass, `reverted` → fail, `cut`/never ran → inconclusive) and the
  morning's rows are read out of gc's own report.

**gc's ledger lives beside the night's data, never inside the repository**: it
is written next to the night ledger (`SQLiteLedger` knows its own path), and a
night run into the working tree falls back to the bridge's default under
`$BUILDER_HOME`.

`core/genbatch/__main__.py` — `--no-gc` turns the contracts off.

### 2.5 The morning

`PropNightReport` gained `contracts: list[PropContractRow]`, and
`render_text()` gained a short section **only when there are contracts** (a
night with no gc renders byte for byte as it did before):

```
The contracts:
  · trellis2 (prop.mesh.512): on time 1 of 1, inside its bid 100%, stops 0
    the reputation (60.0): trellis2: 1 of 1 on time
```

Every number in a row is gc's own, read through
`core/svc/gc_night.py::reputation_rows` — the module that owns that shaping,
not a second copy of it. The only number the seam adds is `stops`: the
night's own count of the times gc's stop line cut one of that seat's tasks.
The on-time line says `on time: unknown` when gc has no denominator — never a
flattering 0 %.

---

## 3. One thing the wiring had to get right: gc's precision

gc writes every number it stores with **six decimals**. A burn of
`0.4666666666666667` minutes is written into gc's ledger as `0.466667`, and a
close that reported the burn as measured would be **refused**:

```
gc: job J001 cannot close on 0.4666666666666667 crew-minutes: checkpoint at
    2026-11-26T02:27:28Z already reported 0.466667
```

(verified against the built binary, `tools/gc/target/release/gc`). The night
therefore carries the crew-time across the boundary at gc's own precision
(`core/genbatch/night.py::_at_gc_precision`), rounding **up** so the close
never claims less crew-time than the checkpoint already holds.

---

## 4. Evidence

_(filled in below from the run)_

---

## 5. What the Thor must verify on a real night

_(filled in below)_

---

## 6. Open questions

_(filled in below)_

---

STATUS: DONE
