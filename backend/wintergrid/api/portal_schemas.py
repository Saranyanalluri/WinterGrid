"""Public read models and scoped portal commands."""

from typing import Annotated, Literal

from pydantic import Field, model_validator

from wintergrid.domain.common import (
    Id,
    Label,
    PositiveQuantity,
    Quantity,
    Snapshot,
    UtcTimestamp,
    Version,
)
from wintergrid.domain.delivery import DeliveryStatus, Volunteer
from wintergrid.domain.resources import CollectionCenter, ResourceType, Shelter
from wintergrid.inventory.models import AuditEntry
from wintergrid.replanning.models import Recovery
from wintergrid.scenarios.schema import Urgency

from .schemas import JobStatus, MapDemand, MapRoute


class PortalCommand(Snapshot):
    operation_id: Id


class DemandRequest(PortalCommand):
    resource_id: Id
    quantity: PositiveQuantity
    urgency: Urgency
    deadline_hours: Annotated[int, Field(strict=True, ge=1, le=168)] = 24


class DemandRevision(PortalCommand):
    expected_version: Version
    quantity: Quantity
    urgency: Urgency


class ShortageReport(PortalCommand):
    expected_version: Version
    quantity: PositiveQuantity
    note: Label


class ReceiptConfirmation(PortalCommand):
    expected_version: Version
    received_quantity: Quantity
    note: Label | None = None


class ReadyForWork(PortalCommand):
    expected_version: Version


class VolunteerDisruption(ReadyForWork):
    expected_plan_version: Version
    allocation_id: Id | None = None
    reason: Label | None = None

    @model_validator(mode="after")
    def require_reason_for_assignment(self):
        if (self.allocation_id is None) != (self.reason is None):
            raise ValueError("select both an assignment and disruption reason")
        return self


class PortalActivity(Snapshot):
    operation_id: Id
    kind: Literal[
        "request_submitted",
        "request_updated",
        "shortage_reported",
        "receipt_confirmed",
        "receipt_shortage",
        "volunteer_available",
    ]
    at: UtcTimestamp
    subject_id: Id
    entity_id: Id
    quantity: Quantity | None = None
    note: Label | None = None
    urgency: Urgency | None = None


class PortalReceipt(Snapshot):
    fingerprint: str
    activity: PortalActivity


class DeliveryRecord(Snapshot):
    id: Id
    batch_id: Id | None = None
    request_id: Id
    resource_id: Id
    quantity: PositiveQuantity
    status: DeliveryStatus
    version: Version
    expected_at: UtcTimestamp | None = Field(
        default=None, description="Planned arrival on the scenario clock."
    )
    completed_at: UtcTimestamp | None = Field(
        default=None, description="Delivery confirmation on the scenario clock."
    )
    received_quantity: Quantity | None = None
    receipt_recorded_at: UtcTimestamp | None = Field(
        default=None, description="Server wall-clock time when the shelter receipt was recorded."
    )
    route_disabled: bool = False


class ShelterPortal(Snapshot):
    shelter: Shelter
    synthetic: Literal[True] = True
    resources: tuple[ResourceType, ...]
    demands: tuple[MapDemand, ...]
    deliveries: tuple[DeliveryRecord, ...]
    activity: tuple[PortalActivity, ...]


class VolunteerAssignment(Snapshot):
    plan_version: Version
    route: MapRoute


class VolunteerPortal(Snapshot):
    volunteer: Volunteer
    synthetic: Literal[True] = True
    operational_time: UtcTimestamp
    availability_version: Version
    plan_version: Version
    local_execution: bool
    warehouses: tuple[CollectionCenter, ...]
    shelters: tuple[Shelter, ...]
    current: tuple[MapRoute, ...]
    history: tuple[VolunteerAssignment, ...]
    next_before_version: Version | None = None
    recovery: tuple[Recovery, ...]


class PortalOperation(Snapshot):
    operation_id: Id
    status: JobStatus
    error_code: str | None = None


class VolunteerJob(PortalOperation):
    volunteer_id: Id


class PortalOversight(Snapshot):
    shelters: tuple[Shelter, ...]
    resources: tuple[ResourceType, ...]
    demands: tuple[MapDemand, ...]
    volunteers: tuple[Volunteer, ...]
    routes: tuple[MapRoute, ...]
    reports: tuple[PortalActivity, ...]
    activity: tuple[PortalActivity, ...]
    recovery: tuple[Recovery, ...]
    volunteer_jobs: tuple[VolunteerJob, ...]
    custody_log: tuple[AuditEntry, ...]
