"""The prop night's seam onto the general contractor.

The prop night has no work orders, so the other seam (core/svc/gc_night.py)
finds nothing to bind to. This one turns the night's plan into gc
contracts: one contract per plan task, the generator as the seat, the
cost model's p80 as the bid, the prop critic's keep verdict as the goal
line, and the night's own task states as the three-valued verdict at the
close.

The tests use a **fake bridge** — a small object with the same methods as
`core.svc.gc_bridge.GcBridge` that records what it was asked — so the
suite runs whether or not the gc binary is on the box.

The last three tests are the **whole night**: they drive
`core.genbatch.night.run_prop_night` on the fake box from
`tests/genbatch/test_night.py` (the same fake, imported rather than
written a second time), and the one that needs gc drives the **real gc
binary** and reads gc's own ledger back.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from core.night.cost import pricing as _pricing
from core.records import Rail, Task

from core.genbatch.__main__ import main
from core.genbatch.comfy import PromptResult
from core.genbatch.gc_seam import (
    GC_ACCEPT_AT,
    GC_METRIC,
    PropContractRow,
    PropNightGcSeam,
)
from core.genbatch.models import PropRequest
from core.genbatch.night import run_prop_night
from core.genbatch.schedule import NightPlan
from core.night.clock import ScriptedClock
from core.night.ledger import InMemoryLedger
from core.svc.gc_bridge import GC_BIN_ENV, GcBridge

from tests.genbatch.test_night import FakeComfy, _requests, _templates

#: The p80 helper is a separate, additive change to the cost model. When it
#: is not there yet the one test that needs it says so.
price_p80 = getattr(_pricing, "price_p80", None)

#: The repository root: where the gc binary is built.
_REPO_ROOT = Path(__file__).resolve().parents[2]


# --------------------------------------------------------------- the fakes


class FakeBridge:
    """A stand-in for `GcBridge`: it records what it was asked."""

    def __init__(self, *, stop_required: bool = False) -> None:
        self.enabled = True
        self.stop_required = stop_required
        self.opened: list[dict] = []
        self.awarded: list[dict] = []
        self.checkpoints: list[dict] = []
        self.closed: list[dict] = []
        self._job_ids: dict[str, str] = {}
        self.seats: list[dict] = [
            {
                "sub": "trellis2",
                "class": "prop.mesh.512",
                "jobs": 3,
                "on_time_jobs": 2,
                "on_time_total": 3,
                "on_time_rate": 2 / 3,
                "on_time_known": True,
                "goal_line_rate": 1.0,
                "budget_hit_rate": 0.5,
                "debt_min": 0.0,
                "retools": 0,
                "reputation": 60.0,
                "blocked": False,
            },
            {
                "sub": "sd_xl_base_1.0",
                "class": "prop.image",
                "jobs": 3,
                "on_time_jobs": 3,
                "on_time_total": 3,
                "on_time_rate": 1.0,
                "on_time_known": True,
                "goal_line_rate": 1.0,
                "budget_hit_rate": 1.0,
                "debt_min": 0.0,
                "retools": 0,
                "reputation": 80.0,
                "blocked": False,
            },
        ]

    # -- the lifecycle, as GcBridge has it -------------------------------

    def open_job(
        self,
        *,
        external_id: str,
        title: str,
        scope: str,
        job_class: str,
        estimate_min: float,
        budget_min: float,
        deadline_min: float,
        accept_cmd: str | None = None,
        accept_metric: str | None = None,
        accept_at: float | None = None,
    ) -> str:
        self.opened.append(
            {
                "external_id": external_id,
                "title": title,
                "scope": scope,
                "job_class": job_class,
                "estimate_min": estimate_min,
                "budget_min": budget_min,
                "deadline_min": deadline_min,
                "accept_cmd": accept_cmd,
                "accept_metric": accept_metric,
                "accept_at": accept_at,
            }
        )
        job_id = f"job-{len(self.opened)}"
        self._job_ids[external_id] = job_id
        return job_id

    def award(
        self, *, external_id: str, seat: str, bid_min: float | None = None
    ) -> dict:
        self.awarded.append(
            {"external_id": external_id, "seat": seat, "bid_min": bid_min}
        )
        return {"job_id": self._job_ids.get(external_id), "sub": seat}

    def checkpoint(
        self,
        *,
        external_id: str,
        crew_used_min: float,
        check: str | None = None,
        metrics: dict | None = None,
    ) -> dict:
        self.checkpoints.append(
            {
                "external_id": external_id,
                "crew_used_min": crew_used_min,
                "check": check,
                "metrics": metrics,
            }
        )
        return {"burn": 0.5, "stop_required": self.stop_required}

    def close(
        self,
        *,
        external_id: str,
        crew_min: float,
        verdict: str | None = None,
        job_min: float | None = None,
        goal_line: str | None = None,
        metrics: dict | None = None,
    ) -> dict:
        self.closed.append(
            {
                "external_id": external_id,
                "crew_min": crew_min,
                "verdict": verdict,
                "goal_line": goal_line,
                "metrics": metrics,
            }
        )
        return {"acceptance_verdict": verdict or "inconclusive"}

    def job_id_for(self, external_id: str) -> str | None:
        return self._job_ids.get(external_id)

    def reputation(self, seat: str | None = None, job_class: str | None = None) -> dict:
        rows = [
            row
            for row in self.seats
            if (seat is None or row["sub"] == seat)
            and (job_class is None or row["class"] == job_class)
        ]
        return {"seats": rows}


class StubPlan:
    """A plan with tasks of the caller's own kinds.

    The real plan prices its tasks from the cost model, so every kind it
    holds has a p80. This one carries kinds the model has never heard of —
    which is how the "no bid is stated" case is reached.
    """

    def __init__(self, *tasks: Task) -> None:
        self._tasks = list(tasks)

    @property
    def tasks(self) -> list[Task]:
        return list(self._tasks)

    def model_for(self, task_id: str) -> str:
        return "trellis2"

    def request(self, task_id: str):
        return None

    def seeds(self, request_id: str) -> list[int]:
        return []


# ------------------------------------------------------------- the fixtures


def _requests() -> list[PropRequest]:
    return [
        PropRequest(id="crate", prompt="a weathered wooden crate", seeds=3),
        PropRequest(id="lantern", prompt="a dented brass lantern", seeds=2),
    ]


def _rails() -> Rail:
    return Rail(gpu_minutes=120.0, hosted_cents=0, wall_minutes=90.0)


def _seam(bridge=None, plan=None) -> PropNightGcSeam:
    the_plan = plan if plan is not None else NightPlan(_requests())
    return PropNightGcSeam(
        bridge if bridge is not None else FakeBridge(),
        the_plan,
        rails=_rails(),
    )


# ------------------------------------------------------------------ the tests


def test_opening_the_contracts_writes_one_job_per_plan_task():
    plan = NightPlan(_requests())
    bridge = FakeBridge()
    seam = _seam(bridge, plan)

    opened = seam.open_contracts()

    assert len(opened) == len(plan.tasks)
    assert [row["external_id"] for row in opened] == [t.id for t in plan.tasks]
    assert len(bridge.opened) == len(plan.tasks)
    for task, asked in zip(plan.tasks, bridge.opened):
        assert asked["external_id"] == task.id
        assert asked["title"] == task.intention
        assert asked["job_class"] == task.kind
        assert asked["estimate_min"] == pytest.approx(task.cost_estimate.wall_minutes)
        assert asked["budget_min"] == pytest.approx(task.rail.wall_minutes)
        assert asked["deadline_min"] == pytest.approx(_rails().wall_minutes)
        assert asked["scope"] == f"{task.intention} (gc class: {task.kind})"


def test_the_acceptance_is_the_metric_goal_line():
    bridge = FakeBridge()

    _seam(bridge).open_contracts()

    assert bridge.opened
    for asked in bridge.opened:
        assert asked["accept_metric"] == GC_METRIC == "prop_kept"
        assert asked["accept_at"] == pytest.approx(GC_ACCEPT_AT) == 1.0
        assert asked["accept_cmd"] is None


def test_a_task_with_no_kind_is_filed_under_the_default_class():
    task = Task(
        id="prop:crate",
        intention="prop a weathered wooden crate",
        cost_estimate=Rail(wall_minutes=4.0),
        rail=Rail(wall_minutes=6.0),
        kind="",
    )
    bridge = FakeBridge()

    _seam(bridge, StubPlan(task)).open_contracts()

    assert bridge.opened[0]["job_class"] == "build-feature"


def test_the_seat_is_the_generator_and_the_bid_is_the_cost_models_p80():
    if price_p80 is None:
        pytest.skip("the cost model has no p80 helper yet")
    plan = NightPlan(_requests())
    bridge = FakeBridge()
    seam = _seam(bridge, plan)

    seam.open_contracts()
    seam.award_contracts()

    assert len(bridge.awarded) == len(plan.tasks)
    for task, asked in zip(plan.tasks, bridge.awarded):
        request_id = task.id.split(":", 1)[-1]
        expected = price_p80(task.kind, count=len(plan.seeds(request_id)))
        assert expected is not None, f"the model has no p80 for {task.kind}"
        assert asked["seat"] == plan.model_for(task.id)
        assert asked["bid_min"] is not None
        assert asked["bid_min"] == pytest.approx(expected)


def test_no_bid_is_stated_when_the_model_has_no_p80():
    task = Task(
        id="prop:crate",
        intention="prop a weathered wooden crate",
        cost_estimate=Rail(wall_minutes=4.0),
        rail=Rail(wall_minutes=6.0),
        kind="prop.never-measured",
    )
    bridge = FakeBridge()
    seam = _seam(bridge, StubPlan(task))

    seam.open_contracts()
    seam.award_contracts()

    assert bridge.awarded[0]["bid_min"] is None


def test_contracts_for_answers_for_an_opened_task_and_is_empty_for_an_unknown_one():
    plan = NightPlan(_requests())
    seam = _seam(FakeBridge(), plan)

    seam.open_contracts()

    task_id = plan.tasks[0].id
    assert seam.contracts_for(task_id) == [
        {"external_id": task_id, "seat": plan.model_for(task_id)}
    ]
    assert seam.contracts_for("prop:nothing") == []


def test_the_close_carries_the_three_valued_verdict():
    plan = NightPlan(_requests())
    bridge = FakeBridge()
    seam = _seam(bridge, plan)
    seam.open_contracts()
    ids = [task.id for task in plan.tasks]
    seam.checkpoint(external_id=ids[0], crew_used_min=3.5)

    seam.close_contracts(
        {
            ids[0]: "kept",
            ids[1]: "reverted",
            ids[2]: "cut",
            # ids[3] never ran.
        }
    )

    closed = {row["external_id"]: row for row in bridge.closed}
    assert closed[ids[0]]["verdict"] == "pass"
    assert closed[ids[0]]["metrics"] == {GC_METRIC: 1.0}
    assert closed[ids[0]]["crew_min"] == pytest.approx(3.5)
    assert closed[ids[1]]["verdict"] == "fail"
    assert closed[ids[1]]["metrics"] == {GC_METRIC: 0.0}
    assert closed[ids[2]]["verdict"] == "inconclusive"
    assert closed[ids[2]]["metrics"] is None
    assert closed[ids[3]]["verdict"] == "inconclusive"
    assert closed[ids[3]]["metrics"] is None
    assert closed[ids[3]]["crew_min"] == pytest.approx(0.0)
    assert closed[ids[0]]["goal_line"]


def test_a_stop_is_counted_against_its_seat():
    plan = NightPlan(_requests())
    bridge = FakeBridge(stop_required=True)
    seam = _seam(bridge, plan)
    seam.open_contracts()
    task = plan.tasks[-1]

    body = seam.checkpoint(external_id=task.id, crew_used_min=9.0)

    assert body is not None and body["stop_required"] is True
    rows = {row.seat: row for row in seam.contract_rows()}
    assert rows[plan.model_for(task.id)].stops == 1
    assert rows["sd_xl_base_1.0"].stops == 0


def test_the_rows_carry_gcs_own_numbers():
    plan = NightPlan(_requests())
    seam = _seam(FakeBridge(), plan)
    seam.open_contracts()

    rows = {row.seat: row for row in seam.contract_rows()}

    assert set(rows) == {"trellis2", "sd_xl_base_1.0"}
    mesh = rows["trellis2"]
    assert isinstance(mesh, PropContractRow)
    assert mesh.job_class == "prop.mesh.512"
    assert mesh.jobs == 3
    assert mesh.on_time == 2
    assert mesh.on_time_total == 3
    assert mesh.inside_bid == pytest.approx(0.5)
    assert mesh.reputation == pytest.approx(60.0)
    assert mesh.line == "trellis2: 2 of 3 on time"


def test_a_night_with_no_bridge_carries_on():
    plan = NightPlan(_requests())
    seam = PropNightGcSeam(None, plan, rails=_rails())

    assert seam.open_contracts() == []
    assert seam.award_contracts() == []
    assert seam.contracts_for(plan.tasks[0].id) == []
    assert seam.checkpoint(external_id=plan.tasks[0].id, crew_used_min=1.0) is None
    assert seam.close_contracts({plan.tasks[0].id: "kept"}) == []
    assert seam.contract_rows() == []


def test_a_task_that_never_ran_is_closed_with_no_burn():
    plan = NightPlan(_requests())
    bridge = FakeBridge()
    seam = _seam(bridge, plan)
    seam.open_contracts()

    seam.close_contracts({})

    assert bridge.closed
    for row in bridge.closed:
        assert row["crew_min"] == pytest.approx(0.0)
        assert row["verdict"] == "inconclusive"


# ------------------------------------------------------------- the whole night


class FastComfy(FakeComfy):
    """The existing box, on a quicker one: five seconds a prompt.

    The same fake — the same cubes, the same sheets, the same pictures —
    with the wall time and the lane split scaled to match, so that every
    task stays under gc's stop line. The tightest is the image stage: its
    bid is the cost model's p80 of ``prop.image`` times the seeds, and its
    stop line sits at 80 % of that.
    """

    WALL_SECONDS = 5.0

    async def run_prompt(self, workflow, *, client_id, class_types=None):
        result = await super().run_prompt(
            workflow, client_id=client_id, class_types=class_types
        )
        scale = self.WALL_SECONDS / result.wall_seconds
        self._clock = result.started_at + self.WALL_SECONDS
        split = result.split.model_copy(
            update={
                "gpu_seconds": result.split.gpu_seconds * scale,
                "cpu_seconds": result.split.cpu_seconds * scale,
                "unknown_seconds": result.split.unknown_seconds * scale,
                "total_seconds": result.split.total_seconds * scale,
                "nodes": [
                    node.model_copy(update={"seconds": node.seconds * scale})
                    for node in result.split.nodes
                ],
            }
        )
        return PromptResult(
            prompt_id=result.prompt_id,
            history=result.history,
            outputs=result.outputs,
            split=split,
            wall_seconds=self.WALL_SECONDS,
            started_at=result.started_at,
            ended_at=self._clock,
        )


def _gc_binary() -> Path | None:
    """The gc binary, found the way the bridge finds it."""
    env = os.environ.get(GC_BIN_ENV)
    if env:
        candidate = Path(env).expanduser()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    candidate = _REPO_ROOT / "tools" / "gc" / "target" / "release" / "gc"
    return candidate if candidate.is_file() and os.access(candidate, os.X_OK) else None


def _gc_rows(path: Path) -> list[dict]:
    """gc's own ledger, oldest first — the record of what really happened."""
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _bodies(rows: list[dict], kind: str) -> list[dict]:
    """The bodies of the rows of one kind."""
    return [row.get("body") or {} for row in rows if row.get("kind") == kind]


def _night(
    tmp_path: Path,
    *,
    client=None,
    requests=None,
    bridge=None,
    gc: bool = True,
):
    """A prop night on the fake box, and the night's own log.

    The clock is scripted, so the night replays: the wall-clock numbers the
    morning carries are then the night's own, and two runs of the same
    night can be compared byte for byte.
    """
    templates = tmp_path / "templates"
    templates.mkdir(parents=True, exist_ok=True)
    the_client = client if client is not None else FakeComfy(tmp_path / "out")
    ledger = InMemoryLedger()
    report = run_prop_night(
        requests=requests if requests is not None else _requests(),
        client=the_client,
        templates=_templates(templates),
        ledger=ledger,
        night_id="night-gc",
        clock=ScriptedClock(),
        gc=gc,
        gc_bridge=bridge,
    )
    return report, ledger


def _pinned(report):
    """The report with its wall-clock stamps pinned to one constant.

    The report carries two stamps — its own and the core report's — and
    both are the wall clock of the box the night ran on. Pinning them
    leaves the comparison on the bytes that are the night's own.
    """
    stamp = "2026-01-01T00:00:00Z"
    return report.model_copy(
        update={
            "generated_at": stamp,
            "night": report.night.model_copy(update={"generated_at": stamp}),
        }
    )


def test_a_scripted_prop_night_with_the_real_gc(tmp_path):
    """A whole night against the real gc binary: the contracts, the stop
    line, the closes and the morning."""
    if _gc_binary() is None:
        pytest.skip("the gc binary is not built on this box")
    bridge = GcBridge(ledger_path=tmp_path / "gc-ledger.jsonl")
    # One seed, so the bid covers one seed's p80: the box's own 28-second
    # picture is then already past gc's stop line, and the picture task is
    # cut rather than keeping a variant it had already made.
    requests = [PropRequest(id="crate", prompt="a weathered wooden crate", seeds=1)]

    report, ledger = _night(tmp_path, requests=requests, bridge=bridge)

    rows = _gc_rows(tmp_path / "gc-ledger.jsonl")
    jobs = _bodies(rows, "job.new")
    # One contract per plan task, with the task id as the external id.
    assert [body["external_id"] for body in jobs] == ["img:crate", "prop:crate"]
    assert len(_bodies(rows, "bid.new")) == len(jobs)
    assert len(_bodies(rows, "award")) == len(jobs)

    # The burn past 80 % of the bid cut the picture task.
    card = next(c for c in report.night.tasks if c.task_id == "img:crate")
    assert card.state == "cut"
    assert any(c.task_id == "img:crate" for c in report.night.cut)
    # The night's own log is where the cut's reason is written down, and it
    # names gc's stop line and gc's own numbers.
    done = [
        event
        for event in ledger.events()
        if event.type == "job.done" and event.payload.get("task_id") == "img:crate"
    ]
    assert done and done[0].payload["outcome"] == "cut"
    assert "stop line" in done[0].payload["reason"]
    assert "% of the bid" in done[0].payload["reason"]

    # The closes carry gc's own three-valued verdict.
    job_ids = {body["external_id"]: body["id"] for body in jobs}
    closes = {body["job_id"]: body for body in _bodies(rows, "close")}
    assert closes[job_ids["img:crate"]]["acceptance_verdict"] == "inconclusive"
    assert closes[job_ids["prop:crate"]]["acceptance_verdict"] == "pass"

    # The morning carries gc's numbers.
    text = report.render_text()
    assert "The contracts:" in text
    seats = {row.seat: row for row in report.contracts}
    image = seats["sd_xl_base_1.0"]
    assert image.job_class == "prop.image"
    assert image.stops == 1
    mesh = seats["trellis2"]
    assert mesh.job_class == "prop.mesh.512"
    assert mesh.on_time == 1
    assert mesh.on_time_total == 1
    assert mesh.inside_bid == pytest.approx(1.0)


def test_a_night_with_no_gc_binary_carries_no_contracts(tmp_path):
    """With no gc on the box, the night is the night it was."""
    bridge = GcBridge(
        binary=tmp_path / "no-such-gc", ledger_path=tmp_path / "gc-ledger.jsonl"
    )

    report, _ = _night(tmp_path, client=FastComfy(tmp_path / "out"), bridge=bridge)

    assert report.contracts == []
    assert "The contracts:" not in report.render_text()


def test_the_night_with_gc_renders_the_old_report_byte_for_byte(tmp_path):
    """The same night, with gc and without it, is the same bytes."""
    if _gc_binary() is None:
        pytest.skip("the gc binary is not built on this box")
    without = GcBridge(
        binary=tmp_path / "no-such-gc", ledger_path=tmp_path / "without" / "gc-ledger.jsonl"
    )
    with_gc = GcBridge(ledger_path=tmp_path / "with" / "gc-ledger.jsonl")

    report_without, _ = _night(
        tmp_path / "without",
        client=FastComfy(tmp_path / "without" / "out"),
        bridge=without,
    )
    report_with, _ = _night(
        tmp_path / "with",
        client=FastComfy(tmp_path / "with" / "out"),
        bridge=with_gc,
    )

    assert report_without.contracts == []
    assert report_with.contracts, "the gc run carried no contracts"
    # The fast box is faster than the model, so gc cuts nothing and the
    # two nights differ in the contracts and nothing else.
    assert [card.state for card in report_with.night.tasks] == [
        card.state for card in report_without.night.tasks
    ]

    pinned_without = _pinned(report_without)
    pinned_with = _pinned(report_with).model_copy(update={"contracts": []})
    assert pinned_without.render_text() == pinned_with.render_text()


def _cli_argv(tmp_path: Path, *extra: str) -> list[str]:
    """The CLI's own arguments: a fake box's templates and requests."""
    root = tmp_path / "trellis"
    (root / "workflows").mkdir(parents=True, exist_ok=True)
    _templates(root / "workflows")
    requests_file = tmp_path / "requests.json"
    requests_file.write_text(
        json.dumps([row.model_dump() for row in _requests()]), encoding="utf-8"
    )
    return [
        "--requests",
        str(requests_file),
        "--out",
        str(tmp_path / "report"),
        "--trellis-root",
        str(root),
        "--comfy-url",
        "http://127.0.0.1:1",
        *extra,
    ]


def test_the_no_gc_flag_turns_the_contracts_off(tmp_path, monkeypatch):
    """`--no-gc` runs the night with no contracts."""
    monkeypatch.setattr(
        "core.genbatch.__main__.ComfyClient",
        lambda *args, **kwargs: FakeComfy(tmp_path / "out"),
    )

    code = main(_cli_argv(tmp_path, "--no-gc"))

    assert code == 0
    body = json.loads((tmp_path / "report" / "report.json").read_text(encoding="utf-8"))
    assert body["contracts"] == []
    assert "The contracts:" not in (tmp_path / "report" / "report.txt").read_text(
        encoding="utf-8"
    )


def test_the_cli_keeps_the_contracts_when_gc_is_on_the_box(tmp_path, monkeypatch):
    """The same night without the flag carries gc's contracts."""
    if _gc_binary() is None:
        pytest.skip("the gc binary is not built on this box")
    monkeypatch.setattr(
        "core.genbatch.__main__.ComfyClient",
        lambda *args, **kwargs: FakeComfy(tmp_path / "out"),
    )

    main(_cli_argv(tmp_path))

    body = json.loads((tmp_path / "report" / "report.json").read_text(encoding="utf-8"))
    assert body["contracts"]
    assert "The contracts:" in (tmp_path / "report" / "report.txt").read_text(
        encoding="utf-8"
    )


def test_the_cli_fails_fast_when_comfyui_is_not_there(tmp_path):
    """A closed port: the night fails fast, and it fails the same way every
    time. It leaves no report, so it leaves no contracts either."""
    with pytest.raises(Exception):
        main(_cli_argv(tmp_path, "--no-gc"))

    assert not (tmp_path / "report" / "report.json").exists()
