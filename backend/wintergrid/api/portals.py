"""Portal projections and atomic, entity-scoped commands."""

from datetime import timedelta
from hashlib import sha256

from wintergrid.domain.common import DomainError, StaleVersionError
from wintergrid.domain.delivery import Delivery, DeliveryStatus
from wintergrid.domain.events import VolunteerCancelled, VolunteerCancelledPayload
from wintergrid.domain.resources import ResourceDemand
from wintergrid.inventory import InventoryService
from wintergrid.inventory.models import BatchStatus
from wintergrid.inventory.repository import WriteConflict
from wintergrid.inventory.service import OperationConflict
from wintergrid.replanning.events import apply_event
from wintergrid.replanning.models import PlanningStatus, RequestOpened, VolunteerUnavailable
from wintergrid.replanning.store import StagedRepository, record
from wintergrid.scenarios.schema import PrioritizedDemand

from .application import Application, Missing
from .map_view import map_route, operations_map
from .portal_schemas import (
    DeliveryRecord,
    DemandRequest,
    DemandRevision,
    PortalActivity,
    PortalOperation,
    PortalOversight,
    PortalReceipt,
    ReadyForWork,
    ReceiptConfirmation,
    ShelterPortal,
    ShortageReport,
    VolunteerAssignment,
    VolunteerDisruption,
    VolunteerJob,
    VolunteerPortal,
)
from .schemas import Disruption, Job

HISTORY_PAGE = 10


def _entity(items, subject):
    entity = next((item for item in items if item.id == subject), None)
    if entity is None:
        raise Missing
    return entity


def _activity(repo, prefix="portal#", limit=40):
    return tuple(
        sorted(
            (PortalReceipt.model_validate_json(row.payload).activity for row in repo.scan(prefix)),
            key=lambda item: (item.at, item.operation_id, item.subject_id),
            reverse=True,
        )[:limit]
    )


def _draft_fingerprint(target, command):
    return sha256(f"{target}/{command.model_dump_json()}".encode()).hexdigest()


def _read_replay(row, fingerprint):
    if row is None:
        return None
    receipt = PortalReceipt.model_validate_json(row.payload)
    if receipt.fingerprint != fingerprint:
        raise OperationConflict("operation ID is bound to a different portal command")
    return receipt.activity


def _availability_stream(subject):
    return f"volunteer/{subject}"


class Portals:
    def __init__(self, app: Application):
        self.app = app

    def shelter(self, subject):
        scenario = self.app.scenario()
        shelter = _entity(scenario.shelters, subject)
        projection = operations_map(self.app, local=False)
        stage = StagedRepository(self.app.repo)
        inventory = InventoryService(stage)
        demands = tuple(item for item in projection.demands if item.shelter_id == subject)
        stage.read(tuple(f"demand#{item.id}" for item in demands))
        allocation_ids = {
            allocation_id
            for item in demands
            for demand in (inventory.demand(item.id),)
            for allocation_id in (
                *(allocation.id for allocation in demand.allocations),
                *demand.released_allocation_ids,
            )
        }
        delivery_rows = stage.read(tuple(f"delivery#{key}" for key in sorted(allocation_ids)))
        receipts = stage.read(tuple(f"portal-confirm#{key}" for key in sorted(allocation_ids)))
        expected = {
            stop.allocation_id: (stop.service_start_at, entry.disabled)
            for entry in projection.routes
            for stop in entry.route.stops
            if stop.kind == "delivery"
        }
        batches = {
            entry.allocation.id: entry.batch_id
            for route in projection.routes
            for entry in route.commitments
        }
        deliveries = []
        for row in delivery_rows.values():
            delivery = Delivery.model_validate_json(row.payload)
            allocation = delivery.allocation
            if allocation.shelter_id != subject:
                continue
            receipt = receipts.get(f"portal-confirm#{allocation.id}")
            confirmation = PortalActivity.model_validate_json(receipt.payload) if receipt else None
            arrival, disabled = expected.get(allocation.id, (None, False))
            deliveries.append(
                DeliveryRecord(
                    id=allocation.id,
                    batch_id=batches.get(allocation.id),
                    request_id=allocation.demand_id,
                    resource_id=allocation.resource_id,
                    quantity=allocation.quantity,
                    status=delivery.status,
                    version=delivery.version,
                    expected_at=arrival,
                    completed_at=delivery.completed_at,
                    received_quantity=confirmation.quantity if confirmation else None,
                    receipt_recorded_at=confirmation.at if confirmation else None,
                    route_disabled=disabled,
                )
            )
        return ShelterPortal(
            shelter=shelter,
            resources=scenario.resources,
            demands=demands,
            deliveries=tuple(deliveries),
            activity=_activity(self.app.repo, f"portal#shelter#{subject}#"),
        )

    def volunteer(self, subject, *, local, before_version=None):
        scenario = self.app.scenario()
        _entity(scenario.volunteers, subject)
        projection = operations_map(self.app, local=local)
        planner = self.app.planner_for(scenario)
        current = tuple(item for item in projection.routes if item.route.volunteer_id == subject)
        recovery = tuple(item for item in projection.recovery if item.volunteer_id == subject)
        version = projection.plan.version
        start = min(before_version - 1, version - 1) if before_version else version - 1
        stop = max(0, start - HISTORY_PAGE)
        history = [
            VolunteerAssignment(
                plan_version=number,
                route=map_route(
                    entry,
                    self.app.inventory,
                    disabled=False,
                ),
            )
            for number in range(start, stop, -1)
            for entry in planner.plan_version(number).routes
            if entry.route.volunteer_id == subject
        ]
        visible_sites = {stop.site_id for item in current for stop in item.route.stops}
        visible_sites.update(
            stop.site_id for assignment in history for stop in assignment.route.route.stops
        )
        return VolunteerPortal(
            volunteer=_entity(projection.volunteers, subject),
            operational_time=projection.operational_time,
            availability_version=projection.event_versions.get(_availability_stream(subject), 0)
            + 1,
            plan_version=version,
            local_execution=local,
            current=current,
            history=tuple(history),
            next_before_version=stop + 1 if stop else None,
            recovery=recovery,
            warehouses=tuple(site for site in scenario.centers if site.id in visible_sites),
            shelters=tuple(site for site in scenario.shelters if site.id in visible_sites),
        )

    def oversight(self):
        view = operations_map(self.app, local=False)
        activity = _activity(self.app.repo)
        reports = tuple(
            item for item in activity if item.kind in {"shortage_reported", "receipt_shortage"}
        )
        jobs = (
            Job.model_validate_json(row.payload) for row in self.app.repo.scan("api-operation#")
        )
        volunteer_jobs = tuple(
            VolunteerJob(
                operation_id=job.view.operation_id,
                status=job.view.status,
                error_code=job.view.error_code,
                volunteer_id=job.volunteer_owner,
            )
            for job in jobs
            if job.volunteer_owner is not None
        )
        custody = tuple(
            sorted(
                (row for row in self.app.inventory.audit() if row.kind in {"collect", "deliver"}),
                key=lambda row: (row.recorded_at, row.inventory_id),
                reverse=True,
            )[:20]
        )
        return PortalOversight(
            shelters=view.shelters,
            resources=view.resources,
            demands=view.demands,
            volunteers=view.volunteers,
            routes=view.routes,
            recovery=view.recovery,
            reports=reports,
            activity=activity,
            volunteer_jobs=volunteer_jobs,
            custody_log=custody,
        )

    def mutate(self, role, subject, command, target=""):
        key = f"portal#{role}#{subject}#{command.operation_id}"
        fingerprint = _draft_fingerprint(target, command)
        staged = StagedRepository(self.app.repo)
        prior = _read_replay(staged.get(key), fingerprint)
        if prior is not None:
            return prior
        scenario = self.app.scenario()
        planner = self.app.planner_for(scenario)
        head, plan = planner.snapshot(staged)
        inventory = InventoryService(staged)
        guards = {planner.head_key}

        def activity(kind, entity, **values):
            return PortalActivity(
                operation_id=command.operation_id,
                kind=kind,
                entity_id=entity,
                subject_id=subject,
                at=self.app.clock(),
                **values,
            )

        if role == "volunteer" and isinstance(command, ReadyForWork):
            _entity(scenario.volunteers, subject)
            stream = _availability_stream(subject)
            if command.expected_version != head.cursors.get(stream, 0) + 1:
                raise StaleVersionError("availability changed")
            batches = tuple(
                booking.batch_id
                for entry in plan.routes
                if entry.route.volunteer_id == subject
                for booking in entry.bookings
            )
            guards.update(f"batch#{batch}" for batch in batches)
            staged.read(tuple(sorted(guards)))
            if any(inventory.batch(batch).status is BatchStatus.IN_TRANSIT for batch in batches):
                raise DomainError("finish protected cargo handoff before reopening availability")
            remaining = tuple(item for item in head.recovery if item.volunteer_id != subject)
            status = head.status
            if status is PlanningStatus.RECOVERY_REQUIRED and not remaining:
                status = (
                    PlanningStatus.DEGRADED if head.disabled_vehicles else PlanningStatus.ACTIVE
                )
            updated = head.model_copy(
                update={
                    "available": tuple(sorted({*head.available, subject})),
                    "unavailable": tuple(item for item in head.unavailable if item != subject),
                    "cursors": {**head.cursors, stream: command.expected_version},
                    "recovery": remaining,
                    "status": status,
                }
            )
            self._stage_head(staged, planner.head_key, head, updated)
            result = activity("volunteer_available", subject)
        elif role == "shelter":
            _entity(scenario.shelters, subject)
            result = self._shelter_command(
                subject,
                target,
                command,
                activity,
                staged,
                inventory,
                scenario,
                planner,
                head,
                guards,
            )
        else:
            raise Missing
        staged.dirty[key] = record(key, PortalReceipt(fingerprint=fingerprint, activity=result))
        try:
            self.app.repo.commit(staged.actions(guards))
        except WriteConflict:
            replay = _read_replay(self.app.repo.get(key), fingerprint)
            if replay is not None:
                return replay
            raise
        return result

    def _stage_head(self, stage, key, old, new):
        revision = old.revision + 1
        stage.dirty[key] = record(key, new.model_copy(update={"revision": revision}), revision)

    def _shelter_command(
        self, subject, target, command, activity, stage, inventory, scenario, planner, head, guards
    ):
        if isinstance(command, DemandRequest):
            _entity(scenario.resources, command.resource_id)
            request_id = "portal-" + _draft_fingerprint(subject, command)[:40]
            request = ResourceDemand(
                id=request_id,
                shelter_id=subject,
                resource_id=command.resource_id,
                requested_quantity=command.quantity,
                created_at=head.as_of,
                updated_at=head.as_of,
            )
            opened = RequestOpened(
                event_id=command.operation_id,
                schema_version=1,
                correlation_id=command.operation_id,
                aggregate_id=request.id,
                aggregate_version=1,
                timestamp=head.as_of,
                payload=PrioritizedDemand(
                    request=request,
                    urgency=command.urgency,
                    delivery_deadline=head.as_of + timedelta(hours=command.deadline_hours),
                ),
            )
            updated, _ = apply_event(opened, head, stage, scenario)
            self._stage_head(stage, planner.head_key, head, updated)
            return activity(
                "request_submitted", request.id, quantity=command.quantity, urgency=command.urgency
            )

        if isinstance(command, ReceiptConfirmation):
            key = f"delivery#{target}"
            row = stage.get(key)
            if row is None:
                raise Missing
            delivery = Delivery.model_validate_json(row.payload)
            if delivery.allocation.shelter_id != subject:
                raise Missing
            delivery.require_version(command.expected_version)
            if delivery.status is not DeliveryStatus.COMPLETED:
                raise DomainError("receipt requires a completed delivery")
            if command.received_quantity > delivery.allocation.quantity:
                raise DomainError("receipt quantity exceeds the delivered allocation")
            confirmation_key = f"portal-confirm#{target}"
            if stage.get(confirmation_key):
                raise DomainError("receipt has already been confirmed")
            kind = (
                "receipt_confirmed"
                if command.received_quantity == delivery.allocation.quantity
                else "receipt_shortage"
            )
            result = activity(kind, target, quantity=command.received_quantity, note=command.note)
            stage.dirty[confirmation_key] = record(confirmation_key, result)
            guards.add(key)
            return result

        key = f"demand#{target}"
        if stage.get(key) is None:
            raise Missing
        demand = inventory.demand(target)
        if demand.shelter_id != subject:
            raise Missing
        if isinstance(command, DemandRevision):
            revised = demand.revise_quantity(
                command.quantity,
                expected_version=command.expected_version,
                at=max(head.as_of, demand.updated_at),
            )
            stage.dirty[key] = record(key, revised, revised.version)
            streams = (f"demand/{target}", f"demand.urgency.changed/{target}")
            updated = head.model_copy(
                update={
                    "urgency": {**head.urgency, target: command.urgency},
                    "pending_quantity": {
                        key: value for key, value in head.pending_quantity.items() if key != target
                    },
                    "cursors": {
                        **head.cursors,
                        **{stream: head.cursors.get(stream, 0) + 1 for stream in streams},
                    },
                }
            )
            self._stage_head(stage, planner.head_key, head, updated)
            return activity(
                "request_updated", target, quantity=command.quantity, urgency=command.urgency
            )
        if isinstance(command, ShortageReport):
            demand.require_version(command.expected_version)
            if command.quantity > demand.requested_quantity:
                raise DomainError("shortage exceeds the requested quantity")
            guards.add(key)
            return activity(
                "shortage_reported", target, quantity=command.quantity, note=command.note
            )
        raise Missing

    def volunteer_disruption(self, subject, command: VolunteerDisruption, correlation):
        fingerprint = _draft_fingerprint(subject, command)
        try:
            _, previous = self.app.operation(command.operation_id)
        except Missing:
            pass
        else:
            if previous.volunteer_owner != subject:
                raise Missing
            if previous.fingerprint != fingerprint:
                raise OperationConflict("operation ID is bound to a different disruption")
            return previous.view
        scenario = self.app.scenario()
        _entity(scenario.volunteers, subject)
        head, plan = self.app.planner_for(scenario).snapshot()
        version = head.cursors.get(_availability_stream(subject), 0) + 1
        if (
            command.expected_plan_version != head.plan_version
            or command.expected_version != version
        ):
            raise StaleVersionError("plan or volunteer availability changed")
        fields = dict(
            event_id=command.operation_id,
            schema_version=1,
            aggregate_id=subject,
            aggregate_version=version,
            timestamp=head.as_of,
            correlation_id=correlation,
        )
        if command.allocation_id is None:
            event = VolunteerUnavailable(**fields, payload="unavailable")
        else:
            booking = next(
                (
                    booking
                    for entry in plan.routes
                    if entry.route.volunteer_id == subject
                    for booking in entry.bookings
                    if booking.allocation.id == command.allocation_id
                ),
                None,
            )
            if booking is None:
                raise Missing
            if self.app.inventory.batch(booking.batch_id).status not in {
                BatchStatus.RESERVED,
                BatchStatus.IN_TRANSIT,
            }:
                raise DomainError("only active assignments can be disrupted")
            event = VolunteerCancelled(
                **fields,
                payload=VolunteerCancelledPayload(
                    delivery_id=self.app.inventory.delivery(command.allocation_id).id,
                    reason=command.reason,
                ),
            )
        return self.app.submit(
            Disruption(
                operation_id=command.operation_id,
                expected_plan_version=head.plan_version,
                event=event,
            ),
            correlation,
            volunteer_owner=subject,
            request_fingerprint=fingerprint,
        )

    def volunteer_operation(self, subject, operation, *, execute=False):
        _, job = self.app.operation(operation)
        if job.volunteer_owner != subject:
            raise Missing
        view = self.app.run(operation) if execute else job.view
        return PortalOperation.model_validate(view, from_attributes=True)
