"""Canonical reports and objective scoring shared by CP-SAT and the baselines."""

from collections import Counter, defaultdict
from enum import StrEnum
from typing import Annotated

from pydantic import Field

from wintergrid.domain.common import Id, Quantity, Snapshot
from wintergrid.domain.resources import Allocation
from wintergrid.scenarios.schema import Urgency

from .problem import (
    FAIRNESS_SCALE,
    URGENCY_WEIGHT,
    Network,
    unreserved_commitments,
    validate_solution,
)


class Method(StrEnum):
    CP_SAT = "cp-sat"
    FIFO = "fifo"
    NEAREST_FIRST = "nearest-first"
    URGENCY_FIRST = "urgency-first"


class Status(StrEnum):
    OPTIMAL = "OPTIMAL"
    FEASIBLE = "FEASIBLE"
    INFEASIBLE = "INFEASIBLE"
    UNKNOWN = "UNKNOWN"
    MODEL_INVALID = "MODEL_INVALID"


class Objective(StrEnum):
    UNMET = "urgency_weighted_unmet"
    FAIRNESS = "fairness_min_coverage_bps_sum"
    DISTANCE = "allocation_distance_unit_metres"
    TIE = "canonical_arc_rank_cost"


class Objectives(Snapshot):
    urgency_weighted_unmet: Quantity
    fairness_min_coverage_bps_sum: Quantity
    allocation_distance_unit_metres: Quantity
    canonical_arc_rank_cost: Quantity


class StageResult(Snapshot):
    objective: Objective
    status: Status
    value: Quantity | None = None
    best_bound: float | None = None


class Coverage(Snapshot):
    outstanding: Quantity
    allocated: Quantity
    unmet: Quantity
    coverage_bps: Quantity | None


class Explanation(StrEnum):
    NO_DEMAND = "no_outstanding_demand"
    FULL = "fully_allocated"
    NO_STOCK = "no_compatible_allocatable_stock"
    STOCK_USED = "compatible_allocatable_stock_exhausted"
    STOCK_LEFT = "compatible_allocatable_stock_remains"


class DemandOutcome(Coverage):
    demand_id: Id
    shelter_id: Id
    urgency: Urgency
    resource_id: Id
    explanation: Explanation
    collection_center_ids: tuple[Id, ...]


class InventoryUse(Snapshot):
    inventory_id: Id
    collection_center_id: Id
    resource_id: Id
    available: Quantity
    reserved: Quantity
    in_transit: Quantity
    delivered: Quantity
    unreserved_committed: Quantity
    allocatable: Quantity
    allocated: Quantity
    remaining_allocatable: Quantity
    utilization_bps: Quantity | None


class AllocationPlan(Snapshot):
    allocations: tuple[Allocation, ...]
    objectives: Objectives
    demand_totals: Coverage
    demand: tuple[DemandOutcome, ...]
    inventory: tuple[InventoryUse, ...]
    coverage_by_urgency: dict[Urgency, Coverage]
    coverage_by_resource: dict[Id, Coverage]


class AllocationResult(Snapshot):
    method: Method
    status: Status
    optimality_proven: bool = False
    stages: tuple[StageResult, ...] = ()
    plan: AllocationPlan | None = None
    elapsed_seconds: Annotated[float, Field(ge=0, allow_inf_nan=False)]
    message: str | None = None


def _coverage(outstanding: int, allocated: int) -> Coverage:
    return Coverage(
        outstanding=outstanding,
        allocated=allocated,
        unmet=outstanding - allocated,
        coverage_bps=FAIRNESS_SCALE * allocated // outstanding if outstanding else None,
    )


def build_plan(network: Network, allocations: tuple[Allocation, ...]) -> AllocationPlan:
    validate_solution(network.problem, allocations)
    by_demand: Counter[str] = Counter()
    by_stock: Counter[tuple[str, str]] = Counter()
    sources: dict[str, list[str]] = defaultdict(list)
    distance_cost = tie_cost = 0
    arcs = {(arc.center, arc.demand_id): arc for arc in network.arcs}
    candidates: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for arc in network.arcs:
        candidates[arc.demand_id].append(arc.stock)
    for allocation in allocations:
        arc = arcs[allocation.collection_center_id, allocation.demand_id]
        by_demand[arc.demand_id] += allocation.quantity
        by_stock[arc.stock] += allocation.quantity
        sources[arc.demand_id].append(arc.center)
        distance_cost += allocation.quantity * arc.metres
        tie_cost += allocation.quantity * arc.rank

    outcomes = []
    for demand_id, item in sorted(network.demands.items()):
        demand = item.request
        coverage = _coverage(demand.outstanding_quantity, by_demand[demand_id])
        if not coverage.outstanding:
            reason = Explanation.NO_DEMAND
        elif not coverage.unmet:
            reason = Explanation.FULL
        elif not candidates[demand_id]:
            reason = Explanation.NO_STOCK
        elif any(network.stock[key] > by_stock[key] for key in candidates[demand_id]):
            reason = Explanation.STOCK_LEFT
        else:
            reason = Explanation.STOCK_USED
        outcomes.append(
            DemandOutcome(
                **coverage.model_dump(),
                demand_id=demand_id,
                shelter_id=demand.shelter_id,
                urgency=item.urgency,
                resource_id=demand.resource_id,
                explanation=reason,
                collection_center_ids=tuple(sorted(sources[demand_id])),
            )
        )

    covered_by_id = {outcome.demand_id: outcome for outcome in outcomes}
    fairness = sum(
        min(
            FAIRNESS_SCALE
            * covered_by_id[demand_id].allocated
            // covered_by_id[demand_id].outstanding
            for demand_id in group
        )
        for group in network.groups
    )
    committed = unreserved_commitments(network.problem)
    stock_outcomes = []
    for key, ledger in sorted(network.ledgers.items()):
        allocatable = network.stock[key]
        stock_outcomes.append(
            InventoryUse(
                inventory_id=ledger.id,
                collection_center_id=key[0],
                resource_id=key[1],
                **ledger.balance.model_dump(),
                unreserved_committed=committed[key],
                allocatable=allocatable,
                allocated=by_stock[key],
                remaining_allocatable=allocatable - by_stock[key],
                utilization_bps=FAIRNESS_SCALE * by_stock[key] // allocatable
                if allocatable
                else None,
            )
        )
    return AllocationPlan(
        allocations=tuple(
            sorted(allocations, key=lambda row: (row.collection_center_id, row.demand_id))
        ),
        objectives=Objectives(
            urgency_weighted_unmet=sum(URGENCY_WEIGHT[row.urgency] * row.unmet for row in outcomes),
            fairness_min_coverage_bps_sum=fairness,
            allocation_distance_unit_metres=distance_cost,
            canonical_arc_rank_cost=tie_cost,
        ),
        demand_totals=_coverage(
            sum(row.outstanding for row in outcomes), sum(row.allocated for row in outcomes)
        ),
        demand=tuple(outcomes),
        inventory=tuple(stock_outcomes),
        coverage_by_urgency={
            urgency: _coverage(
                sum(row.outstanding for row in outcomes if row.urgency == urgency),
                sum(row.allocated for row in outcomes if row.urgency == urgency),
            )
            for urgency in Urgency
        },
        coverage_by_resource={
            resource: _coverage(
                sum(row.outstanding for row in outcomes if row.resource_id == resource),
                sum(row.allocated for row in outcomes if row.resource_id == resource),
            )
            for resource in sorted(
                {row.resource_id for row in outcomes} | {key[1] for key in network.stock}
            )
        },
    )
