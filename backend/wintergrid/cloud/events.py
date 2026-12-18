"""Publish operation IDs and dispatch indexed recovery candidates."""

import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated

from botocore.exceptions import BotoCoreError, ClientError
from pydantic import Field, ValidationError

from wintergrid.api.application import DispatchError, Missing
from wintergrid.domain.common import Id, Snapshot

SOURCE = "wintergrid.operations"
DETAIL_TYPE = "OptimizationRequested"


class OptimizationRequest(Snapshot):
    schema_version: Annotated[int, Field(strict=True, ge=1, le=1)]
    operation_id: Id


class Publisher:
    def __init__(self, client, bus: str):
        self.client = client
        self.bus = bus

    def __call__(self, operation_id: str):
        self.publish((operation_id,))

    def publish(self, operations: tuple[str, ...]):
        if not operations:
            return
        entries = [
            {
                "Source": SOURCE,
                "DetailType": DETAIL_TYPE,
                "EventBusName": self.bus,
                "Detail": json.dumps({"operation_id": operation, "schema_version": 1}),
            }
            for operation in operations
        ]
        try:
            response = self.client.put_events(Entries=entries)
        except (BotoCoreError, ClientError) as exc:
            raise DispatchError("EventBridge dispatch unavailable") from exc
        if response.get("FailedEntryCount", 0):
            raise DispatchError("EventBridge did not accept every operation")


def process_event(application, event):
    if not isinstance(event, dict) or (event.get("source"), event.get("detail-type")) != (
        SOURCE,
        DETAIL_TYPE,
    ):
        raise ValueError("unexpected optimization event")
    try:
        operation_id = OptimizationRequest.model_validate(event.get("detail")).operation_id
    except ValidationError:
        raise ValueError("invalid optimization event detail") from None
    try:
        return application.run(operation_id).model_dump(mode="json")
    except Missing:
        return {"operation_id": operation_id, "status": "missing"}


def recover_due(repository, publish: Callable, *, now=None):
    cutoff = int((now or datetime.now(UTC)).timestamp())
    operations = repository.due_operations(cutoff, 10)
    publish(operations)
    return {"dispatched": len(operations)}
