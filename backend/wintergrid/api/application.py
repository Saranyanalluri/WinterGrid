"""API application services using the P5 repository and P6 planner."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from logging import getLogger

from wintergrid.allocation import SolverConfig
from wintergrid.domain.common import DomainError, StaleVersionError
from wintergrid.domain.inventory import Inventory, InventoryBalance
from wintergrid.inventory import InventoryService
from wintergrid.inventory.models import TransitionKind
from wintergrid.inventory.repository import Repository, Write, WriteConflict
from wintergrid.inventory.service import OperationConflict
from wintergrid.providers.service import Providers
from wintergrid.replanning import ReplanningService
from wintergrid.replanning.events import stream
from wintergrid.replanning.models import PlanningRequested, PlanningStatus
from wintergrid.replanning.planning import effective_volunteer
from wintergrid.replanning.store import StagedRepository, record
from wintergrid.routing import RoutingConfig
from wintergrid.scenarios import generate

from .schemas import Demo, DemoInfo, Job, JobStatus, Metrics, OperationView, Stock

LOGGER = getLogger(__name__)


def _job_record(key, job, version, due=None):
    return replace(record(key, job, version), operation_due=int(due.timestamp()) if due else None)


def job_view(job, result):
    status = {
        PlanningStatus.ACTIVE: JobStatus.SUCCEEDED,
        PlanningStatus.IGNORED: JobStatus.IGNORED,
        PlanningStatus.DEGRADED: JobStatus.DEGRADED,
        PlanningStatus.RECOVERY_REQUIRED: JobStatus.RECOVERY_REQUIRED,
        PlanningStatus.DEFERRED: JobStatus.DEFERRED,
    }[result.status]
    if isinstance(job.event, PlanningRequested) and result.new_version == result.previous_version:
        status = JobStatus.FAILED
    return OperationView(operation_id=job.view.operation_id, status=status, result=result)


class Missing(LookupError):
    """The requested public resource is absent."""


class Forbidden(PermissionError):
    """The principal cannot perform this command."""


class DispatchError(RuntimeError):
    """Optimization was persisted but its dispatch could not be confirmed."""


class Application:
    def __init__(
        self,
        repo: Repository,
        allocation_seconds: float,
        routing_seconds: float,
        *,
        max_attempts: int = 5,
        clock=lambda: datetime.now(UTC),
        providers: Providers | None = None,
    ):
        self.repo = repo
        self.inventory = InventoryService(repo)
        self.allocation = SolverConfig(time_limit_seconds=allocation_seconds)
        self.routing = RoutingConfig(time_limit_seconds=routing_seconds)
        self.max_attempts = max_attempts
        self.clock = clock
        self.providers = providers or Providers.from_env(repo, clock)

    def demo(self):
        row = self.repo.get("api-demo")
        if row is None:
            raise Missing
        return DemoInfo.model_validate_json(row.payload)

    def scenario(self):
        fixture = self.demo()
        return generate(fixture.preset, fixture.seed)

    def planner_for(self, scenario):
        return ReplanningService(
            self.repo,
            scenario,
            "operations",
            allocation_config=self.allocation,
            routing_config=self.routing,
            external=self.providers.inputs(scenario),
        )

    def planner(self):
        return self.planner_for(self.scenario())

    def volunteers(self):
        scenario = self.scenario()
        head, _ = self.planner_for(scenario).snapshot()
        return tuple(effective_volunteer(item, head) for item in scenario.volunteers)

    def transition(self, command, principal):
        planner = self.planner()
        staged = StagedRepository(self.repo)
        head, plan = planner.snapshot(staged)
        route = next(
            (
                item.route
                for item in plan.routes
                if any(booking.batch_id == command.batch_id for booking in item.bookings)
            ),
            None,
        )
        if principal.role != "coordinator":
            if command.kind is TransitionKind.CANCEL:
                raise Forbidden
            if (
                route is None
                or principal.role != "volunteer"
                or route.volunteer_id != principal.subject
            ):
                raise Missing
        if route is not None:
            if (
                command.kind is TransitionKind.COLLECT
                and route.vehicle_id in head.disabled_vehicles
            ):
                raise DomainError("collection is disabled on this route")
            if command.kind is TransitionKind.CANCEL:
                raise DomainError("cancel a booked reservation through a disruption event")
        if staged.get(f"batch#{command.batch_id}") is None:
            raise Missing
        receipt = InventoryService(staged).execute(command)
        actions = staged.actions({planner.head_key}) if staged.dirty else ()
        if actions:
            self.repo.commit(actions)
        return receipt

    def initialize(self, command: Demo):
        info = DemoInfo(**command.model_dump())
        initial = record("api-demo-claim", info)
        try:
            self.repo.commit((Write(initial, None),))
        except WriteConflict:
            if self.repo.get(initial.key) != initial:
                raise OperationConflict("a different demo is already registered") from None
        scenario = generate(command.preset, command.seed)
        if self.repo.get("api-demo") is None:
            for write in self.inventory.initial_records(
                resources=scenario.resources,
                inventories=scenario.inventory,
                demands=tuple(item.request for item in scenario.demands),
            ):
                if self.repo.get("api-demo") is not None:
                    return info
                if self.repo.get(write.record.key) is None:
                    try:
                        self.repo.commit((write,))
                    except WriteConflict:
                        if self.repo.get(write.record.key) is None:
                            raise
            planner = self.planner_for(scenario)
            try:
                planner.initialize()
            except WriteConflict:
                planner.snapshot()
            try:
                self.repo.commit((Write(record("api-demo", info), None),))
            except WriteConflict:
                if self.demo() != info:
                    raise
        return info

    def operation(self, operation_id):
        row = self.repo.get(f"api-operation#{operation_id}")
        if row is None:
            raise Missing
        return row, Job.model_validate_json(row.payload)

    def submit(self, request, correlation, *, volunteer_owner=None, request_fingerprint=None):
        key = f"api-operation#{request.operation_id}"
        fingerprint = request_fingerprint or sha256(request.model_dump_json().encode()).hexdigest()
        row = self.repo.get(key)
        if row is None:
            planner = self.planner()
            head, _ = planner.snapshot()
            event = getattr(request, "event", None)
            if event is None:
                if head.plan_version != 1:
                    raise StaleVersionError("initial plan already exists")
                event = PlanningRequested(
                    event_id="initial-" + sha256(request.operation_id.encode()).hexdigest()[:40],
                    aggregate_id=planner.plan_id,
                    aggregate_version=1,
                    schema_version=1,
                    timestamp=head.as_of,
                    correlation_id=correlation,
                    payload=request.demand_ids,
                )
                # A failed planning attempt can consume an event version without
                # publishing a new plan. Read the stream cursor independently.
                event = event.model_copy(
                    update={"aggregate_version": head.cursors.get(stream(event), 0) + 1}
                )
            if isinstance(event, PlanningRequested) and hasattr(request, "event"):
                raise DomainError("use the initial plan endpoint")
            if head.plan_version != request.expected_plan_version:
                raise StaleVersionError("plan version changed")
            job = Job(
                view=OperationView(operation_id=request.operation_id, status=JobStatus.PENDING),
                event=event,
                expected_plan_version=request.expected_plan_version,
                fingerprint=fingerprint,
                volunteer_owner=volunteer_owner,
            )
            try:
                self.repo.commit((Write(_job_record(key, job, 1, self.clock()), None),))
                return job.view
            except WriteConflict:
                pass
        _, job = self.operation(request.operation_id)
        if job.volunteer_owner != volunteer_owner:
            raise Missing
        if job.fingerprint != fingerprint:
            raise OperationConflict("operation payload mismatch")
        return job.view

    def run(self, operation_id):
        row, job = self.operation(operation_id)
        now = self.clock()
        if job.view.status not in {JobStatus.PENDING, JobStatus.RUNNING, JobStatus.DEFERRED}:
            return job.view
        if job.lease_until and job.lease_until > now:
            return job.view
        if (
            job.view.status is JobStatus.DEFERRED
            and row.operation_due is not None
            and row.operation_due > now.timestamp()
        ):
            return job.view
        if job.attempts >= self.max_attempts:
            try:
                result = self.planner().event_result(job.event)
            except OperationConflict:
                return self._finish(
                    row,
                    job,
                    OperationView(
                        operation_id=operation_id, status=JobStatus.FAILED, error_code="rejected"
                    ),
                )
            if result is not None and result.status is not PlanningStatus.DEFERRED:
                return self._finish(row, job, job_view(job, result))
            outcome = OperationView(
                operation_id=operation_id, status=JobStatus.FAILED, error_code="retry_exhausted"
            )
            final = self._finish(row, job, outcome)
            if final.error_code == "retry_exhausted":
                LOGGER.error("operation_exhausted")
            return final
        lease = job.model_copy(
            update={
                "lease_until": now + timedelta(minutes=5),
                "view": job.view.model_copy(update={"status": JobStatus.RUNNING}),
                "attempts": job.attempts + 1,
            }
        )
        try:
            claimed = _job_record(row.key, lease, row.version + 1, lease.lease_until)
            self.repo.commit((Write(claimed, row.version),))
        except WriteConflict:
            return self.operation(operation_id)[1].view
        try:
            result = self.planner().process(
                job.event, expected_plan_version=job.expected_plan_version
            )
        except DomainError as exc:
            code = "stale_version" if isinstance(exc, StaleVersionError) else "rejected"
            view = OperationView(
                operation_id=operation_id, status=JobStatus.FAILED, error_code=code
            )
        else:
            view = job_view(job, result)
        return self._finish(claimed, lease, view)

    def _finish(self, row, job, view):
        due = self.clock() + timedelta(minutes=1) if view.status is JobStatus.DEFERRED else None
        done = job.model_copy(update={"view": view, "lease_until": None})
        try:
            self.repo.commit(
                (Write(_job_record(row.key, done, row.version + 1, due), row.version),)
            )
        except WriteConflict:
            return self.operation(view.operation_id)[1].view
        return view

    def stocks(self):
        return tuple(
            Stock(
                collection_center_id=item.collection_center_id,
                resource_id=item.resource_id,
                version=item.version,
                balance=item.balance,
                received_quantity=item.received_quantity,
            )
            for item in (
                Inventory.model_validate_json(row.payload)
                for row in sorted(self.repo.scan("stock#"), key=lambda row: row.key)
            )
        )

    def metrics(self, version):
        rows = self.stocks()
        buckets = {
            key: sum(getattr(row.balance, key) for row in rows)
            for key in InventoryBalance.model_fields
        }
        return Metrics(
            stock=InventoryBalance(**buckets),
            received_quantity=sum(row.received_quantity for row in rows),
            inventory_conserved=all(
                sum(row.balance.model_dump().values()) == row.received_quantity for row in rows
            ),
            plans=version,
        )
