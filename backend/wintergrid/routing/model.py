"""Compile validated allocations into capacity-bounded pickup/delivery jobs."""

from dataclasses import dataclass
from functools import cache
from heapq import heappop, heappush
from math import ceil, floor
from typing import Annotated, Self

from pydantic import Field, model_validator

from wintergrid.allocation import AllocationProblem, validate_solution
from wintergrid.allocation.problem import URGENCY_WEIGHT
from wintergrid.domain.common import Id, PositiveQuantity, Quantity, Snapshot, UtcTimestamp
from wintergrid.domain.delivery import Vehicle, Volunteer, VolunteerAvailability
from wintergrid.domain.resources import Allocation, CollectionCenter, ResourceType
from wintergrid.scenarios import Scenario
from wintergrid.scenarios.schema import PrioritizedDemand
from wintergrid.scenarios.travel import TravelMatrix

from .results import UnassignedReason


class DeliveryWindow(Snapshot):
    demand_id: Id
    opens_at: UtcTimestamp
    closes_at: UtcTimestamp

    @model_validator(mode="after")
    def check_order(self) -> Self:
        if self.closes_at < self.opens_at:
            raise ValueError("delivery window closes before opening")
        return self


class RoutingConfig(Snapshot):
    time_limit_seconds: Annotated[float, Field(ge=0, allow_inf_nan=False)] = 1.5
    shift_seconds: PositiveQuantity = 28_800
    service_seconds: Quantity = 60
    require_all: bool = False
    delivery_windows: tuple[DeliveryWindow, ...] = ()


@dataclass(frozen=True)
class Crew:
    vehicle: Vehicle
    volunteer: Volunteer
    depot: int


@dataclass(frozen=True)
class Job:
    id: str
    allocation: Allocation
    resource: ResourceType
    quantity: int
    pickup: int
    delivery: int
    opens: int
    closes: int
    urgency_weight: int
    eligible_vehicles: tuple[int, ...]

    @property
    def load(self) -> int:
        return self.quantity * self.resource.grams_per_unit


@dataclass(frozen=True)
class TravelCosts:
    site_ids: tuple[str, ...]
    distance_metres: tuple[tuple[int, ...], ...]
    duration_seconds: tuple[tuple[int, ...], ...]


@dataclass(frozen=True)
class OperationalRouting:
    as_of: UtcTimestamp
    centers: tuple[CollectionCenter, ...]
    vehicles: tuple[Vehicle, ...]
    volunteers: tuple[Volunteer, ...]
    demands: tuple[PrioritizedDemand, ...]
    resources: tuple[ResourceType, ...]
    travel: TravelMatrix | TravelCosts

    @classmethod
    def from_scenario(cls, scenario: Scenario) -> Self:
        return cls(
            scenario.metadata.as_of,
            scenario.centers,
            scenario.vehicles,
            scenario.volunteers,
            scenario.demands,
            scenario.resources,
            scenario.travel,
        )


@dataclass(frozen=True)
class RoutingProblem:
    scenario: OperationalRouting
    config: RoutingConfig
    allocations: tuple[Allocation, ...]
    fleet: tuple[Crew, ...]
    jobs: tuple[Job, ...]
    blocked: dict[str, UnassignedReason]
    preferred_crews: dict[str, frozenset[str]]

    @classmethod
    def build(
        cls,
        scenario: Scenario,
        allocations: tuple[Allocation, ...],
        config: RoutingConfig,
        *,
        max_lot_quantity: int | None = None,
    ) -> Self:
        return cls.build_operational(
            OperationalRouting.from_scenario(scenario),
            AllocationProblem.from_scenario(scenario),
            allocations,
            config,
            max_lot_quantity=max_lot_quantity,
        )

    @classmethod
    def build_operational(
        cls,
        scenario: OperationalRouting,
        stock: AllocationProblem,
        allocations: tuple[Allocation, ...],
        config: RoutingConfig,
        *,
        excluded_vehicles: frozenset[str] = frozenset(),
        preferred_crews: dict[str, frozenset[str]] | None = None,
        max_lot_quantity: int | None = None,
    ) -> Self:
        if max_lot_quantity is not None and max_lot_quantity < 1:
            raise ValueError("lot quantity limit must be positive")
        validate_solution(stock, allocations)
        demands = {item.request.id: item for item in scenario.demands}
        allocations = tuple(
            sorted(
                allocations,
                key=lambda a: (
                    demands[a.demand_id].request.created_at,
                    a.demand_id,
                    a.collection_center_id,
                    a.id,
                ),
            )
        )
        sites = {site: index for index, site in enumerate(scenario.travel.site_ids)}
        centers = sorted(scenario.centers, key=lambda center: center.id)
        vehicles = sorted(scenario.vehicles, key=lambda vehicle: vehicle.id)
        volunteers = sorted(scenario.volunteers, key=lambda volunteer: volunteer.id)
        fleet = tuple(
            Crew(vehicle, volunteer, sites[centers[i % len(centers)].id])
            for i, (vehicle, volunteer) in enumerate(zip(vehicles, volunteers, strict=True))
            if volunteer.availability is VolunteerAvailability.AVAILABLE
            and vehicle.id not in excluded_vehicles
        )
        resources = {resource.id: resource for resource in scenario.resources}
        windows = {window.demand_id: window for window in config.delivery_windows}
        if len(windows) != len(config.delivery_windows) or windows.keys() - demands.keys():
            raise ValueError("duplicate or unknown delivery window demand IDs")

        baseline = scenario.as_of
        durations = scenario.travel.duration_seconds

        @cache
        def shortest(origin: int) -> tuple[int, ...]:
            # Used only when a direct trip fails, so a rounded matrix cannot overstate
            # the lower bound used to rule a job out.
            limits = [float("inf")] * len(durations)
            limits[origin] = 0
            heap = [(0, origin)]
            while heap:
                current, site = heappop(heap)
                if current != limits[site]:
                    continue
                for target, leg in enumerate(durations[site]):
                    candidate = current + leg
                    if candidate < limits[target]:
                        limits[target] = candidate
                        heappush(heap, (candidate, target))
            return tuple(int(limit) for limit in limits)

        jobs = []
        blocked = {}
        for allocation in allocations:
            item = demands[allocation.demand_id]
            resource = resources[allocation.resource_id]
            if not fleet:
                blocked[allocation.id] = UnassignedReason.NO_AVAILABLE_VOLUNTEER
                continue
            capable = [
                i
                for i, crew in enumerate(fleet)
                if crew.vehicle.capacity_grams >= resource.grams_per_unit
            ]
            if not capable:
                blocked[allocation.id] = UnassignedReason.UNIT_EXCEEDS_CAPACITY
                continue

            window = windows.get(allocation.demand_id)
            opens = max(0, ceil((window.opens_at - baseline).total_seconds())) if window else 0
            deadline = (
                min(window.closes_at, item.delivery_deadline) if window else item.delivery_deadline
            )
            closes = min(config.shift_seconds, floor((deadline - baseline).total_seconds()))
            pickup, delivery = sites[allocation.collection_center_id], sites[allocation.shelter_id]

            def fits(
                to_pickup: int,
                to_delivery: int,
                to_depot: int,
                window_open: int = opens,
                window_close: int = closes,
            ) -> bool:
                finish = max(window_open, to_pickup + config.service_seconds + to_delivery)
                finish += config.service_seconds
                return finish <= window_close and finish + to_depot <= config.shift_seconds

            possible = []
            for index in capable:
                depot = fleet[index].depot
                if fits(
                    durations[depot][pickup],
                    durations[pickup][delivery],
                    durations[delivery][depot],
                ) or fits(
                    shortest(depot)[pickup], shortest(pickup)[delivery], shortest(delivery)[depot]
                ):
                    possible.append(index)
            if not possible:
                blocked[allocation.id] = UnassignedReason.TIME_WINDOW_UNREACHABLE
                continue

            largest = max(fleet[index].vehicle.capacity_grams for index in possible)
            lot_size = largest // resource.grams_per_unit
            if max_lot_quantity is not None:
                lot_size = min(lot_size, max_lot_quantity)
            remaining = allocation.quantity
            while remaining:
                quantity = min(remaining, lot_size)
                eligible = tuple(
                    index
                    for index in possible
                    if fleet[index].vehicle.capacity_grams >= quantity * resource.grams_per_unit
                )
                jobs.append(
                    Job(
                        id=f"lot-{len(jobs) + 1:06}",
                        allocation=allocation,
                        resource=resource,
                        quantity=quantity,
                        pickup=pickup,
                        delivery=delivery,
                        opens=opens,
                        closes=closes,
                        urgency_weight=URGENCY_WEIGHT[item.urgency],
                        eligible_vehicles=eligible,
                    )
                )
                remaining -= quantity
        return cls(
            scenario, config, allocations, fleet, tuple(jobs), blocked, preferred_crews or {}
        )

    def change_cost(self, job: Job, volunteer_id: str) -> int:
        preferred = self.preferred_crews.get(job.allocation.demand_id)
        return job.quantity if preferred and volunteer_id not in preferred else 0
