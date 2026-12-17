"""Generate deterministic, fictional logistics scenarios using P1 snapshots."""

from bisect import bisect_right
from collections import Counter
from datetime import timedelta
from itertools import accumulate
from random import Random

from pydantic import TypeAdapter

from wintergrid.domain.delivery import Delivery, Vehicle, Volunteer, VolunteerAvailability
from wintergrid.domain.events import (
    DemandChanged,
    DemandChangedPayload,
    DisruptionEvent,
    DisruptionKind,
    DisruptionPayload,
    DisruptionSource,
    VolunteerCancelled,
    VolunteerCancelledPayload,
)
from wintergrid.domain.inventory import Inventory
from wintergrid.domain.resources import (
    Allocation,
    CollectionCenter,
    ResourceDemand,
    ResourceType,
    Shelter,
)

from .schema import (
    AS_OF,
    CapacityRange,
    DatasetMetadata,
    Preset,
    PrioritizedDemand,
    ReservationAttempt,
    ReservationConflict,
    Scenario,
    ScenarioConfig,
    ScenarioEvent,
    Seed,
)
from .travel import TravelMatrix

_TIMESTAMP = {"created_at": AS_OF, "updated_at": AS_OF}
_EVENT_TIME = AS_OF + timedelta(minutes=15)
_SEED_ADAPTER = TypeAdapter(Seed)


def _coordinates(rng: Random) -> dict[str, float]:
    return {
        "latitude_deg": rng.randint(28_570_000, 28_660_000) / 1_000_000,
        "longitude_deg": rng.randint(77_150_000, 77_280_000) / 1_000_000,
    }


def _sites(preset: Preset, rng: Random) -> tuple[tuple[Shelter, ...], tuple[CollectionCenter, ...]]:
    shelter_count, center_count, _ = preset.counts
    shelters = tuple(
        Shelter(
            id=f"shelter-{i:03}",
            name=f"Synthetic Shelter {i:03}",
            **(
                {"latitude_deg": 28.560, "longitude_deg": 76.875}
                if preset is Preset.ISOLATED_SHELTER and i == shelter_count
                else _coordinates(rng)
            ),
            **_TIMESTAMP,
        )
        for i in range(1, shelter_count + 1)
    )
    centers = tuple(
        CollectionCenter(
            id=f"center-{i:03}",
            name=f"Synthetic Collection Center {i:03}",
            **_coordinates(rng),
            **_TIMESTAMP,
        )
        for i in range(1, center_count + 1)
    )
    return shelters, centers


def _demands(
    shelters: tuple[Shelter, ...], config: ScenarioConfig, rng: Random
) -> tuple[PrioritizedDemand, ...]:
    weights = tuple(accumulate(window.weight for window in config.urgency))
    demands = []
    for shelter in shelters:
        for spec in config.resources:
            window = config.urgency[bisect_right(weights, rng.randrange(weights[-1]))]
            request = ResourceDemand(
                id=f"demand-{len(demands) + 1:04}",
                shelter_id=shelter.id,
                resource_id=spec.id,
                requested_quantity=rng.randint(spec.min_demand, spec.max_demand),
                **_TIMESTAMP,
            )
            demands.append(
                PrioritizedDemand(
                    request=request,
                    urgency=window.level,
                    delivery_deadline=AS_OF + timedelta(minutes=window.deadline_minutes),
                )
            )
    return tuple(demands)


def _inventory(
    centers: tuple[CollectionCenter, ...],
    demands: tuple[PrioritizedDemand, ...],
    config: ScenarioConfig,
    preset: Preset,
) -> tuple[Inventory, ...]:
    totals: Counter[str] = Counter()
    first_resource = config.resources[0].id
    competitors = [row.request for row in demands if row.request.resource_id == first_resource][:2]
    for item in demands:
        totals[item.request.resource_id] += item.request.requested_quantity
    percent = config.inventory_percent
    if percent is None:
        percent = 15 if preset is Preset.CRITICAL_SHORTAGE else 110
    stock = []
    for index, center in enumerate(centers):
        for spec in config.resources:
            supplied = totals[spec.id] * percent // 100
            per_center, remainder = divmod(supplied, len(centers))
            quantity = per_center + int(index < remainder)
            if preset is Preset.SATISFIABLE:
                quantity = supplied if index == 0 else 0
            if preset is Preset.RESERVATION_CONFLICT and index == 0 and spec.id == first_resource:
                quantity = min(request.requested_quantity for request in competitors)
            stock.append(
                Inventory(
                    id=f"inventory-{len(stock) + 1:04}",
                    collection_center_id=center.id,
                    resource_id=spec.id,
                    received_quantity=quantity,
                    **_TIMESTAMP,
                )
            )
    return tuple(stock)


def _fleet(
    preset: Preset, config: ScenarioConfig, demands: tuple[PrioritizedDemand, ...], rng: Random
) -> tuple[Vehicle, ...]:
    capacity = config.vehicle_capacity
    if capacity is None:
        if preset is Preset.INSUFFICIENT_TRANSPORT:
            maximum = max(spec.grams_per_unit for spec in config.resources) - 1
            if maximum < 1:
                raise ValueError("insufficient transport needs a resource heavier than one gram")
            capacity = CapacityRange(min_grams=maximum, max_grams=maximum)
        elif preset is Preset.SATISFIABLE:
            unit_grams = {spec.id: spec.grams_per_unit for spec in config.resources}
            loads: Counter[str] = Counter()
            for item in demands:
                demand = item.request
                loads[demand.shelter_id] += (
                    demand.requested_quantity * unit_grams[demand.resource_id]
                )
            capacity = CapacityRange(min_grams=max(loads.values()), max_grams=max(loads.values()))
        else:
            capacity = CapacityRange(min_grams=55_000, max_grams=180_000)
    return tuple(
        Vehicle(
            id=f"vehicle-{i:03}",
            name=f"Synthetic Vehicle {i:03}",
            capacity_grams=rng.randint(capacity.min_grams, capacity.max_grams),
            **_TIMESTAMP,
        )
        for i in range(1, preset.counts[2] + 1)
    )


def _allocation(demand: ResourceDemand, ledger: Inventory, id_: str, quantity: int) -> Allocation:
    return Allocation(
        id=id_,
        demand_id=demand.id,
        shelter_id=demand.shelter_id,
        collection_center_id=ledger.collection_center_id,
        resource_id=demand.resource_id,
        quantity=quantity,
        created_at=AS_OF,
    )


def _conflict(demands: tuple[PrioritizedDemand, ...], ledger: Inventory) -> ReservationConflict:
    competitors = [
        item.request for item in demands if item.request.resource_id == ledger.resource_id
    ]
    attempts = [
        ReservationAttempt(
            reservation_id=f"attempt-reservation-{i}",
            expected_demand_version=demand.version,
            allocation=_allocation(
                demand, ledger, f"attempt-allocation-{i}", ledger.balance.available
            ),
        )
        for i, demand in enumerate(competitors[:2], start=1)
    ]
    return ReservationConflict(
        inventory_id=ledger.id,
        expected_inventory_version=ledger.version,
        attempts=(attempts[0], attempts[1]),
    )


def _cancellation(
    demands: tuple[PrioritizedDemand, ...],
    inventory: tuple[Inventory, ...],
    volunteers: tuple[Volunteer, ...],
    resources: tuple[ResourceType, ...],
) -> tuple[
    tuple[PrioritizedDemand, ...],
    tuple[Inventory, ...],
    tuple[Volunteer, ...],
    Delivery,
    VolunteerCancelled,
]:
    demand = demands[0].request
    ledger = next(
        (
            entry
            for entry in inventory
            if entry.resource_id == demand.resource_id and entry.balance.available
        ),
        None,
    )
    if ledger is None:
        raise ValueError(
            "volunteer cancellation needs stock to reserve one unit for its assignment"
        )
    allocation = _allocation(demand, ledger, "allocation-demo-001", 1)
    committed = demand.allocate(allocation, expected_version=demand.version, at=AS_OF)
    updated_ledger = ledger.reserve(
        "reservation-demo-001",
        committed,
        allocation.id,
        expected_version=ledger.version,
        expected_demand_version=committed.version,
        at=AS_OF,
    )
    updated_demand = PrioritizedDemand(
        request=committed,
        urgency=demands[0].urgency,
        delivery_deadline=demands[0].delivery_deadline,
    )
    delivery = Delivery(
        id="delivery-demo-001",
        reservation_id="reservation-demo-001",
        allocation=allocation,
        resource=resources[0],
        **_TIMESTAMP,
    )
    assigned = volunteers[0].transition(
        VolunteerAvailability.ASSIGNED,
        expected_version=volunteers[0].version,
        delivery_id=delivery.id,
        at=AS_OF,
    )
    cancelled = assigned.transition(
        VolunteerAvailability.UNAVAILABLE,
        expected_version=assigned.version,
        delivery_id=delivery.id,
        at=_EVENT_TIME,
    )
    event = VolunteerCancelled(
        event_id="event-volunteer-cancellation",
        schema_version=1,
        aggregate_id=assigned.id,
        aggregate_version=cancelled.version,
        timestamp=_EVENT_TIME,
        correlation_id="correlation-volunteer-cancellation",
        payload=VolunteerCancelledPayload(delivery_id=delivery.id, reason="Synthetic withdrawal"),
    )
    return (
        (updated_demand, *demands[1:]),
        tuple(updated_ledger if entry.id == ledger.id else entry for entry in inventory),
        (assigned, *volunteers[1:]),
        delivery,
        event,
    )


def _demand_increase(demand: ResourceDemand) -> DemandChanged:
    revised = demand.revise_quantity(
        demand.requested_quantity + max(1, demand.requested_quantity // 2),
        expected_version=demand.version,
        at=_EVENT_TIME,
    )
    return DemandChanged(
        event_id="event-demand-increase",
        schema_version=1,
        aggregate_id=demand.id,
        aggregate_version=revised.version,
        timestamp=_EVENT_TIME,
        correlation_id="correlation-demand-increase",
        payload=DemandChangedPayload(
            shelter_id=demand.shelter_id,
            resource_id=demand.resource_id,
            requested_quantity=revised.requested_quantity,
            outstanding_quantity=revised.outstanding_quantity,
        ),
    )


def generate(preset: Preset, seed: int, config: ScenarioConfig | None = None) -> Scenario:
    """Build a validated baseline and event stream using only versioned local inputs."""
    seed = _SEED_ADAPTER.validate_python(seed)
    preset = Preset(preset)
    config = ScenarioConfig() if config is None else ScenarioConfig.model_validate(config)
    rng = Random(seed)
    shelters, centers = _sites(preset, rng)
    resources = tuple(
        ResourceType(
            id=spec.id,
            name=spec.name,
            unit=spec.unit,
            grams_per_unit=spec.grams_per_unit,
            created_at=AS_OF,
        )
        for spec in config.resources
    )
    demands = _demands(shelters, config, rng)
    inventory = _inventory(centers, demands, config, preset)
    volunteers = tuple(
        Volunteer(id=f"volunteer-{i:03}", name=f"Synthetic Volunteer {i:03}", **_TIMESTAMP)
        for i in range(1, preset.counts[2] + 1)
    )
    events: list[ScenarioEvent] = [
        DisruptionEvent(
            event_id="event-weather",
            schema_version=1,
            aggregate_id="disruption-weather",
            aggregate_version=1,
            timestamp=AS_OF + timedelta(minutes=10),
            correlation_id="correlation-weather",
            payload=DisruptionPayload(
                kind=DisruptionKind.WEATHER,
                source=DisruptionSource.SYNTHETIC,
                observed_at=AS_OF + timedelta(minutes=10),
                description="Fictional cold wave for a disruption replay exercise",
            ),
        )
    ]
    deliveries: tuple[Delivery, ...] = ()
    if preset is Preset.VOLUNTEER_CANCELLATION:
        demands, inventory, volunteers, delivery, cancellation = _cancellation(
            demands, inventory, volunteers, resources
        )
        deliveries = (delivery,)
        events.append(cancellation)
    if preset is Preset.DEMAND_INCREASE:
        events.append(_demand_increase(demands[0].request))
    return Scenario(
        metadata=DatasetMetadata(
            preset=preset,
            seed=seed,
            as_of=AS_OF,
            classification="synthetic",
            provenance="seeded fiction; no external records",
            schema_version=1,
        ),
        config=config,
        shelters=shelters,
        centers=centers,
        resources=resources,
        demands=demands,
        inventory=inventory,
        volunteers=volunteers,
        vehicles=_fleet(preset, config, demands, rng),
        deliveries=deliveries,
        events=tuple(events),
        travel=TravelMatrix.build((*centers, *shelters), config.estimated_speed_kph),
        reservation_conflict=(
            _conflict(demands, inventory[0]) if preset is Preset.RESERVATION_CONFLICT else None
        ),
        isolated_shelter_id=shelters[-1].id if preset is Preset.ISOLATED_SHELTER else None,
    )
