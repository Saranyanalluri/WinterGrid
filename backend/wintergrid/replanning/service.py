"""Versioned event processing and atomic publication of replanning proposals."""

from collections import Counter
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from time import perf_counter

from wintergrid.allocation import SolverConfig, optimize
from wintergrid.allocation.results import Status
from wintergrid.domain.common import DomainError, StaleVersionError
from wintergrid.domain.resources import Allocation
from wintergrid.inventory import (
    InventoryService,
    ReservationLine,
    Reserve,
    Transition,
    TransitionKind,
)
from wintergrid.inventory.models import BatchStatus
from wintergrid.inventory.repository import (
    MAX_ACTIONS,
    AmbiguousWrite,
    Repository,
    RetryableStorageError,
    Write,
    WriteConflict,
)
from wintergrid.inventory.service import OperationConflict, OutcomeUnknown
from wintergrid.providers.models import ProviderInputs, RouteBasis
from wintergrid.routing import RoutingConfig, RoutingProblem, solve_routing, validate_routes
from wintergrid.routing.results import RoutingStatus, StopKind

from .events import apply_event, assignment_counts, stream
from .models import (
    EVENT_ADAPTER,
    BookedRoute,
    Booking,
    DonationReceived,
    Head,
    Mode,
    PlanningEvent,
    PlanningStatus,
    PlanOwner,
    ProcessedEvent,
    PublishedPlan,
    ReplanResult,
)
from .planning import (
    allocation_problem,
    measure,
    select_routes,
    snapshot_inputs,
    validate_replacement,
)
from .store import StagedRepository, decode_plan, encode_plan, record


def _identity(prefix: str, *parts: str) -> str:
    return f"{prefix}-" + sha256("/".join(parts).encode()).hexdigest()[:40]


class PlanningFailure(DomainError):
    def __init__(
        self,
        message: str,
        *,
        allocation_status=None,
        routing_status=None,
        candidate=None,
        atomic_actions=None,
        retained=False,
    ):
        super().__init__(message)
        self.allocation_status = allocation_status
        self.routing_status = routing_status
        self.candidate = candidate
        self.atomic_actions = atomic_actions
        self.retained = retained


class ReplanningService:
    def __init__(
        self,
        repository: Repository,
        scenario,
        plan_id: str,
        *,
        allocation_config: SolverConfig | None = None,
        routing_config: RoutingConfig | None = None,
        external: ProviderInputs | None = None,
    ) -> None:
        self.repository = repository
        self.scenario = scenario
        self.plan_id = plan_id
        self.head_key = f"replan-head#{plan_id}"
        self.layout_hash = sha256(scenario.model_dump_json().encode()).hexdigest()
        self.allocation_config = allocation_config or SolverConfig(time_limit_seconds=2)
        self.routing_config = routing_config or RoutingConfig(time_limit_seconds=1)
        self.external = external or ProviderInputs()

    def _plan_key(self, version: int) -> str:
        return f"replan-plan#{self.plan_id}#{version:010}"

    def _event_key(self, event_id: str) -> str:
        return f"replan-event#{self.plan_id}#{event_id}"

    def initialize(self) -> None:
        """Create an empty head over an initialized P5 inventory namespace."""
        head = Head(layout_hash=self.layout_hash, as_of=self.scenario.metadata.as_of)
        plan = PublishedPlan(version=1)
        self.repository.commit(
            (
                Write(record("replan-owner", PlanOwner(plan_id=self.plan_id)), None),
                Write(record(self.head_key, head), None),
                Write(encode_plan(self._plan_key(1), plan), None),
            )
        )

    def snapshot(self, repository=None) -> tuple[Head, PublishedPlan]:
        repo = self.repository if repository is None else repository
        head_row = repo.get(self.head_key)
        if head_row is None:
            raise DomainError("replanning head has not been initialized")
        head = Head.model_validate_json(head_row.payload)
        if head.layout_hash != self.layout_hash:
            raise DomainError("operational layout differs from initialized scenario")
        return head, self.plan_version(head.plan_version, repo)

    def plan_version(self, version: int, repository=None) -> PublishedPlan:
        """Read an immutable route snapshot for a published version."""
        repo = self.repository if repository is None else repository
        plan_row = repo.get(self._plan_key(version))
        if plan_row is None:
            raise DomainError("published plan version is missing")
        return decode_plan(plan_row)

    def audit(self) -> tuple[ProcessedEvent, ...]:
        return tuple(
            ProcessedEvent.model_validate_json(row.payload)
            for row in sorted(
                self.repository.scan(f"replan-event#{self.plan_id}#"), key=lambda row: row.key
            )
        )

    def _existing(self, row, event: PlanningEvent) -> ReplanResult | None:
        if row is None:
            return None
        processed = ProcessedEvent.model_validate_json(row.payload)
        if processed.event != event:
            raise OperationConflict("event ID already has a different payload")
        return processed.result

    def event_result(self, event: PlanningEvent) -> ReplanResult | None:
        """Read the durable result without evaluating the event again."""
        return self._existing(self.repository.get(self._event_key(event.event_id)), event)

    def process(
        self,
        event: PlanningEvent,
        *,
        mode: Mode = Mode.INCREMENTAL,
        expected_plan_version: int | None = None,
    ) -> ReplanResult:
        started = perf_counter()
        event = EVENT_ADAPTER.validate_python(event)
        event_key = self._event_key(event.event_id)
        ambiguous = False
        latest_error = None
        for _ in range(4):
            try:
                staged = StagedRepository(self.repository)
                prior = staged.get(event_key)
                replay = self._existing(prior, event)
                if replay is not None and replay.status is not PlanningStatus.DEFERRED:
                    return replay
                head, plan = self.snapshot(staged)
                if expected_plan_version is not None and expected_plan_version != head.plan_version:
                    raise StaleVersionError("active plan no longer matches the requested version")
                watermark = head.cursors.get(stream(event), 0)
                if replay is not None and event.aggregate_version > watermark + 1:
                    return replay
                staged, changed_head, replacement, result, guard = self._prepare(
                    staged,
                    head,
                    plan,
                    event,
                    Mode(mode),
                    started,
                    watermark,
                )
                if replacement.version != plan.version:
                    key = self._plan_key(replacement.version)
                    staged.get(key)
                    staged.dirty[key] = encode_plan(key, replacement)
                changed_head = changed_head.model_copy(update={"revision": head.revision + 1})
                staged.dirty[self.head_key] = record(
                    self.head_key, changed_head, changed_head.revision
                )
                staged.dirty[event_key] = record(
                    event_key,
                    ProcessedEvent(event=event, result=result),
                    prior.version + 1 if prior else 1,
                )
                self.repository.commit(staged.actions(guard))
                return result
            except (WriteConflict, RetryableStorageError) as error:
                latest_error = error
                ambiguous |= isinstance(error, AmbiguousWrite)
        try:
            replay = self._existing(self.repository.get(event_key), event)
            if replay is not None and replay.status is not PlanningStatus.DEFERRED:
                return replay
        except RetryableStorageError as error:
            raise OutcomeUnknown(
                "replanning publication could not be reconciled; retry the same event"
            ) from error
        if ambiguous:
            raise OutcomeUnknown(
                "replanning publication could not be reconciled; retry the same event"
            ) from latest_error
        raise WriteConflict(
            "replanning publication exceeded its compare-and-swap retry budget"
        ) from latest_error

    def _prepare(self, staged, head, plan, event, mode, started, watermark):
        before_inputs, _ = snapshot_inputs(
            staged, self.scenario, head, self.routing_config.shift_seconds, self.external
        )
        before = measure(staged, before_inputs, plan, set(head.disabled_vehicles))

        def outcome(status, **kwargs):
            return ReplanResult(
                event_id=event.event_id,
                event_type=event.event_type,
                aggregate_id=event.aggregate_id,
                mode=mode,
                status=status,
                previous_version=plan.version,
                runtime_seconds=perf_counter() - started,
                before=before,
                **kwargs,
            )

        if event.aggregate_version <= watermark:
            return (
                staged,
                head,
                plan,
                outcome(
                    PlanningStatus.IGNORED,
                    new_version=plan.version,
                    after=before,
                    explanation="event_version_already_superseded",
                ),
                set(),
            )
        if isinstance(event, DonationReceived) and event.aggregate_version > watermark + 1:
            return (
                staged,
                head,
                plan,
                outcome(
                    PlanningStatus.DEFERRED,
                    new_version=plan.version,
                    after=before,
                    explanation="waiting_for_earlier_donation_delta",
                ),
                set(),
            )

        updated, impact = apply_event(event, head, staged, self.scenario)
        after_inputs, _ = snapshot_inputs(
            staged, self.scenario, updated, self.routing_config.shift_seconds, self.external
        )
        roads = self.external.roads
        selection = select_routes(
            staged,
            updated,
            plan,
            impact,
            full=mode is Mode.FULL,
            unreachable=roads.unreachable if roads else frozenset(),
        )
        target = set(selection.demands)
        if impact.leg:
            target.update(
                row.request.id
                for row in after_inputs.demands
                if row.request.shelter_id in impact.leg
            )
        if mode is Mode.FULL:
            target.update(row.request.id for row in after_inputs.demands)
        if impact.resource:
            target.update(
                row.request.id
                for row in after_inputs.demands
                if row.request.resource_id == impact.resource
            )
        affected = tuple(
            sorted(selection.unsafe | {item.route.vehicle_id for item in selection.mutable})
        )
        explanatory = {
            "affected_vehicles": affected,
            "affected_demands": tuple(sorted(target)),
            "recovery": selection.recovery,
        }
        fallback_after = measure(staged, after_inputs, plan, set(selection.unsafe))
        candidate_measure = None
        atomic_actions = None
        retained = False
        if mode is not Mode.STATIC:
            try:
                candidate = staged.fork()
                replacement, released, reserved, alloc_status, route_status, inputs, pending = (
                    self._solve(candidate, updated, plan, selection, target, event)
                )
                disabled = {item.route.vehicle_id for item in selection.frozen} & selection.unsafe
                validate_replacement(replacement, selection.frozen, candidate, disabled)
                after = measure(candidate, inputs, replacement, disabled)
                # Reserve space for the head, immutable plan and event audit, all
                # added by process() to the same transaction.
                atomic_actions = len(candidate.actions(selection.guards)) + 3
                if atomic_actions > MAX_ACTIONS:
                    raise PlanningFailure(
                        "replacement exceeds the single atomic transaction action limit",
                        allocation_status=alloc_status,
                        routing_status=route_status,
                        candidate=after,
                        atomic_actions=atomic_actions,
                    )
                churn = _assignment_changes(plan, replacement)
                if after.weighted_unmet > fallback_after.weighted_unmet or (
                    after.weighted_unmet == fallback_after.weighted_unmet
                    and not selection.unsafe
                    and (churn or after.travel_metres >= fallback_after.travel_metres)
                ):
                    raise PlanningFailure(
                        "retained_existing_assignments_to_protect_coverage_or_stability",
                        allocation_status=alloc_status,
                        routing_status=route_status,
                        candidate=after,
                        atomic_actions=atomic_actions,
                        retained=True,
                    )
                changed = _changed_vehicles(plan, replacement)
                status = _status(disabled, selection.recovery)
                updated = updated.model_copy(
                    update={
                        "plan_version": replacement.version,
                        "status": status,
                        "disabled_vehicles": tuple(sorted(disabled)),
                        "recovery": selection.recovery,
                        "as_of": inputs.as_of,
                        "pending_quantity": pending,
                    }
                )
                return (
                    candidate,
                    updated,
                    replacement,
                    outcome(
                        status,
                        **explanatory,
                        new_version=replacement.version,
                        after=after,
                        preserved_commitments=_bookings(selection.frozen, candidate),
                        changed_vehicles=changed,
                        assignment_changes=churn,
                        released=(*impact.released, *released),
                        reserved=reserved,
                        allocation_status=alloc_status,
                        routing_status=route_status,
                        atomic_actions=atomic_actions,
                        explanation="validated_remaining_work_published_atomically",
                    ),
                    selection.guards,
                )
            except DomainError as error:
                failure = str(error)
                alloc_status = getattr(error, "allocation_status", None)
                route_status = getattr(error, "routing_status", None)
                candidate_measure = getattr(error, "candidate", None)
                atomic_actions = getattr(error, "atomic_actions", None)
                retained = getattr(error, "retained", False)
        else:
            failure = "static_baseline_kept_previous_assignments"
            alloc_status = route_status = None

        disabled = set(selection.unsafe)
        status = _status(
            disabled, selection.recovery, failed=mode is not Mode.STATIC and not retained
        )
        updated = updated.model_copy(
            update={
                "status": status,
                "disabled_vehicles": tuple(sorted(disabled)),
                "recovery": selection.recovery,
            }
        )
        return (
            staged,
            updated,
            plan,
            outcome(
                status,
                **explanatory,
                new_version=plan.version,
                after=fallback_after,
                candidate=candidate_measure,
                atomic_actions=atomic_actions,
                preserved_commitments=_bookings(plan.routes, staged),
                released=impact.released,
                allocation_status=alloc_status,
                routing_status=route_status,
                explanation=failure,
            ),
            selection.guards,
        )

    def _solve(self, staged, head, plan, selection, target, event):
        inventory = InventoryService(staged)
        released = []
        for route in selection.mutable:
            for booking in route.bookings:
                batch = inventory.batch(booking.batch_id)
                if batch.status is BatchStatus.RESERVED:
                    kind = (
                        TransitionKind.EXPIRE
                        if batch.expires_at <= head.as_of
                        else TransitionKind.CANCEL
                    )
                    inventory.execute(
                        Transition(
                            operation_id=_identity(
                                "release", self.plan_id, event.event_id, batch.id
                            ),
                            batch_id=batch.id,
                            expected_batch_version=batch.version,
                            at=head.as_of,
                            kind=kind,
                        )
                    )
                    released.append(booking.allocation)
        pending = head.pending_quantity.copy()
        for demand_id in sorted(target & pending.keys()):
            demand = inventory.demand(demand_id)
            if pending[demand_id] < demand.requested_quantity - demand.outstanding_quantity:
                raise PlanningFailure("demand revision conflicts with a protected commitment")
            updated = demand.revise_quantity(
                pending.pop(demand_id),
                expected_version=demand.version,
                at=max(head.as_of, demand.updated_at),
            )
            key = f"demand#{demand_id}"
            staged.dirty[key] = record(key, updated, updated.version)
        inputs, stock = snapshot_inputs(
            staged, self.scenario, head, self.routing_config.shift_seconds, self.external
        )
        closed = {(leg.origin, leg.destination) for leg in head.legs.values() if leg.closed}
        roads = self.external.roads
        if roads:
            closed.update(roads.unreachable)
        problem = allocation_problem(inputs, stock, target, closed)
        inputs = replace(inputs, as_of=problem.as_of)
        allocated = optimize(problem, self.allocation_config)
        if allocated.plan is None or allocated.status in {Status.INFEASIBLE, Status.MODEL_INVALID}:
            raise PlanningFailure(
                "allocation solver produced no usable incumbent", allocation_status=allocated.status
            )
        preferred: dict[str, set[str]] = {}
        for route in selection.mutable:
            for entry in route.bookings:
                preferred.setdefault(entry.allocation.demand_id, set()).add(
                    route.route.volunteer_id
                )
        routing = RoutingProblem.build_operational(
            inputs,
            problem,
            allocated.plan.allocations,
            self.routing_config,
            excluded_vehicles=frozenset(item.route.vehicle_id for item in selection.frozen),
            preferred_crews={
                demand: frozenset(volunteers) for demand, volunteers in preferred.items()
            },
        )
        routed = solve_routing(routing)
        if routed.status not in {RoutingStatus.FEASIBLE, RoutingStatus.OPTIMAL}:
            raise PlanningFailure(
                "routing solver did not complete a usable replacement",
                allocation_status=allocated.status,
                routing_status=routed.status,
            )
        validate_routes(routing, routed)
        routes = _book_routes(
            staged,
            self.plan_id,
            event.event_id,
            inputs.as_of,
            routed.routes,
            allocated.plan.allocations,
        )
        routes = tuple(
            entry.model_copy(update={"basis": self._route_basis(entry, head)}) for entry in routes
        )
        replacement = PublishedPlan(
            version=plan.version + 1,
            routes=tuple(
                sorted((*selection.frozen, *routes), key=lambda item: item.route.vehicle_id)
            ),
            weather=self.external.weather,
            weather_rule=self.external.rule if self.external.weather else None,
        )
        reserved = tuple(entry.allocation for route in routes for entry in route.bookings)
        return (
            replacement,
            tuple(released),
            reserved,
            allocated.status,
            routed.status,
            inputs,
            pending,
        )

    def _route_basis(self, entry, head):
        legs = {
            (a.site_id, b.site_id)
            for a, b in zip(entry.route.stops, entry.route.stops[1:], strict=False)
        }
        if any((leg.origin, leg.destination) in legs for leg in head.legs.values()):
            return RouteBasis(method="mixed_matrix")
        if self.external.roads is None:
            return RouteBasis()
        return RouteBasis(method="osrm", road=self.external.roads.provenance)


def _book_routes(staged, plan_id, event_id, as_of, routes, source):
    inventory = InventoryService(staged)
    allocations = {item.id: item for item in source}
    outputs = []
    for route in routes:
        bookings = {}
        for stop in route.stops:
            if stop.kind is not StopKind.PICKUP:
                continue
            allocation = Allocation.model_validate(
                {
                    **allocations[stop.allocation_id].model_dump(),
                    "quantity": stop.quantity,
                    "id": _identity("replan", plan_id, event_id, stop.lot_id),
                    "created_at": as_of,
                }
            )
            batch_id = _identity("batch", allocation.id)
            inventory.execute(
                Reserve(
                    operation_id=_identity("book", allocation.id),
                    batch_id=batch_id,
                    at=as_of,
                    expires_at=stop.departure_at + timedelta(minutes=15),
                    lines=(ReservationLine(allocation=allocation),),
                )
            )
            bookings[stop.lot_id] = Booking(allocation=allocation, batch_id=batch_id)
        stops = tuple(
            stop.model_copy(
                update={
                    "lot_id": bookings[stop.lot_id].allocation.id,
                    "allocation_id": bookings[stop.lot_id].allocation.id,
                }
            )
            if stop.lot_id
            else stop
            for stop in route.stops
        )
        outputs.append(
            BookedRoute(
                route=route.model_copy(update={"stops": stops}), bookings=tuple(bookings.values())
            )
        )
    return tuple(outputs)


def _status(disabled, recovery, *, failed=False):
    if recovery:
        return PlanningStatus.RECOVERY_REQUIRED
    return PlanningStatus.DEGRADED if disabled or failed else PlanningStatus.ACTIVE


def _bookings(routes, repository):
    inventory = InventoryService(repository)
    return tuple(
        sorted(
            booking.batch_id
            for route in routes
            for booking in route.bookings
            if inventory.batch(booking.batch_id).status
            not in {BatchStatus.CANCELLED, BatchStatus.EXPIRED}
        )
    )


def _changed_vehicles(before, after):
    old = {item.route.vehicle_id: item for item in before.routes}
    new = {item.route.vehicle_id: item for item in after.routes}
    return tuple(sorted(key for key in old.keys() | new.keys() if old.get(key) != new.get(key)))


def _assignment_changes(before, after) -> int:
    old = assignment_counts(before.routes)
    new = assignment_counts(after.routes)
    removed: Counter[str] = Counter()
    added: Counter[str] = Counter()
    for key, count in (old - new).items():
        removed[key[0]] += count
    for key, count in (new - old).items():
        added[key[0]] += count
    return sum(max(removed[key], added[key]) for key in removed.keys() | added.keys())
