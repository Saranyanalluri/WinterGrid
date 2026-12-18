"""Coordinator read projection for the operational map."""

from wintergrid.domain.delivery import Delivery, DeliveryStatus
from wintergrid.inventory import InventoryService
from wintergrid.inventory.repository import WriteConflict
from wintergrid.replanning.planning import snapshot_inputs
from wintergrid.replanning.store import StagedRepository

from .application import Application
from .schemas import MapDemand, MapRoute, OperationsMap, PlanView, RouteCommitment, Stock


def map_route(entry, inventory: InventoryService, *, disabled: bool) -> MapRoute:
    commitments = []
    for booking in entry.bookings:
        batch = inventory.batch(booking.batch_id)
        commitments.append(
            RouteCommitment(
                batch_id=batch.id,
                allocation=booking.allocation,
                status=batch.status,
                version=batch.version,
                updated_at=batch.updated_at,
            )
        )
    return MapRoute(
        route=entry.route,
        batch_ids=tuple(booking.batch_id for booking in entry.bookings),
        disabled=disabled,
        commitments=tuple(commitments),
        basis=entry.basis,
    )


def operations_map(service: Application, *, local: bool) -> OperationsMap:
    scenario = service.scenario()
    planner = service.planner_for(scenario)
    stage = StagedRepository(service.repo)
    head, plan = planner.snapshot(stage)
    inputs, stock = snapshot_inputs(
        stage, scenario, head, service.routing.shift_seconds, planner.external
    )
    inventory = InventoryService(stage)
    delivery_rows = stage.read(
        tuple(
            sorted(
                {
                    f"delivery#{allocation.id}"
                    for demand in inputs.demands
                    for allocation in demand.request.allocations
                }
            )
        )
    )
    deliveries = {
        key.removeprefix("delivery#"): Delivery.model_validate_json(row.payload)
        for key, row in delivery_rows.items()
    }
    base_urgency = {row.request.id: row.urgency for row in scenario.demands} | head.urgency
    demands = tuple(
        MapDemand(
            id=row.request.id,
            shelter_id=row.request.shelter_id,
            resource_id=row.request.resource_id,
            version=row.request.version,
            urgency=row.urgency,
            base_urgency=base_urgency[row.request.id],
            requested_quantity=row.request.requested_quantity,
            outstanding_quantity=row.request.outstanding_quantity,
            fulfilled_quantity=sum(
                allocation.quantity
                for allocation in row.request.allocations
                if allocation.id in deliveries
                and deliveries[allocation.id].status is DeliveryStatus.COMPLETED
            ),
        )
        for row in inputs.demands
    )
    stage.read(
        tuple(
            sorted(
                {f"batch#{booking.batch_id}" for route in plan.routes for booking in route.bookings}
            )
        )
    )
    routes = tuple(
        map_route(entry, inventory, disabled=entry.route.vehicle_id in head.disabled_vehicles)
        for entry in plan.routes
    )
    # The plan head fences publication. Delivery states are live ledger observations.
    if stage.get(planner.head_key) != service.repo.get(planner.head_key):
        raise WriteConflict("plan head changed during map read")
    return OperationsMap(
        synthetic=True,
        operational_time=head.as_of,
        execution="local" if local else "queued",
        distance_basis="planning_matrix_estimate",
        plan=PlanView(
            version=plan.version,
            status=head.status,
            disabled_vehicles=head.disabled_vehicles,
            route_count=len(routes),
        ),
        shelters=scenario.shelters,
        warehouses=scenario.centers,
        volunteers=inputs.volunteers,
        resources=scenario.resources,
        inventory=tuple(Stock.model_validate(row, from_attributes=True) for row in stock),
        demands=demands,
        routes=routes,
        recovery=head.recovery,
        event_versions=head.cursors,
        providers=service.providers.status(scenario),
        plan_weather=plan.weather,
        plan_weather_rule=plan.weather_rule,
    )
