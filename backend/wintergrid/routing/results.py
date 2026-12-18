"""Serializable routing output with per-allocation accounting."""

from enum import StrEnum
from typing import Annotated

from pydantic import Field

from wintergrid.domain.common import Id, PositiveQuantity, Quantity, Snapshot, UtcTimestamp
from wintergrid.domain.resources import ResourceUnit


class RoutingMethod(StrEnum):
    ROUTING_MODEL = "routing-model"
    FIFO = "fifo"
    NEAREST_NEIGHBOR = "nearest-neighbor"
    URGENCY_FIRST = "urgency-first"


class RoutingStatus(StrEnum):
    FEASIBLE = "FEASIBLE"
    OPTIMAL = "OPTIMAL"
    TIMEOUT = "TIMEOUT"
    INFEASIBLE = "INFEASIBLE"
    FAILURE = "FAILURE"


class StopKind(StrEnum):
    START = "start"
    PICKUP = "pickup"
    DELIVERY = "delivery"
    END = "end"


class UnassignedReason(StrEnum):
    NO_AVAILABLE_VOLUNTEER = "no_available_volunteer"
    UNIT_EXCEEDS_CAPACITY = "resource_unit_exceeds_all_available_vehicle_capacities"
    TIME_WINDOW_UNREACHABLE = "delivery_time_window_or_shift_unreachable"
    NOT_SELECTED = "lot_not_selected_by_routing_method"
    TIMEOUT = "routing_timed_out"
    INFEASIBLE = "required_plan_infeasible"
    FAILURE = "routing_failed"


class RouteStop(Snapshot):
    kind: StopKind
    site_id: Id
    lot_id: Id | None = None
    allocation_id: Id | None = None
    resource_id: Id | None = None
    unit: ResourceUnit | None = None
    quantity: Quantity = 0
    arrival_at: UtcTimestamp
    service_start_at: UtcTimestamp
    departure_at: UtcTimestamp
    load_after_grams: Quantity


class PlannedRoute(Snapshot):
    vehicle_id: Id
    volunteer_id: Id
    capacity_grams: PositiveQuantity
    stops: tuple[RouteStop, ...]
    distance_metres: Quantity
    duration_seconds: Quantity


class AssignedQuantity(Snapshot):
    vehicle_id: Id
    volunteer_id: Id
    quantity: PositiveQuantity


class AllocationOutcome(Snapshot):
    allocation_id: Id
    resource_id: Id
    unit: ResourceUnit
    assigned_quantity: Quantity
    unassigned_quantity: Quantity
    assignments: tuple[AssignedQuantity, ...]
    reason: UnassignedReason | None


class RoutingResult(Snapshot):
    method: RoutingMethod
    status: RoutingStatus
    solver_status: str | None = None
    runtime_seconds: Annotated[float, Field(ge=0, allow_inf_nan=False)]
    routes: tuple[PlannedRoute, ...]
    allocations: tuple[AllocationOutcome, ...]
    assigned_quantity: Quantity
    unassigned_quantity: Quantity
    urgency_weighted_unassigned: Quantity
    distance_metres: Quantity
    duration_seconds: Quantity
    vehicles_used: Quantity
    message: str | None = None
