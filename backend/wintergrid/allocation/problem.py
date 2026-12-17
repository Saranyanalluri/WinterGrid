"""Allocation inputs and independent validation against domain snapshots."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from typing import Self

from pydantic import model_validator

from wintergrid.domain.common import DomainError, Id, Quantity, Snapshot, UtcTimestamp
from wintergrid.domain.inventory import Inventory, ReservationStatus
from wintergrid.domain.resources import Allocation
from wintergrid.scenarios.schema import PrioritizedDemand, Scenario, Urgency

URGENCY_WEIGHT = {Urgency.LOW: 1, Urgency.NORMAL: 2, Urgency.HIGH: 4, Urgency.CRITICAL: 8}
FAIRNESS_SCALE = 10_000

StockKey = tuple[str, str]
ArcKey = tuple[str, str]


class Distance(Snapshot):
    collection_center_id: Id
    shelter_id: Id
    metres: Quantity


class AllocationProblem(Snapshot):
    as_of: UtcTimestamp
    demands: tuple[PrioritizedDemand, ...]
    inventory: tuple[Inventory, ...]
    distances: tuple[Distance, ...]

    @model_validator(mode="after")
    def _validate_snapshots(self) -> Self:
        demand_ids = {row.request.id for row in self.demands}
        if len(demand_ids) != len(self.demands):
            raise ValueError("duplicate demand ID")
        if len({row.id for row in self.inventory}) != len(self.inventory) or len(
            {(row.collection_center_id, row.resource_id) for row in self.inventory}
        ) != len(self.inventory):
            raise ValueError("duplicate inventory ledger")
        if len({(d.collection_center_id, d.shelter_id) for d in self.distances}) != len(
            self.distances
        ):
            raise ValueError("duplicate allocation distance")
        if any(row.request.updated_at > self.as_of for row in self.demands) or any(
            ledger.updated_at > self.as_of for ledger in self.inventory
        ):
            raise ValueError("allocation problem predates an aggregate snapshot")

        allocations = [
            allocation for item in self.demands for allocation in item.request.allocations
        ]
        active = {allocation.id: allocation for allocation in allocations}
        if len(active) != len(allocations):
            raise ValueError("duplicate existing allocation ID")
        reservations = [
            reservation for ledger in self.inventory for reservation in ledger.reservations
        ]
        if len({r.allocation.id for r in reservations}) != len(reservations):
            raise ValueError("duplicate reservation allocation ID")
        for reservation in reservations:
            current = active.get(reservation.allocation.id)
            if current is not None and current != reservation.allocation:
                raise ValueError("reservation disagrees with its existing demand commitment")
        return self

    @classmethod
    def from_scenario(cls, scenario: Scenario) -> Self:
        indices = {site_id: index for index, site_id in enumerate(scenario.travel.site_ids)}
        return cls(
            as_of=scenario.metadata.as_of,
            demands=scenario.demands,
            inventory=scenario.inventory,
            distances=tuple(
                Distance(
                    collection_center_id=center.id,
                    shelter_id=shelter.id,
                    metres=scenario.travel.distance_metres[indices[center.id]][indices[shelter.id]],
                )
                for center in scenario.centers
                for shelter in scenario.shelters
            ),
        )


def unreserved_commitments(problem: AllocationProblem) -> Counter[StockKey]:
    accounted = {
        reservation.allocation.id
        for ledger in problem.inventory
        for reservation in ledger.reservations
        if reservation.status is not ReservationStatus.CANCELLED
    }
    outstanding: Counter[StockKey] = Counter()
    for item in problem.demands:
        for allocation in item.request.allocations:
            if allocation.id not in accounted:
                outstanding[allocation.collection_center_id, allocation.resource_id] += (
                    allocation.quantity
                )
    return outstanding


def usable_stock(problem: AllocationProblem) -> dict[StockKey, int]:
    committed = unreserved_commitments(problem)
    return {
        (ledger.collection_center_id, ledger.resource_id): max(
            0, ledger.balance.available - committed[ledger.collection_center_id, ledger.resource_id]
        )
        for ledger in problem.inventory
    }


@dataclass(frozen=True)
class Arc:
    center: str
    demand_id: str
    resource: str
    metres: int
    limit: int
    rank: int

    @property
    def stock(self) -> StockKey:
        return self.center, self.resource


@dataclass(frozen=True)
class Network:
    problem: AllocationProblem
    demands: dict[str, PrioritizedDemand]
    ledgers: dict[StockKey, Inventory]
    stock: dict[StockKey, int]
    arcs: tuple[Arc, ...]
    groups: tuple[tuple[str, ...], ...]

    @classmethod
    def build(cls, problem: AllocationProblem) -> Self:
        demands = {row.request.id: row for row in problem.demands}
        stock = usable_stock(problem)
        ledgers = {(row.collection_center_id, row.resource_id): row for row in problem.inventory}
        distances = {
            (row.collection_center_id, row.shelter_id): row.metres for row in problem.distances
        }
        grouped: dict[tuple[Urgency, str], list[str]] = defaultdict(list)
        centers_by_resource: dict[str, list[str]] = defaultdict(list)
        for center, resource in sorted(stock):
            if stock[center, resource] > 0:
                centers_by_resource[resource].append(center)
        edges = []
        for demand_id, item in sorted(demands.items()):
            demand = item.request
            if demand.outstanding_quantity == 0:
                continue
            grouped[item.urgency, demand.resource_id].append(demand_id)
            for center in centers_by_resource[demand.resource_id]:
                distance = distances.get((center, demand.shelter_id))
                if distance is not None:
                    limit = min(stock[center, demand.resource_id], demand.outstanding_quantity)
                    edges.append((center, demand.id, demand.resource_id, distance, limit))
        return cls(
            problem=problem,
            demands=demands,
            ledgers=ledgers,
            stock=stock,
            arcs=tuple(Arc(*edge, rank) for rank, edge in enumerate(sorted(edges), start=1)),
            groups=tuple(tuple(ids) for _, ids in sorted(grouped.items()) if len(ids) > 1),
        )

    def materialize(self, quantities: dict[ArcKey, int]) -> tuple[Allocation, ...]:
        allocations = []
        for arc in self.arcs:
            quantity = quantities.get((arc.center, arc.demand_id), 0)
            if quantity == 0:
                continue
            demand = self.demands[arc.demand_id].request
            ledger = self.ledgers[arc.stock]
            identity = f"{demand.id}/{demand.version}/{ledger.id}/{ledger.version}"
            allocation_id = "alloc-" + sha256(identity.encode("ascii")).hexdigest()[:40]
            allocations.append(
                Allocation(
                    id=allocation_id,
                    demand_id=demand.id,
                    shelter_id=demand.shelter_id,
                    collection_center_id=arc.center,
                    resource_id=arc.resource,
                    quantity=quantity,
                    created_at=self.problem.as_of,
                )
            )
        return tuple(allocations)


def validate_solution(problem: AllocationProblem, allocations: tuple[Allocation, ...]) -> None:
    """Check an exported plan directly against the source data, without solver variables."""
    demands = {row.request.id: row.request for row in problem.demands}
    stock = usable_stock(problem)
    distances = {(row.collection_center_id, row.shelter_id) for row in problem.distances}
    ids = (
        {allocation.id for demand in demands.values() for allocation in demand.allocations}
        | {
            allocation_id
            for demand in demands.values()
            for allocation_id in demand.released_allocation_ids
        }
        | {
            reservation.allocation.id
            for ledger in problem.inventory
            for reservation in ledger.reservations
        }
    )
    seen_arcs: set[ArcKey] = set()
    by_demand: Counter[str] = Counter()
    by_stock: Counter[StockKey] = Counter()
    for candidate in allocations:
        allocation = Allocation.model_validate(candidate)
        demand = demands.get(allocation.demand_id)
        arc = allocation.collection_center_id, allocation.demand_id
        stock_key = allocation.collection_center_id, allocation.resource_id
        if allocation.id in ids or arc in seen_arcs:
            raise DomainError("duplicate allocation ID or allocation arc")
        if demand is None or (demand.shelter_id, demand.resource_id) != (
            allocation.shelter_id,
            allocation.resource_id,
        ):
            raise DomainError("allocation does not match demand shelter and resource")
        if (
            stock_key not in stock
            or (allocation.collection_center_id, allocation.shelter_id) not in distances
        ):
            raise DomainError("allocation has no compatible stock ledger or distance")
        if allocation.created_at != problem.as_of:
            raise DomainError("allocation timestamp does not match the source snapshot")
        ids.add(allocation.id)
        seen_arcs.add(arc)
        by_demand[demand.id] += allocation.quantity
        by_stock[stock_key] += allocation.quantity
        if by_demand[demand.id] > demand.outstanding_quantity:
            raise DomainError("allocation exceeds outstanding demand")
        if by_stock[stock_key] > stock[stock_key]:
            raise DomainError("allocation exceeds uncommitted available inventory")
