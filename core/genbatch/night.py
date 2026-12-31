"""The night driver: the whole thing, and the morning it leaves behind.

This is where the seat meets the core. The night's work is a list of tasks
on the core's queue; the work itself is the core's night runner asking the
executor to do it; the judgement is the core's loop asking the critic; and
the morning is the core's own report — the winner, and what it beat — with
the prop seat's numbers beside it.

The three scheduling rules live in the plan (see
:mod:`core.genbatch.schedule`), and the report says which ones ran and what
they cost.

**The general contractor is optional, and the night is the same without
it.** When the gc binary is on the box, the night's plan becomes gc
contracts (one per plan task, the generator as the seat), the burn is
checkpointed against the bid as the work happens, and gc's own stop line at
80 % of the bid cuts a task that has run past its bid. When gc is not there,
there is no contract, no checkpoint, no cut and no contracts section in the
morning: the night is exactly the night it was before gc existed, and it
renders byte for byte the same.
"""

from __future__ import annotations

import logging
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping, Sequence

from pydantic import BaseModel, Field

from core.models import Asset
from core.night.clock import Clock
from core.night.ledger import Ledger
from core.night.models import Rail
from core.night.report import NightReport, build_report
from core.night.runner import NightRunner
from core.night.iterate import Variant

from core.svc.gc_bridge import GcBridge

from core.genbatch.critic import PropCritic
from core.genbatch.executor import PropExecutor, Templates
from core.genbatch.gc_seam import PropContractRow, PropNightGcSeam
from core.genbatch.models import PropRequest
from core.genbatch.schedule import NightPlan, ScheduleRule
from core.genbatch.store import PropStore

__all__ = [
    "GC_LEDGER_NAME",
    "LaneSummary",
    "MeasuredClock",
    "PropNightReport",
    "PropVariantSource",
    "PropWinner",
    "run_prop_night",
]

_LOG = logging.getLogger("core.genbatch.night")

#: gc's ledger: the hash-chained record of the contracts builder-ide opened.
#: It sits beside the night's own data, never inside the repository.
GC_LEDGER_NAME = "gc-ledger.jsonl"

#: The repository root, so gc's ledger can be kept out of it.
_REPO_ROOT = Path(__file__).resolve().parents[2]

# One log line per failure kind for the life of the process. A missing gc
# binary is a fact about the box, not an event that repeats every night.
_LOGGED: set[str] = set()


def _log_once(kind: str, message: str, *args: object) -> None:
    """Log a failure the first time its kind is seen, and never again."""
    if kind in _LOGGED:
        return
    _LOGGED.add(kind)
    _LOG.warning(message, *args)


class MeasuredClock:
    """The wall clock of the box, for a night whose work really happened.

    The runner advances the clock by the time the work took, so that the
    window ticks and the running job's lease renews (§3.4, §5.2). On a
    night whose work was real, that time has already passed — advancing
    again would sleep for it, and the night would take twice as long as the
    work did.
    """

    def now(self) -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def advance(self, minutes: float) -> None:
        """The time has already passed; there is nothing to wait for."""


class PropVariantSource:
    """The candidates the night tries: N seeds per request.

    One round of N seeds, and the best of them kept — which is what the
    brief asks of the iterator. The seeds come from the request, so the
    night's work replays.
    """

    def __init__(self, plan: NightPlan) -> None:
        self._plan = plan

    def variants(
        self, task, *, round: int, parent, count: int
    ) -> list[Variant]:
        request = self._plan.request(task.id)
        if request is None:
            return []
        return [
            Variant(
                id=f"{task.id}_r{round}_v{index + 1}",
                label=f"seed {seed}",
                seed=seed,
                round=round,
            )
            for index, seed in enumerate(self._plan.seeds(request.id))
        ]


class LaneSummary(BaseModel):
    """Where the night's time went, by lane."""

    prompts: int = 0
    gpu_seconds: float = 0.0
    cpu_seconds: float = 0.0
    unknown_seconds: float = 0.0
    wall_seconds: float = 0.0
    #: How many pairs of prompts shared any time. It must be zero.
    overlaps: int = 0

    @property
    def cpu_fraction(self) -> float:
        if self.wall_seconds <= 0:
            return 0.0
        return self.cpu_seconds / self.wall_seconds


class PropWinner(BaseModel):
    """The prop the night kept, and what it beat."""

    task_id: str
    request_id: str
    variant_id: str
    seed: int = 0
    score: float = 0.0
    reason: str = ""
    asset_id: str = ""
    glb_path: str = ""
    triangles: int = 0
    watertight: bool = False
    extent: tuple[float, float, float] = (0.0, 0.0, 0.0)
    #: What the repair stage did to the mesh, and how much of the prop's
    #: outline survived it.
    repair: str = ""
    repair_fidelity: float = 0.0
    #: The variants this one beat, with their scores.
    beaten: list[str] = Field(default_factory=list)


class PropNightReport(BaseModel):
    """The morning: the core's report, and the prop seat's numbers."""

    night_id: str
    generated_at: str
    rules: list[ScheduleRule] = Field(default_factory=list)
    lanes: LaneSummary = Field(default_factory=LaneSummary)
    winners: list[PropWinner] = Field(default_factory=list)
    assets: list[Asset] = Field(default_factory=list)
    #: The core's own morning.
    night: NightReport
    #: The general contractor's rows: one per seat, with gc's own numbers.
    #: Empty when gc was not on the box.
    contracts: list[PropContractRow] = Field(default_factory=list)

    def render_text(self) -> str:
        """The morning, as text."""
        lines: list[str] = []
        lines.append(f"=== {self.night_id} — {self.generated_at}")
        lines.append("")
        lines.append("The rules the night ran by:")
        for rule in self.rules:
            lines.append(f"  · {rule.name}: {rule.rule}")
            lines.append(f"    ({rule.evidence})")
        lines.append("")
        lines.append("Where the time went:")
        lines.append(
            f"  · {self.lanes.prompts} prompts, {self.lanes.wall_seconds:.0f} s of wall clock"
        )
        lines.append(
            f"  · GPU lane {self.lanes.gpu_seconds:.0f} s "
            f"({self.lanes.gpu_seconds / max(self.lanes.wall_seconds, 1):.0%} of the night)"
        )
        lines.append(
            f"  · CPU lane {self.lanes.cpu_seconds:.0f} s "
            f"({self.lanes.cpu_fraction:.0%} of the night) — the mesh tail"
        )
        if self.lanes.unknown_seconds:
            lines.append(f"  · unclassified {self.lanes.unknown_seconds:.0f} s")
        lines.append(
            f"  · overlapping prompts: {self.lanes.overlaps} (the rule says zero)"
        )
        lines.append("")
        lines.append("The winners:")
        for winner in self.winners:
            lines.append(
                f"  · {winner.request_id}: {winner.variant_id} — scored "
                f"{winner.score:.3f} (seed {winner.seed})"
            )
            lines.append(
                f"    {winner.triangles:,} triangles, "
                f"{'watertight' if winner.watertight else 'not watertight'}, "
                f"extent {winner.extent[0]:.3f}×{winner.extent[1]:.3f}×{winner.extent[2]:.3f}"
            )
            if winner.reason:
                lines.append(f"    the critic: {winner.reason}")
            if winner.repair:
                lines.append(f"    the repair: {winner.repair}")
            if winner.beaten:
                lines.append(f"    it beat: {', '.join(winner.beaten)}")
        if not self.winners:
            lines.append("  · nothing was kept")
        if self.contracts:
            lines.append("")
            lines.append("The contracts:")
            for row in self.contracts:
                lines.append(
                    f"  · {row.seat} ({row.job_class}): {_on_time(row)}, "
                    f"inside its bid {row.inside_bid * 100:.0f}%, stops {row.stops}"
                )
                lines.append(
                    f"    the reputation ({row.reputation:.1f}): {row.line}"
                )
        lines.append("")
        lines.append("The core's morning:")
        for line in self.night.model_dump_json(indent=2).splitlines():
            lines.append(f"  {line}")
        return "\n".join(lines)


def _on_time(row: PropContractRow) -> str:
    """The on-time count, or the honest "unknown" when gc has no denominator."""
    if row.on_time is None or row.on_time_total is None:
        return "on time: unknown"
    return f"on time {row.on_time} of {row.on_time_total}"


def _rails_for(plan: NightPlan) -> Rail:
    """The night's rails: enough for the work the plan describes."""
    gpu = sum(task.cost_estimate.gpu_minutes for task in plan.tasks)
    wall = sum(task.cost_estimate.wall_minutes for task in plan.tasks)
    return Rail(
        gpu_minutes=gpu * 1.5 + 5.0,
        wall_minutes=wall * 1.5 + 10.0,
        hosted_cents=0,
    )


def _lane_summary(store: PropStore) -> LaneSummary:
    prompts = store.prompts()
    overlaps = 0
    for index, first in enumerate(prompts):
        for second in prompts[index + 1 :]:
            if first.overlaps(second):
                overlaps += 1
    return LaneSummary(
        prompts=len(prompts),
        gpu_seconds=sum(p.gpu_seconds for p in prompts),
        cpu_seconds=sum(p.cpu_seconds for p in prompts),
        unknown_seconds=sum(p.unknown_seconds for p in prompts),
        wall_seconds=sum(p.seconds for p in prompts),
        overlaps=overlaps,
    )


def _gc_ledger_path(ledger: Ledger) -> Path | None:
    """Where gc's ledger goes for this night: beside the night's own data.

    The night's ledger knows where it lives (``SQLiteLedger`` has a
    ``path``; ``InMemoryLedger`` has none), so gc's ledger is written next
    to it — the night's data and the night's contracts together. It is
    never inside the repository: a night run into the working tree falls
    back to the bridge's own default, under ``$BUILDER_HOME``.
    """
    path = getattr(ledger, "path", None)
    if path is None:
        return None
    try:
        candidate = Path(path).parent / GC_LEDGER_NAME
        if candidate.resolve().is_relative_to(_REPO_ROOT.resolve()):
            return None
    except (OSError, ValueError):  # pragma: no cover - the path must not break the night
        return None
    return candidate


def _at_gc_precision(minutes: float) -> float:
    """The crew-time as gc's ledger keeps it: six decimals, rounded up.

    gc writes every number it stores with six decimals. A burn of
    0.4666666666666667 minutes is therefore written down as 0.466667, and
    a close that reported the burn as it was measured would be refused for
    claiming *less* crew-time than the checkpoint gc already holds. The
    crew-time is rounded up to gc's own precision on both sides of that
    comparison, so the close reports exactly what the checkpoint wrote.
    """
    try:
        value = float(minutes)
    except (TypeError, ValueError):  # pragma: no cover - the burn is a number
        return 0.0
    if not math.isfinite(value):
        return 0.0
    return math.ceil(value * 1e6) / 1e6


class _GcBridgeAtGcPrecision:
    """The bridge the night talks to, with the crew-time at gc's precision.

    Everything else is the bridge's own: the contract list, the bid, the
    burn ratio, the verdict and the reputation are gc's, and this wrapper
    only carries the crew-time across the boundary at the precision gc
    keeps it at.
    """

    def __init__(self, bridge: GcBridge) -> None:
        self._bridge = bridge

    def __getattr__(self, name: str):
        return getattr(self._bridge, name)

    def checkpoint(
        self, *, external_id: str, crew_used_min: float, **kwargs
    ) -> dict | None:
        """Report the burn, at the precision gc will store it."""
        return self._bridge.checkpoint(
            external_id=external_id,
            crew_used_min=_at_gc_precision(crew_used_min),
            **kwargs,
        )

    def close(self, *, external_id: str, crew_min: float, **kwargs) -> dict | None:
        """Close the contract, reporting the crew-time gc already holds."""
        return self._bridge.close(
            external_id=external_id,
            crew_min=_at_gc_precision(crew_min),
            **kwargs,
        )


def _gc_seam(
    plan: NightPlan,
    rails: Rail,
    *,
    ledger: Ledger,
    bridge: GcBridge | None,
    enabled: bool,
) -> PropNightGcSeam | None:
    """The night's window onto the general contractor, or None.

    None means gc is not on the box (or the bridge could not be built), and
    the night is then exactly the night it was before gc existed. Nothing
    here raises: a missing binary, a failing gc or an unreadable ledger all
    end in None, and the night carries on.
    """
    if not enabled:
        return None
    try:
        the_bridge = (
            bridge
            if bridge is not None
            else GcBridge(ledger_path=_gc_ledger_path(ledger))
        )
    except Exception:  # pragma: no cover - the bridge must not break the night
        _log_once("bridge", "the gc bridge could not be built; the night runs with no contracts")
        return None
    the_bridge = _GcBridgeAtGcPrecision(the_bridge)
    try:
        if not the_bridge.enabled:
            _log_once(
                "disabled",
                "the gc binary is not on the box; the night runs with no contracts",
            )
            return None
    except Exception:  # pragma: no cover - a broken bridge must not break the night
        _log_once("enabled", "the gc bridge could not be asked for gc; the night runs with no contracts")
        return None
    try:
        seam = PropNightGcSeam(the_bridge, plan, rails=rails)
    except Exception:  # pragma: no cover - the seam must not break the night
        _log_once("seam", "the gc seam could not be built; the night runs with no contracts")
        return None
    return seam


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
    """Run a night of props, and report the morning.

    ``client`` is the ComfyUI client (or anything that speaks to it);
    ``templates`` are the workflow templates read from the TRELLIS.2
    environment; ``ledger`` is the core's log, and the night is written
    into it like any other.

    With ``gc`` (the default) and the gc binary on the box, the night's
    plan becomes gc contracts: one per plan task, the generator as the seat,
    the cost model's p80 as the bid, and the prop critic's keep verdict as
    the goal line. The burn is checkpointed as the work happens, so gc's
    stop line at 80 % of the bid cuts a task that has run past it, and the
    morning carries gc's own rows. ``gc=False`` turns the contracts off;
    ``gc_bridge`` hands the night a bridge of the caller's own.
    """
    plan = NightPlan(list(requests))
    store = PropStore()
    executor = PropExecutor(
        client=client, plan=plan, store=store, templates=templates
    )
    by_task = {task.id: plan.request(task.id) for task in plan.tasks}
    critic = PropCritic(requests=by_task, store=store, plan=plan)
    night_rails = rails if rails is not None else _rails_for(plan)
    seam = _gc_seam(
        plan,
        night_rails,
        ledger=ledger,
        bridge=gc_bridge,
        enabled=gc,
    )
    if seam is not None:
        # The contracts are opened and awarded before the work starts, so
        # the runner's first checkpoint already has a contract to report to.
        try:
            seam.open_contracts()
            seam.award_contracts()
        except Exception:  # pragma: no cover - gc must not break the night
            _log_once("open", "the night's contracts could not be opened; the night carries on")
    runner = NightRunner(
        ledger,
        executor,
        night_id=night_id,
        rails=night_rails,
        clock=clock if clock is not None else MeasuredClock(),
        load_budget=dict(load_budget or {}),
        variant_source=PropVariantSource(plan),
        critic=critic,
        iteration=plan.iteration_policy,
        gc=seam,
    )
    runner.start(plan.tasks)
    runner.run()
    runner.stop()

    core_report = build_report(ledger.events())
    contracts: list[PropContractRow] = []
    if seam is not None:
        try:
            seam.close_contracts(
                {card.task_id: card.state for card in core_report.tasks}
            )
            contracts = seam.contract_rows()
        except Exception:  # pragma: no cover - gc must not break the morning
            _log_once("close", "the night's contracts could not be closed; the morning carries on")
    winners = _winners(plan, store, core_report)
    assets = [
        asset
        for winner in winners
        for asset in [store.asset(winner.task_id, winner.variant_id)]
        if asset is not None
    ]
    return PropNightReport(
        night_id=night_id,
        generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        rules=plan.rules,
        lanes=_lane_summary(store),
        winners=winners,
        assets=assets,
        night=core_report,
        contracts=contracts,
    )


def _winners(plan: NightPlan, store: PropStore, report: NightReport) -> list[PropWinner]:
    """The prop the night kept for each request, and what it beat."""
    winners: list[PropWinner] = []
    for iteration in report.iterations:
        request = plan.request(iteration.task_id)
        if request is None:
            continue
        variant_id = iteration.winner.variant_id
        mesh = store.mesh(iteration.task_id, variant_id)
        if mesh is None:
            continue
        asset = store.asset(iteration.task_id, variant_id)
        repair = store.repair(iteration.task_id, variant_id)
        winners.append(
            PropWinner(
                task_id=iteration.task_id,
                request_id=request.id,
                variant_id=variant_id,
                seed=store.seed(iteration.task_id, variant_id),
                score=iteration.winner.score,
                reason=iteration.winner.reason,
                asset_id=asset.id if asset else "",
                glb_path=asset.files[0].path if asset and asset.files else "",
                triangles=mesh.triangles,
                watertight=mesh.watertight,
                extent=mesh.extent,
                repair=repair.reason if repair else "",
                repair_fidelity=repair.fidelity if repair else 0.0,
                beaten=[
                    f"{runner_up.variant_id} ({runner_up.score:.3f})"
                    for runner_up in iteration.runner_ups
                ],
            )
        )
    return winners
