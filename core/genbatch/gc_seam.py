"""The prop night's seam onto the general contractor.

`gc` (tools/gc) holds a seat to its bid: a job is written, the seat bids,
one bid is awarded, the burn is checkpointed against the bid, and the job
is closed with a three-valued verdict. This module is the prop night's
side of that conversation — the seam that turns a night's plan into gc
contracts.

**The night's plan is the contract list.** A prop night's tasks come from
a `NightPlan` (core/genbatch/schedule.py), not from work orders, so the
other seam (core/svc/gc_night.py) finds nothing to bind to. Here each plan
task is one gc contract: the task id is the external id, the task's
intention is the title, the task's kind is the class, the task's ask (the
p50) is the estimate, the task's rail (the p95) is the budget, and the
night's own rails are the deadline. The seat is the generator that runs
the task — `sd_xl_base_1.0` for the picture, `trellis2` for the mesh.

**The goal line is the prop critic's keep verdict.** The contract is
opened metric-kind: the metric is `prop_kept` and the threshold is 1.0.
The metric is never supplied at a checkpoint — the runner reports the burn
before the critic has scored the attempt it is reporting — so it is
supplied at the **close**, where the night's own record of the task's
state says what the critic decided: `kept` is a pass with
`prop_kept = 1.0`, `reverted` is a fail with `prop_kept = 0.0`, and `cut`
(or a task that never ran) is inconclusive — gc's own third value, "it
could not be judged", not a missed goal line.

**The bid is the cost model's p80** of the task's kind, scaled by the
number of seeds the task covers. When the model has no distribution for
that kind there is no bid at all: gc computes its own from the seat's
track record and falls back to its prior. No number is invented here —
every figure the seam hands gc comes from the plan, the cost model or the
clock the night measured with.

**What it stubs**: nothing gc owns. The bid, the burn ratio, the stop
line, the verdict and the reputation are gc's; this module carries the
plan's ids across the boundary and reads gc's numbers back.

**How to run its tests**

    /home/proart/projects/builder-ide/.venv-local/bin/python -m pytest -q \
        -p no:cacheprovider tests/genbatch/test_gc_seam.py

The suite runs with or without the gc binary: the tests use a fake
bridge that records what it was asked.

**How it connects to the rest**: `core/svc/gc_bridge.py` is the bridge
this module talks to, and `core/svc/gc_night.py::reputation_rows` shapes
gc's own numbers for the morning. `core/genbatch/night.py::run_prop_night`
is where the seam is built and handed to `core/night/runner.py` as its
`gc` seam — the runner asks which contracts a task carries and reports the
burn, and gc's stop line cuts the task.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Mapping

from pydantic import BaseModel

from core.svc.gc_night import reputation_rows

from core.genbatch.schedule import NightPlan

try:  # the cost model's p80 — an additive change to the pricing module
    from core.night.cost.pricing import price_p80
except ImportError:  # pragma: no cover - without it no bid is ever stated
    price_p80 = None  # type: ignore[assignment]

__all__ = [
    "GC_ACCEPT_AT",
    "GC_METRIC",
    "PropContractRow",
    "PropNightGcSeam",
]

#: The metric the prop critic's keep verdict is measured as.
GC_METRIC = "prop_kept"

#: The threshold: kept is 1.0, rejected is 0.0.
GC_ACCEPT_AT = 1.0

#: The class a task with no kind of its own is filed under.
DEFAULT_JOB_CLASS = "build-feature"

#: The three-valued verdict, and the task states that carry it.
VERDICT_PASS = "pass"
VERDICT_FAIL = "fail"
VERDICT_INCONCLUSIVE = "inconclusive"

_LOG = logging.getLogger("core.genbatch.gc_seam")

# One log line per failure kind for the life of the process. A missing
# bridge or a failing gc is a fact about the box, not an event that repeats
# on every call.
_LOGGED: set[str] = set()


def _log_once(kind: str, level: int, message: str, *args: object) -> None:
    """Log a failure the first time its kind is seen, and never again."""
    if kind in _LOGGED:
        return
    _LOGGED.add(kind)
    _LOG.log(level, message, *args)


def _p80_minutes(kind: str, *, count: int) -> float | None:
    """The cost model's p80 for a job kind, scaled by ``count``.

    ``None`` when the model has no measured distribution for the kind: there
    is no such thing as an unmeasured percentile, and a bid that was made up
    is worse than no bid at all.
    """
    if price_p80 is None:
        _log_once(
            "p80-missing",
            logging.WARNING,
            "the cost model has no p80 helper; no bid is stated and gc's own prior stands",
        )
        return None
    try:
        value = price_p80(kind, count=count)
    except Exception:  # pragma: no cover - the cost model must not break the night
        _log_once(
            "p80",
            logging.WARNING,
            "the cost model could not price %s at p80; no bid is stated",
            kind,
        )
        return None
    if value is None:
        return None
    return float(value)


class PropContractRow(BaseModel):
    """One seat's row in the morning's contracts table.

    Every number in it is gc's own, read out of gc's report by
    `core/svc/gc_night.py::reputation_rows`. The one number the seam adds
    is ``stops``: the night's own count of the times gc's stop line cut a
    task of that seat.
    """

    seat: str
    job_class: str
    jobs: int = 0
    on_time: int | None = None
    on_time_total: int | None = None
    inside_bid: float = 0.0
    stops: int = 0
    reputation: float = 0.0
    line: str = ""


class _GcHolder:
    """The little object `reputation_rows` expects: something with a `.gc`.

    `core.svc.gc_night.reputation_rows` reads the bridge off its argument;
    the seam hands it the bridge it already has rather than a second copy
    of the shaping.
    """

    def __init__(self, gc: Any) -> None:
        self.gc = gc


class PropNightGcSeam:
    """The prop night's window onto the general contractor.

    The night runner asks which contracts a task carries and reports the
    burn; the seam answers both, and opens, awards and closes the
    contracts around the night's plan.

    Every method fails open. A missing bridge, a failing gc, an unreadable
    ledger: the seam returns an empty answer and logs the failure once.
    Nothing here raises into the night.
    """

    def __init__(
        self,
        bridge: Any,
        plan: NightPlan,
        *,
        rails: Any,
        seat_for: Callable[[str], str] | None = None,
    ) -> None:
        """
        :param bridge: the gc bridge (`core.svc.gc_bridge.GcBridge`), or
            ``None`` for a night with no gc on the box.
        :param plan: the night's plan — the contract list.
        :param rails: the night's rails; their wall-minutes are the
            contract's deadline.
        :param seat_for: the seat of a task, when the caller wants another
            one than the plan's generator.
        """
        self.bridge = bridge
        self.plan = plan
        self.rails = rails
        self._seat_for = seat_for
        #: external_id -> the contract's seat, class and kind.
        self._opened: dict[str, dict] = {}
        #: external_id -> the last burn the night reported for it.
        self._burn: dict[str, float] = {}
        #: seat -> the number of times gc's stop line cut one of its tasks.
        self._stops: dict[str, int] = {}

    # ------------------------------------------------------------- the plan

    def _tasks(self) -> list:
        """The night's queue, or nothing when the plan cannot be read."""
        try:
            return list(self.plan.tasks)
        except Exception:  # pragma: no cover - the plan must not break the night
            _log_once(
                "plan",
                logging.WARNING,
                "the night's plan could not be read; no gc contract is opened",
            )
            return []

    @staticmethod
    def _class_for(task: Any) -> str:
        """The contract's class: the task's kind, or the default."""
        kind = getattr(task, "kind", "") or ""
        return kind or DEFAULT_JOB_CLASS

    def _seat_for_task(self, task: Any) -> str:
        """The seat that runs the task: the generator, unless told otherwise."""
        if self._seat_for is not None:
            try:
                return str(self._seat_for(task.id))
            except Exception:  # pragma: no cover - the caller's hook must not break the night
                _log_once(
                    "seat",
                    logging.WARNING,
                    "the seat hook failed for %s; the plan's generator is used instead",
                    task.id,
                )
        try:
            return str(self.plan.model_for(task.id))
        except Exception:  # pragma: no cover - the plan must not break the night
            _log_once(
                "seat",
                logging.WARNING,
                "the generator for %s could not be read; the contract names no seat",
                task.id,
            )
            return ""

    def _count_for(self, task: Any) -> int:
        """How many variants the task's ask covers — the seed count."""
        try:
            request = self.plan.request(task.id)
        except Exception:  # pragma: no cover - the plan must not break the night
            request = None
        if request is None:
            return 1
        try:
            return max(1, len(self.plan.seeds(request.id)))
        except Exception:  # pragma: no cover - the plan must not break the night
            return 1

    def _deadline_min(self) -> float:
        """The night's rails, in wall-minutes: the contract's deadline."""
        try:
            return float(self.rails.wall_minutes)
        except Exception:  # pragma: no cover - the rails must not break the night
            _log_once(
                "rails",
                logging.WARNING,
                "the night's rails could not be read; the contracts carry no deadline",
            )
            return 0.0

    def _enabled(self) -> bool:
        """Whether the bridge is there and gc is on the box."""
        if self.bridge is None:
            _log_once(
                "no-bridge",
                logging.WARNING,
                "no gc bridge was given; the night runs with no contracts",
            )
            return False
        if not getattr(self.bridge, "enabled", True):
            _log_once(
                "disabled",
                logging.WARNING,
                "the gc binary is not on the box; the night runs with no contracts",
            )
            return False
        return True

    # -------------------------------------------------------- the contracts

    def open_contracts(self) -> list[dict]:
        """Open one gc contract per plan task.

        The contract's numbers are the plan's: the ask is the estimate, the
        rail is the budget, the night's rails are the deadline. The
        acceptance is metric-kind — `prop_kept` at 1.0 — because the keep
        verdict is what the contract is judged on.
        """
        if not self._enabled():
            return []
        out: list[dict] = []
        for task in self._tasks():
            job_class = self._class_for(task)
            seat = self._seat_for_task(task)
            try:
                job_id = self.bridge.open_job(
                    external_id=task.id,
                    title=task.intention,
                    scope=f"{task.intention} (gc class: {job_class})",
                    job_class=job_class,
                    estimate_min=float(task.cost_estimate.wall_minutes),
                    budget_min=float(task.rail.wall_minutes),
                    deadline_min=self._deadline_min(),
                    accept_metric=GC_METRIC,
                    accept_at=GC_ACCEPT_AT,
                )
            except Exception:  # pragma: no cover - gc must not break the night
                _log_once(
                    "open",
                    logging.WARNING,
                    "the contract for %s could not be opened; the night carries on",
                    task.id,
                )
                continue
            if not job_id:
                continue
            self._opened[task.id] = {
                "seat": seat,
                "job_class": job_class,
                "kind": getattr(task, "kind", "") or "",
                "count": self._count_for(task),
            }
            out.append(
                {
                    "external_id": task.id,
                    "job_id": job_id,
                    "seat": seat,
                    "job_class": job_class,
                }
            )
        return out

    def award_contracts(self) -> list[dict]:
        """Bid for each open contract and let gc award it.

        The bid is the cost model's p80 of the task's kind, scaled by the
        seed count — the seat's own commitment. When the model has no p80
        for the kind, no bid is stated at all and gc's own prior stands.
        """
        if not self._enabled():
            return []
        out: list[dict] = []
        for external_id, contract in list(self._opened.items()):
            seat = contract.get("seat") or ""
            bid_min = self._bid_for(external_id)
            try:
                body = self.bridge.award(
                    external_id=external_id, seat=seat, bid_min=bid_min
                )
            except Exception:  # pragma: no cover - gc must not break the night
                _log_once(
                    "award",
                    logging.WARNING,
                    "the contract for %s could not be awarded; the night carries on",
                    external_id,
                )
                continue
            if not body:
                continue
            out.append(
                {
                    "external_id": external_id,
                    "seat": seat,
                    "bid_min": bid_min,
                    "body": body if isinstance(body, dict) else {},
                }
            )
        return out

    def _bid_for(self, external_id: str) -> float | None:
        """The bid for one contract, or None when the model has no p80."""
        contract = self._opened.get(external_id) or {}
        kind = contract.get("kind") or ""
        if not kind:
            return None
        count = int(contract.get("count") or 1)
        return _p80_minutes(kind, count=count)

    def contracts_for(self, task_id: str) -> list[dict]:
        """The gc contracts a task carries.

        The runner asks this at checkpoint time. A task whose contract was
        opened carries one contract; a task the night never opened a
        contract for carries none.
        """
        contract = self._opened.get(task_id)
        if contract is None:
            return []
        return [
            {
                "external_id": task_id,
                "seat": contract.get("seat") or "",
            }
        ]

    def checkpoint(self, *, external_id: str, crew_used_min: float) -> dict | None:
        """Report the burn to gc and hand back gc's checkpoint body.

        The body carries `stop_required` — gc's stop line. A body that
        fires it is one stop, counted against the contract's seat, and the
        burn is kept: it is the crew-time the close reports.
        """
        if not self._enabled():
            return None
        try:
            body = self.bridge.checkpoint(
                external_id=external_id, crew_used_min=float(crew_used_min)
            )
        except Exception:  # pragma: no cover - gc must not break the night
            _log_once(
                "checkpoint",
                logging.WARNING,
                "the burn for %s could not be reported to gc; the night carries on",
                external_id,
            )
            return None
        if body is None:
            return None
        self._burn[external_id] = float(crew_used_min)
        if isinstance(body, dict) and body.get("stop_required"):
            self._count_stop(external_id)
        return body

    def _count_stop(self, external_id: str) -> None:
        """One stop, counted against the contract's seat."""
        contract = self._opened.get(external_id)
        if contract is None:
            return
        seat = contract.get("seat") or ""
        self._stops[seat] = self._stops.get(seat, 0) + 1

    # ------------------------------------------------------------ the close

    def close_contracts(self, states: Mapping[str, str]) -> list[dict]:
        """Close every contract that was opened, with the night's verdict.

        The verdict comes from the night's own record of the task's state:
        `kept` is a pass, `reverted` is a fail, and `cut` — or a task that
        never ran — is inconclusive. The metric carries the keep verdict to
        gc (`prop_kept` is 1.0 when the prop was kept, 0.0 when it was not);
        an inconclusive contract carries no metric, because there was no
        verdict to carry.
        """
        if not self._enabled():
            return []
        out: list[dict] = []
        for external_id in list(self._opened):
            state = ""
            try:
                state = str(states.get(external_id) or "")
            except Exception:  # pragma: no cover - the report must not break the night
                state = ""
            verdict, metric = _verdict_for(state)
            crew_min = float(self._burn.get(external_id, 0.0))
            try:
                body = self.bridge.close(
                    external_id=external_id,
                    crew_min=crew_min,
                    verdict=verdict,
                    goal_line=_goal_line(verdict),
                    metrics=metric,
                )
            except Exception:  # pragma: no cover - gc must not break the night
                _log_once(
                    "close",
                    logging.WARNING,
                    "the contract for %s could not be closed; the morning carries on",
                    external_id,
                )
                continue
            if not body:
                continue
            out.append(
                {
                    "external_id": external_id,
                    "verdict": verdict,
                    "crew_min": crew_min,
                    "body": body if isinstance(body, dict) else {},
                }
            )
        return out

    # ----------------------------------------------------------- the morning

    def contract_rows(self) -> list[PropContractRow]:
        """The morning's rows: gc's own numbers, joined with the night's stops.

        The numbers are gc's, shaped by `core.svc.gc_night.reputation_rows`
        — the module that owns that shaping, not a second copy of it. The
        one number the seam adds is the stop count, which is the night's
        own.
        """
        if not self._enabled():
            return []
        try:
            raw_rows = reputation_rows(_GcHolder(self.bridge))
        except Exception:  # pragma: no cover - gc must not break the morning
            _log_once(
                "rows",
                logging.WARNING,
                "gc's report could not be read; the contracts table is empty",
            )
            return []
        rows: list[PropContractRow] = []
        for raw in raw_rows:
            if not isinstance(raw, dict):
                continue
            seat = str(raw.get("seat") or "")
            rows.append(
                PropContractRow(
                    seat=seat,
                    job_class=str(raw.get("class") or ""),
                    jobs=int(raw.get("jobs") or 0),
                    on_time=_optional_int(raw.get("on_time")),
                    on_time_total=_optional_int(raw.get("on_time_total")),
                    inside_bid=float(raw.get("inside_bid_rate") or 0.0),
                    stops=int(self._stops.get(seat, 0)),
                    reputation=float(raw.get("reputation") or 0.0),
                    line=str(raw.get("line") or ""),
                )
            )
        return rows

    # ------------------------------------------------------------ the stops

    @property
    def stops(self) -> dict[str, int]:
        """The night's stop count per seat."""
        return dict(self._stops)

    @property
    def burn(self) -> dict[str, float]:
        """The last burn the night reported, per contract."""
        return dict(self._burn)


def _optional_int(value: Any) -> int | None:
    """An int, or None when the number is not there."""
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):  # pragma: no cover - gc's number is a number
        return None


def _verdict_for(state: str) -> tuple[str, dict[str, float] | None]:
    """The verdict a task's state carries, and the metric that carries it.

    ``kept`` is a pass and carries `prop_kept = 1.0`; ``reverted`` is a
    fail and carries `prop_kept = 0.0`; ``cut`` — and a task that never
    ran — is inconclusive and carries no metric at all, because there was
    no verdict to carry.
    """
    if state == "kept":
        return VERDICT_PASS, {GC_METRIC: 1.0}
    if state == "reverted":
        return VERDICT_FAIL, {GC_METRIC: 0.0}
    return VERDICT_INCONCLUSIVE, None


def _goal_line(verdict: str) -> str:
    """The goal line in words: what the contract was judged on."""
    if verdict == VERDICT_PASS:
        return "the prop critic kept the prop: every check passed"
    if verdict == VERDICT_FAIL:
        return "the prop critic did not keep the prop: a check failed"
    return "the prop was never judged: the work stopped before the critic scored it"
