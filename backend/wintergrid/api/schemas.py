"""Typed API payloads and persisted optimization jobs."""

from enum import StrEnum
from typing import Annotated, Generic, Literal, TypeVar

from pydantic import Field

from wintergrid.domain.common import Id, Quantity, Snapshot, UtcTimestamp, Version
from wintergrid.domain.delivery import Volunteer
from wintergrid.domain.inventory import InventoryBalance
from wintergrid.domain.resources import Allocation, CollectionCenter, ResourceType, Shelter
from wintergrid.inventory.models import BatchStatus, ReservationLine
from wintergrid.providers.models import (
    ProviderStatus,
    RoadGeometry,
    RouteBasis,
    Weather,
    WeatherRule,
)
from wintergrid.replanning.models import PlanningEvent, PlanningStatus, Recovery, ReplanResult
from wintergrid.routing.results import PlannedRoute
from wintergrid.scenarios.schema import Preset, Seed, Urgency

T = TypeVar("T")


class Page(Snapshot, Generic[T]):
    items: tuple[T, ...]
    next_offset: int | None


class Error(Snapshot):
    code: str
    message: str
    correlation_id: str


class Ready(Snapshot):
    status: Literal["ready"] = "ready"
    initialized: bool


class Demo(Snapshot):
    operation_id: Id
    preset: Preset = Preset.SMALL
    seed: Seed = 42


class DemoInfo(Demo):
    synthetic: Literal[True] = True


class InitialPlan(Snapshot):
    operation_id: Id
    expected_plan_version: Version
    demand_ids: Annotated[tuple[Id, ...], Field(min_length=1, max_length=50)]


class Disruption(Snapshot):
    operation_id: Id
    expected_plan_version: Version
    event: PlanningEvent


class ReserveRequest(Snapshot):
    operation_id: Id
    batch_id: Id
    at: UtcTimestamp
    expires_at: UtcTimestamp
    lines: Annotated[tuple[ReservationLine, ...], Field(min_length=1, max_length=25)]


class TransitionRequest(Snapshot):
    operation_id: Id
    at: UtcTimestamp
    expected_batch_version: Version


class MutationReceipt(Snapshot):
    operation_id: Id
    kind: str
    batch_id: Id | None
    batch_status: BatchStatus | None


class DemandView(Snapshot):
    id: Id
    shelter_id: Id
    resource_id: Id
    requested_quantity: int
    outstanding_quantity: int
    version: Version


class JobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    DEGRADED = "degraded"
    RECOVERY_REQUIRED = "recovery_required"
    IGNORED = "ignored_stale_event"
    DEFERRED = "deferred"
    FAILED = "failed"


class OperationView(Snapshot):
    operation_id: Id
    status: JobStatus
    result: ReplanResult | None = None
    error_code: str | None = None


class Job(Snapshot):
    view: OperationView
    event: PlanningEvent
    expected_plan_version: Version
    fingerprint: str
    lease_until: UtcTimestamp | None = None
    attempts: int = 0
    volunteer_owner: Id | None = None


class Stock(Snapshot):
    collection_center_id: Id
    resource_id: Id
    version: Version
    balance: InventoryBalance
    received_quantity: int


class PlanView(Snapshot):
    version: Version
    status: PlanningStatus | None = None
    disabled_vehicles: tuple[Id, ...] = ()
    route_count: int


class RouteView(Snapshot):
    route: PlannedRoute
    batch_ids: tuple[Id, ...]
    disabled: bool


class Metrics(Snapshot):
    stock: InventoryBalance
    received_quantity: int
    inventory_conserved: bool
    plans: int


class Dashboard(Snapshot):
    synthetic: bool
    shelters: int
    volunteers: int
    plan: PlanView
    metrics: Metrics


class MapDemand(DemandView):
    urgency: Urgency
    fulfilled_quantity: Quantity
    base_urgency: Urgency | None = None


class RouteCommitment(Snapshot):
    batch_id: Id
    allocation: Allocation
    status: BatchStatus
    version: Version
    updated_at: UtcTimestamp


class MapRoute(RouteView):
    commitments: tuple[RouteCommitment, ...]
    basis: RouteBasis = RouteBasis(method="mixed_matrix")


class OperationsMap(Snapshot):
    synthetic: bool
    plan: PlanView
    operational_time: UtcTimestamp
    execution: Literal["local", "queued"]
    distance_basis: Literal["planning_matrix_estimate"]
    shelters: tuple[Shelter, ...]
    warehouses: tuple[CollectionCenter, ...]
    volunteers: tuple[Volunteer, ...]
    resources: tuple[ResourceType, ...]
    inventory: tuple[Stock, ...]
    demands: tuple[MapDemand, ...]
    routes: tuple[MapRoute, ...]
    recovery: tuple[Recovery, ...]
    event_versions: dict[str, Version]
    providers: ProviderStatus | None = None
    plan_weather: Weather | None = None
    plan_weather_rule: WeatherRule | None = None


class GeometryView(Snapshot):
    geometry: RoadGeometry | None = None
    outcome: Literal[
        "cached", "refreshed", "disabled", "rate_limited", "unavailable", "site_limit", "missing"
    ]
