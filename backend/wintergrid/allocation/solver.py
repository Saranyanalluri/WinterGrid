"""Four-stage CP-SAT allocation with proof-aware incumbent handling."""

from collections import Counter, defaultdict
from math import isfinite
from time import perf_counter
from typing import Annotated

from pydantic import Field

from wintergrid.domain.common import DomainError, Snapshot

from .problem import FAIRNESS_SCALE, URGENCY_WEIGHT, AllocationProblem, Network
from .results import AllocationResult, Method, Objective, StageResult, Status, build_plan

_CP_SAFE = 2**62 - 1


class SolverUnavailable(RuntimeError):
    """The native OR-Tools dependency could not be loaded."""


class SolverConfig(Snapshot):
    time_limit_seconds: Annotated[float, Field(ge=0, allow_inf_nan=False)] = 3.0
    seed: Annotated[int, Field(strict=True, ge=0, le=2**31 - 1)] = 42


def _build_model(cp_model, network: Network):
    model = cp_model.CpModel()
    variables = {}
    by_demand = defaultdict(list)
    by_stock = defaultdict(list)
    for arc in network.arcs:
        var = model.new_int_var(0, arc.limit, f"x_{arc.rank}")
        variables[arc.center, arc.demand_id] = var
        by_demand[arc.demand_id].append(var)
        by_stock[arc.stock].append(var)
    allocated = {demand_id: sum(by_demand[demand_id]) for demand_id in network.demands}
    for demand_id, item in network.demands.items():
        if by_demand[demand_id]:
            model.add(allocated[demand_id] <= item.request.outstanding_quantity)
    for key, terms in by_stock.items():
        model.add(sum(terms) <= network.stock[key])

    minima = []
    for index, group in enumerate(network.groups):
        minimum = model.new_int_var(0, FAIRNESS_SCALE, f"coverage_{index}")
        for demand_id in group:
            outstanding = network.demands[demand_id].request.outstanding_quantity
            model.add(outstanding * minimum <= FAIRNESS_SCALE * allocated[demand_id])
        minima.append(minimum)
    objectives = (
        (
            Objective.UNMET,
            sum(
                URGENCY_WEIGHT[item.urgency]
                * (item.request.outstanding_quantity - allocated[demand_id])
                for demand_id, item in network.demands.items()
            ),
        ),
        (Objective.FAIRNESS, sum(minima)),
        (
            Objective.DISTANCE,
            sum(arc.metres * variables[arc.center, arc.demand_id] for arc in network.arcs),
        ),
        (
            Objective.TIE,
            sum(arc.rank * variables[arc.center, arc.demand_id] for arc in network.arcs),
        ),
    )
    return model, variables, objectives


def _fits_integer_model(network: Network) -> bool:
    active_demand_limits: Counter[str] = Counter()
    active_stock_limits: Counter[tuple[str, str]] = Counter()
    for arc in network.arcs:
        active_demand_limits[arc.demand_id] += arc.limit
        active_stock_limits[arc.stock] += arc.limit
    fairness_limits = [
        FAIRNESS_SCALE
        * (
            network.demands[demand_id].request.outstanding_quantity
            + active_demand_limits[demand_id]
        )
        for group in network.groups
        for demand_id in group
    ]
    bounds = [
        *network.stock.values(),
        *active_stock_limits.values(),
        *fairness_limits,
        sum(
            URGENCY_WEIGHT[item.urgency]
            * (item.request.outstanding_quantity + active_demand_limits[demand_id])
            for demand_id, item in network.demands.items()
        ),
        sum(arc.limit * arc.metres for arc in network.arcs),
        sum(arc.limit * arc.rank for arc in network.arcs),
    ]
    return max(bounds) <= _CP_SAFE


def _load_cp_sat():
    try:
        from ortools.sat.python import cp_model
    except (ImportError, OSError) as error:
        raise SolverUnavailable(
            "Google OR-Tools CP-SAT is unavailable. Install backend/requirements-optimization.txt."
        ) from error
    return cp_model


def optimize(problem: AllocationProblem, config: SolverConfig | None = None) -> AllocationResult:
    started = perf_counter()
    config = SolverConfig() if config is None else config
    cp_model = _load_cp_sat()
    network = Network.build(problem)
    stages: list[StageResult] = []
    incumbent = None

    def finish(status: Status, message: str | None = None) -> AllocationResult:
        return AllocationResult(
            method=Method.CP_SAT,
            status=status,
            stages=tuple(stages),
            plan=incumbent,
            optimality_proven=status is Status.OPTIMAL,
            elapsed_seconds=perf_counter() - started,
            message=message,
        )

    if not _fits_integer_model(network):
        return finish(Status.MODEL_INVALID, "Input exceeds safe CP-SAT integer bounds.")

    model, variables, objectives = _build_model(cp_model, network)
    for name, expression in objectives:
        if name is Objective.FAIRNESS:
            model.maximize(expression)
        else:
            model.minimize(expression)
        invalid = model.validate()
        if invalid:
            stages.append(StageResult(objective=name, status=Status.MODEL_INVALID))
            return finish(Status.MODEL_INVALID, invalid)

        remaining = config.time_limit_seconds - (perf_counter() - started)
        if remaining <= 0:
            stages.append(StageResult(objective=name, status=Status.UNKNOWN))
            return finish(
                Status.UNKNOWN,
                "Time budget expired before the next stage; optimization incomplete.",
            )

        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = remaining
        solver.parameters.random_seed = config.seed
        solver.parameters.num_search_workers = 1
        status = Status(solver.status_name(solver.solve(model)))
        if status not in {Status.OPTIMAL, Status.FEASIBLE}:
            stages.append(StageResult(objective=name, status=status))
            message = {
                Status.INFEASIBLE: "CP-SAT proved this stage infeasible.",
                Status.UNKNOWN: "CP-SAT stopped without a solution or proof for this stage.",
                Status.MODEL_INVALID: "CP-SAT rejected this stage model.",
            }[status]
            if incumbent is not None:
                message += " The preceding validated plan is retained."
            return finish(status, message)

        quantities = {key: solver.value(variable) for key, variable in variables.items()}
        try:
            candidate = build_plan(network, network.materialize(quantities))
            value = getattr(candidate.objectives, name.value)
            if any(
                getattr(candidate.objectives, prior.objective.value) != prior.value
                for prior in stages
            ):
                raise DomainError("candidate changes a previously proven objective")
            if status is Status.OPTIMAL and solver.value(expression) != value:
                raise DomainError("proven CP-SAT objective disagrees with independent scoring")
        except ValueError as error:
            stages.append(StageResult(objective=name, status=Status.MODEL_INVALID))
            return finish(Status.MODEL_INVALID, f"Independent solution validation failed: {error}")

        bound = solver.best_objective_bound
        stages.append(
            StageResult(
                objective=name,
                status=status,
                value=value,
                best_bound=bound if isfinite(bound) else None,
            )
        )
        if status is Status.FEASIBLE and incumbent is not None:
            previous = getattr(incumbent.objectives, name.value)
            worse = value < previous if name is Objective.FAIRNESS else value > previous
            if worse:
                return finish(
                    status, "Stage has no optimality proof; retained the better validated plan."
                )
        incumbent = candidate
        if status is Status.FEASIBLE:
            return finish(status, "Stage produced a validated plan without an optimality proof.")
        if name is not Objective.TIE:
            model.add(expression == value)
            model.clear_hints()
            for key, variable in variables.items():
                model.add_hint(variable, quantities[key])
    return finish(Status.OPTIMAL)
