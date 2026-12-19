import json
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from wintergrid.api.application import Application
from wintergrid.api.http import create_app
from wintergrid.api.schemas import (
    Dashboard,
    Error,
    Metrics,
    OperationsMap,
    OperationView,
    RouteView,
)
from wintergrid.inventory.dynamo import DynamoRepository
from wintergrid.inventory.repository import InMemoryRepository, StorageError, Write, action_key
from wintergrid.inventory.settings import DynamoSettings
from wintergrid.replanning.store import record
from wintergrid.scenarios import Preset, generate

BASE = "/api/v1"
COORDINATOR = "test-coordinator-token-" * 2
VOLUNTEER = "test-volunteer-token-" * 2
SHELTER = "test-shelter-token-" * 2


@pytest.fixture(params=["memory", pytest.param("local", marks=pytest.mark.dynamodb_local)])
def repository(request):
    if request.param == "memory":
        yield InMemoryRepository()
        return
    if os.getenv("WINTERGRID_RUN_DYNAMODB_TESTS") != "1":
        pytest.skip("set WINTERGRID_RUN_DYNAMODB_TESTS=1")
    settings = DynamoSettings.from_env()
    assert settings.mode == "local"
    repo = DynamoRepository(replace(settings, table=f"wintergrid-p7-{uuid4().hex}"))
    repo.initialize_local_table()
    try:
        yield repo
    finally:
        repo.client.delete_table(TableName=repo.table)


@pytest.fixture
def api(repository, monkeypatch):
    monkeypatch.setenv("WINTERGRID_DEMO_AUTH", "1")
    monkeypatch.setenv("WINTERGRID_CORS_ORIGINS", "http://localhost:5173")
    scenario = generate(Preset.SMALL, 42)
    monkeypatch.setenv(
        "WINTERGRID_DEMO_TOKENS",
        json.dumps(
            {
                COORDINATOR: {"role": "coordinator", "subject": "coordinator"},
                VOLUNTEER: {"role": "volunteer", "subject": scenario.volunteers[0].id},
                SHELTER: {"role": "shelter", "subject": scenario.shelters[0].id},
                "test-second-shelter-token-0000000000": {
                    "role": "shelter",
                    "subject": scenario.shelters[1].id,
                },
                **{
                    f"test-volunteer-subject-{v.id}-0000000000": {
                        "role": "volunteer",
                        "subject": v.id,
                    }
                    for v in scenario.volunteers
                },
            }
        ),
    )
    application = Application(repository, 5, 1)
    with TestClient(create_app(application), raise_server_exceptions=False) as client:
        yield client, application, scenario


def headers(token=COORDINATOR):
    return {"Authorization": f"Bearer {token}", "X-Correlation-ID": "test-correlation"}


def call(client, method, path, expect=200, token=COORDINATOR, **kwargs):
    response = client.request(method, BASE + path, headers=headers(token), **kwargs)
    assert response.status_code == expect, response.text
    assert response.headers["x-correlation-id"] == "test-correlation"
    return response.json()


def initialize(client):
    data = {"operation_id": "demo-e2e", "seed": 42, "preset": "small"}
    assert call(client, "POST", "/demo", 201, json=data)["synthetic"]
    assert call(client, "POST", "/demo", 201, json=data)["synthetic"]


def submit_initial(client, scenario, operation="initial-e2e"):
    demand = scenario.demands[0].request.id
    return call(
        client,
        "POST",
        "/plans",
        202,
        json={"operation_id": operation, "expected_plan_version": 1, "demand_ids": [demand]},
    )


def run(client, operation):
    return OperationView.model_validate(call(client, "POST", f"/operations/{operation}/run"))


def test_http_security_validation_and_schema(api):
    client, _, scenario = api
    assert call(client, "GET", "/ready")["initialized"] is False
    unauthorized = client.get(BASE + "/dashboard", headers={"X-Role": "coordinator"})
    assert unauthorized.status_code == 401
    Error.model_validate(unauthorized.json())
    assert client.get("/openapi.json").json()["paths"][BASE + "/operations/{operation_id}"]
    initialize(client)
    assert call(client, "GET", "/ready")["initialized"] is True
    assert len(call(client, "GET", "/shelters?limit=1")["items"]) == 1
    assert call(client, "GET", "/shelters?limit=1")["next_offset"] == 1
    assert (
        call(client, "GET", "/shelters", token=SHELTER)["items"][0]["id"] == scenario.shelters[0].id
    )
    call(client, "GET", f"/shelters/{scenario.shelters[0].id}", token=SHELTER)
    call(client, "GET", f"/shelters/{scenario.shelters[1].id}", 404, token=SHELTER)
    call(client, "GET", f"/volunteers/{scenario.volunteers[1].id}", 404, token=VOLUNTEER)
    call(client, "GET", f"/volunteers/{scenario.volunteers[0].id}", token=VOLUNTEER)
    assert len(call(client, "GET", "/volunteers", token=VOLUNTEER)["items"]) == 1
    call(client, "GET", "/inventory", 403, token=SHELTER)
    call(client, "GET", "/operations-map", 403, token=SHELTER)
    own = call(client, "GET", "/demands", token=SHELTER)["items"]
    assert own and all(item["shelter_id"] == scenario.shelters[0].id for item in own)
    call(client, "GET", "/shelters?limit=101", 422)
    call(client, "POST", "/plans", 422, json={"operation_id": "bad"})
    call(client, "POST", "/plans", 413, content=b"x" * 65537)
    call(client, "POST", "/operations/missing/run", 404)
    cors = client.options(
        BASE + "/plans",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Authorization",
        },
    )
    assert cors.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_request_limits_and_redacted_log(api, caplog):
    client, _, _ = api
    with caplog.at_level("INFO", logger="wintergrid.api"):
        response = client.get(
            BASE + "/dashboard?note=private-query-fixture",
            headers={**headers(), "X-Correlation-ID": "private-client-reference"},
        )
    assert response.headers["x-correlation-id"] == "private-client-reference"
    records = [json.loads(row.message) for row in caplog.records if row.name == "wintergrid.api"]
    assert records and set(records[-1]) == {"event", "request_id", "status", "duration_ms"}
    for value in (COORDINATOR, "private-query-fixture", "private-client-reference"):
        assert value not in caplog.text
    call(client, "GET", "/health?x=" + "y" * 4096, 414)
    call(client, "POST", "/plans", 415, content=b"plain text")
    response = client.get(BASE + "/health", headers={**headers(), "Host": "invalid/authority"})
    assert response.status_code == 400
    response = client.options(
        BASE + "/dashboard",
        headers={
            "Origin": "https://unlisted.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.status_code == 400 and "access-control-allow-origin" not in response.headers


def test_workflow_and_latency(api):
    client, application, scenario = api
    latency = {"read_ms": [], "mutation_ms": [], "optimization_ms": []}

    def measure(group, method, path, expect=200, **kwargs):
        start = perf_counter()
        value = call(client, method, path, expect, **kwargs)
        latency[group].append((perf_counter() - start) * 1000)
        return value

    initialize(client)
    assert submit_initial(client, scenario)["status"] == "pending"
    assert submit_initial(client, scenario)["status"] == "pending"
    assert call(client, "GET", "/operations/initial-e2e")["status"] == "pending"
    initial = OperationView.model_validate(
        measure("optimization_ms", "POST", "/operations/initial-e2e/run")
    )
    assert initial.status == "succeeded", initial
    version = initial.result.new_version
    routes = measure("read_ms", "GET", "/routes")["items"]
    mapped = OperationsMap.model_validate(call(client, "GET", "/operations-map"))
    assert mapped.synthetic and mapped.distance_basis == "planning_matrix_estimate"
    assert mapped.plan.version == version
    assert len(mapped.warehouses) == len(scenario.centers)
    route = RouteView.model_validate(routes[0])
    assert route == RouteView.model_validate(
        call(client, "GET", f"/routes/{route.route.vehicle_id}")
    )
    other_token = SHELTER
    call(client, "GET", f"/routes/{route.route.vehicle_id}", 404, token=other_token)
    batch_id = route.batch_ids[0]
    batch = call(client, "GET", f"/reservations/{batch_id}")
    commitment = next(
        item for entry in mapped.routes for item in entry.commitments if item.batch_id == batch_id
    )
    assert commitment.status == "reserved"
    assert any(stop.allocation_id == commitment.allocation.id for stop in route.route.stops)
    call(client, "GET", f"/reservations/{batch_id}", 404, token=SHELTER)
    now = scenario.metadata.as_of + timedelta(seconds=1)
    timestamp = now.isoformat()

    demand = scenario.demands[3].request
    stock = next(
        item
        for item in measure("read_ms", "GET", "/inventory")["items"]
        if item["resource_id"] == demand.resource_id and item["balance"]["available"]
    )
    payload = {
        "operation_id": "reserve-e2e",
        "batch_id": "manual-e2e",
        "at": timestamp,
        "expires_at": (now + timedelta(hours=1)).isoformat(),
        "lines": [
            {
                "allocation": {
                    "id": "manual-allocation",
                    "created_at": timestamp,
                    "demand_id": demand.id,
                    "shelter_id": demand.shelter_id,
                    "resource_id": demand.resource_id,
                    "quantity": 1,
                    "collection_center_id": stock["collection_center_id"],
                },
                "expected_inventory_version": stock["version"],
                "expected_demand_version": 1,
            }
        ],
    }
    receipt = measure("mutation_ms", "POST", "/reservations", 201, json=payload)
    assert call(client, "POST", "/reservations", 201, json=payload) == receipt
    call(client, "POST", "/reservations", 409, json={**payload, "batch_id": "different"})
    cancel = {"operation_id": "cancel-e2e", "at": timestamp, "expected_batch_version": 1}
    measure("mutation_ms", "POST", "/reservations/manual-e2e/cancel", json=cancel)
    collect = {
        "operation_id": "collect-e2e",
        "at": timestamp,
        "expected_batch_version": batch["version"],
    }
    call(client, "POST", f"/reservations/{batch_id}/collect", 404, token=SHELTER, json=collect)
    measure("mutation_ms", "POST", f"/reservations/{batch_id}/collect", json=collect)
    assert (
        call(client, "POST", f"/reservations/{batch_id}/collect", json=collect)["batch_status"]
        == "in_transit"
    )
    event = {
        "operation_id": "disruption-e2e",
        "expected_plan_version": version,
        "event": {
            "event_type": "volunteer.unavailable",
            "event_id": "unavailable-e2e",
            "aggregate_id": route.route.volunteer_id,
            "aggregate_version": 1,
            "schema_version": 1,
            "timestamp": timestamp,
            "correlation_id": "test-correlation",
            "payload": "unavailable",
        },
    }
    measure("mutation_ms", "POST", "/disruptions", 202, json=event)
    assert call(client, "GET", "/operations/disruption-e2e")["status"] == "pending"
    replan = OperationView.model_validate(
        measure("optimization_ms", "POST", "/operations/disruption-e2e/run")
    )
    assert replan.status == "recovery_required", replan
    assert replan.result.recovery[0].volunteer_id == route.route.volunteer_id
    assert application.inventory.batch(batch_id).status == "in_transit"
    assert batch_id in replan.result.preserved_commitments
    assert call(client, "GET", "/operations/disruption-e2e")["status"] == "recovery_required"
    revised = OperationsMap.model_validate(call(client, "GET", "/operations-map"))
    assert revised.plan.version == replan.result.new_version
    assert revised.recovery == replan.result.recovery
    protected = next(
        item for entry in revised.routes for item in entry.commitments if item.batch_id == batch_id
    )
    assert protected.allocation == commitment.allocation
    assert protected.status == "in_transit"
    assert route.route.vehicle_id in revised.plan.disabled_vehicles
    assert run(client, "disruption-e2e") == replan
    assert call(client, "POST", "/disruptions", 202, json=event)["status"] == "recovery_required"
    assert len(call(client, "GET", "/events")["items"]) == 2
    assert call(client, "GET", "/audit")["items"]
    assert call(client, "GET", f"/plans/{version}")["version"] == version
    assert call(client, "GET", "/plans")["items"]
    assert call(client, "GET", "/plans/current")["status"] == "recovery_required"
    stale = {**event, "operation_id": "stale", "expected_plan_version": 1}
    assert call(client, "POST", "/disruptions", 409, json=stale)["code"] == "stale_version"

    deliver = {
        "operation_id": "deliver-e2e",
        "at": (now + timedelta(minutes=15)).isoformat(),
        "expected_batch_version": batch["version"] + 1,
    }
    measure("mutation_ms", "POST", f"/reservations/{batch_id}/deliver", json=deliver)
    fulfilled = OperationsMap.model_validate(call(client, "GET", "/operations-map"))
    demand_view = next(
        item for item in fulfilled.demands if item.id == commitment.allocation.demand_id
    )
    assert demand_view.fulfilled_quantity == commitment.allocation.quantity
    summary = Dashboard.model_validate(measure("read_ms", "GET", "/dashboard"))
    balances = Metrics.model_validate(measure("read_ms", "GET", "/metrics"))
    assert summary.metrics == balances and balances.inventory_conserved
    assert balances.stock.delivered > 0 and balances.stock.in_transit == 0
    call(
        client,
        "POST",
        f"/reservations/{batch_id}/deliver",
        409,
        json={**deliver, "operation_id": "stale-delivery"},
    )
    target = os.getenv("WINTERGRID_API_BENCHMARK")
    if target and isinstance(application.repo, DynamoRepository):
        Path(target).write_text(
            json.dumps(
                {
                    "transport": "ASGI TestClient and boto3 DynamoDB Local",
                    "latency": latency,
                    "inventory": balances.model_dump(mode="json"),
                    "optimization_statuses": [initial.status, replan.status],
                    "solver_statuses": [
                        [op.result.allocation_status, op.result.routing_status]
                        for op in (initial, replan)
                    ],
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )


def test_concurrent_submission_and_solver_timeout(api):
    client, application, scenario = api
    initialize(client)
    with ThreadPoolExecutor(2) as workers:
        output = list(workers.map(lambda _: submit_initial(client, scenario), range(2)))
    assert output[0] == output[1]
    application.allocation = application.allocation.model_copy(update={"time_limit_seconds": 0})
    outcome = run(client, "initial-e2e")
    assert outcome.status == "failed"
    assert outcome.result.allocation_status == "UNKNOWN"
    assert call(client, "GET", "/plans/current")["version"] == 1


def test_browser_initial_plan_can_be_resubmitted_after_solver_timeout(api):
    client, application, _ = api
    initialize(client)

    def request_plan(operation_id, demand_ids, snapshot, expect=202):
        return call(
            client,
            "POST",
            "/plans",
            expect,
            json={
                "operation_id": operation_id,
                "expected_plan_version": snapshot["plan"]["version"],
                "demand_ids": demand_ids,
            },
        )

    snapshot = call(client, "GET", "/operations-map")
    stock_before = call(client, "GET", "/metrics")["stock"]
    assert snapshot["plan"]["version"] == 1
    assert snapshot["event_versions"] == {}
    initial_ids = ["demand-0001", "demand-0004", "demand-0014"]
    assert request_plan("ui-first", initial_ids, snapshot)["status"] == "pending"
    _, first = application.operation("ui-first")
    assert first.event.aggregate_version == 1
    original_config = application.allocation
    application.allocation = original_config.model_copy(update={"time_limit_seconds": 0})
    failed = run(client, "ui-first")
    assert failed.status == "failed"
    assert failed.result.allocation_status == "UNKNOWN"
    assert failed.result.previous_version == failed.result.new_version == 1
    assert call(client, "GET", "/metrics")["stock"] == stock_before
    application.allocation = original_config

    refreshed = call(client, "GET", "/operations-map")
    assert refreshed["plan"]["version"] == 1
    assert refreshed["event_versions"] == {"planning.requested/operations": 1}
    blanket = next(
        item
        for item in refreshed["demands"]
        if item["shelter_id"] == "shelter-001" and item["resource_id"] == "blanket"
    )
    selected = [blanket["id"]]
    assert selected == ["demand-0001"]
    pending = request_plan("ui-blanket", selected, refreshed)
    assert call(client, "GET", "/operations/ui-blanket") == pending
    assert request_plan("ui-blanket", selected, refreshed) == pending
    assert request_plan("ui-blanket", initial_ids, refreshed, expect=409)["code"] == "rejected"
    request_plan("ui-competing", selected, refreshed)
    _, retry = application.operation("ui-blanket")
    assert retry.expected_plan_version == 1
    assert retry.event.aggregate_version == 2
    assert retry.event.payload == tuple(selected)

    outcome = run(client, "ui-blanket")
    assert outcome.status == "succeeded", outcome
    assert outcome.result.previous_version == 1
    assert outcome.result.new_version == 2
    assert outcome.result.after.covered == blanket["outstanding_quantity"] == 10
    assert outcome.result.after.requested == 178
    assert call(client, "GET", "/operations/ui-blanket") == outcome.model_dump(mode="json")
    assert run(client, "ui-blanket") == outcome
    stale = run(client, "ui-competing")
    assert stale.status == "failed"
    assert stale.error_code == "stale_version"
    new_snapshot = call(client, "GET", "/operations-map")
    assert new_snapshot["plan"]["version"] == 2
    assert new_snapshot["routes"]
    assert new_snapshot["event_versions"] == {"planning.requested/operations": 2}
    rejected = request_plan("ui-after-publish", selected, refreshed, expect=409)
    assert rejected["code"] == "stale_version"
    assert len(call(client, "GET", "/events")["items"]) == 2
    metrics = call(client, "GET", "/metrics")
    assert metrics["inventory_conserved"]
    assert metrics["stock"]["reserved"] == 10
    assert metrics["stock"]["available"] == stock_before["available"] - 10


def test_storage_failure_is_sanitized(api, monkeypatch):
    client, application, _ = api

    def fail(*_args, **_kwargs):
        raise StorageError("internal details")

    monkeypatch.setattr(application.repo, "get", fail)
    body = call(client, "GET", "/ready", 503)
    assert body["code"] == "unavailable"
    assert "internal details" not in str(body)


def test_plan_publication_rollback_and_job_recovery(api, monkeypatch):
    client, application, scenario = api
    initialize(client)
    submit_initial(client, scenario)
    repo = application.repo
    commit = repo.commit

    def fail_publication(writes):
        if any(action_key(action).startswith("replan-plan#") for action in writes):
            raise StorageError("injected publication failure")
        return commit(writes)

    monkeypatch.setattr(repo, "commit", fail_publication)
    before = call(client, "GET", "/inventory")
    call(client, "POST", "/operations/initial-e2e/run", 503)
    assert call(client, "GET", "/inventory") == before
    assert call(client, "GET", "/plans/current")["version"] == 1
    assert not call(client, "GET", "/events")["items"]
    row, job = application.operation("initial-e2e")
    assert job.view.status == "running"
    expired = job.model_copy(update={"lease_until": scenario.metadata.as_of})
    commit((Write(record(row.key, expired, row.version + 1), row.version),))

    def fail_job_receipt(writes):
        if any(
            isinstance(action, Write)
            and action.record.key == row.key
            and '"status":"succeeded"' in action.record.payload
            for action in writes
        ):
            raise StorageError("lost worker after plan commit")
        return commit(writes)

    monkeypatch.setattr(repo, "commit", fail_job_receipt)
    call(client, "POST", "/operations/initial-e2e/run", 503)
    assert call(client, "GET", "/plans/current")["version"] == 2
    running_row, running_job = application.operation("initial-e2e")
    expired = running_job.model_copy(update={"lease_until": scenario.metadata.as_of})
    commit((Write(record(running_row.key, expired, running_row.version + 1), running_row.version),))
    monkeypatch.setattr(repo, "commit", commit)
    assert run(client, "initial-e2e").status == "succeeded"
    assert len(call(client, "GET", "/events")["items"]) == 1
    assert call(client, "GET", "/metrics")["inventory_conserved"]


def test_cloud_rejects_demo_auth(monkeypatch):
    monkeypatch.setenv("WINTERGRID_DEMO_AUTH", "1")
    with pytest.raises(ValueError, match="local mode"):
        create_app(settings=DynamoSettings(mode="cloud", endpoint=None))


def test_portal_workflow_with_protected_volunteer_handoff(api):
    client, application, scenario = api
    initialize(client)
    second_shelter = "test-second-shelter-token-0000000000"
    request = {
        "operation_id": "portal-req",
        "resource_id": scenario.resources[0].id,
        "quantity": 3,
        "urgency": "critical",
    }
    call(client, "GET", "/portal/shelter", 403, token=VOLUNTEER)
    call(client, "GET", "/portal/oversight", 403, token=SHELTER)
    receipt = call(client, "POST", "/portal/shelter/requests", 201, token=SHELTER, json=request)
    assert (
        call(client, "POST", "/portal/shelter/requests", 201, token=SHELTER, json=request)
        == receipt
    )
    call(
        client,
        "POST",
        "/portal/shelter/requests",
        409,
        token=SHELTER,
        json={**request, "quantity": 9},
    )
    demand = receipt["entity_id"]
    assert demand not in {
        item["id"]
        for item in call(client, "GET", "/portal/shelter", token=second_shelter)["demands"]
    }
    revision = {
        "operation_id": "revise-portal",
        "expected_version": 1,
        "quantity": 4,
        "urgency": "critical",
    }
    call(
        client,
        "POST",
        f"/portal/shelter/requests/{demand}",
        404,
        token=second_shelter,
        json=revision,
    )
    revised = call(
        client, "POST", f"/portal/shelter/requests/{demand}", token=SHELTER, json=revision
    )
    assert revised["quantity"] == 4
    call(
        client,
        "POST",
        f"/portal/shelter/requests/{demand}",
        409,
        token=SHELTER,
        json={**revision, "operation_id": "stale-revision"},
    )
    call(
        client,
        "POST",
        f"/portal/shelter/requests/{demand}/shortage",
        201,
        token=SHELTER,
        json={
            "operation_id": "request-shortage",
            "quantity": 1,
            "expected_version": 2,
            "note": "One unit still needed",
        },
    )
    queued = call(
        client,
        "POST",
        "/plans",
        202,
        json={
            "operation_id": "portal-plan",
            "expected_plan_version": 1,
            "demand_ids": [demand],
        },
    )
    assert queued["status"] == "pending"
    assert run(client, "portal-plan").status == "succeeded"
    projection = call(client, "GET", "/operations-map")
    assigned_route = next(row for row in projection["routes"] if row["commitments"])
    volunteer = assigned_route["route"]["volunteer_id"]
    operator = f"test-volunteer-subject-{volunteer}-0000000000"
    other = next(v.id for v in scenario.volunteers if v.id != volunteer)
    other_operator = f"test-volunteer-subject-{other}-0000000000"
    own = call(client, "GET", "/portal/volunteer", token=operator)
    assert own["current"][0]["route"]["volunteer_id"] == volunteer
    assert not call(client, "GET", "/portal/volunteer", token=other_operator)["current"]
    booking = own["current"][0]["commitments"][0]
    asset = booking["batch_id"]
    allocation = booking["allocation"]["id"]
    assert booking["allocation"]["demand_id"] == demand
    shelter_view = call(client, "GET", "/portal/shelter", token=SHELTER)
    delivery = next(item for item in shelter_view["deliveries"] if item["id"] == allocation)
    assert delivery["expected_at"]
    confirmation = {
        "operation_id": "receipt",
        "expected_version": delivery["version"],
        "received_quantity": booking["allocation"]["quantity"],
    }
    call(
        client,
        "POST",
        f"/portal/shelter/deliveries/{allocation}/receipt",
        404,
        token=second_shelter,
        json=confirmation,
    )
    call(
        client,
        "POST",
        f"/portal/shelter/deliveries/{allocation}/receipt",
        409,
        token=SHELTER,
        json=confirmation,
    )
    move = {
        "operation_id": "portal-collect",
        "at": own["operational_time"],
        "expected_batch_version": booking["version"],
    }
    call(
        client,
        "POST",
        f"/reservations/{asset}/deliver",
        409,
        token=operator,
        json={**move, "operation_id": "premature-delivery"},
    )
    call(client, "POST", f"/reservations/{asset}/collect", 404, token=other_operator, json=move)
    collected = call(client, "POST", f"/reservations/{asset}/collect", token=operator, json=move)
    assert collected["batch_status"] == "in_transit"
    assert (
        call(client, "POST", f"/reservations/{asset}/collect", token=operator, json=move)
        == collected
    )
    call(
        client,
        "POST",
        f"/reservations/{asset}/collect",
        409,
        token=operator,
        json={**move, "operation_id": "duplicate-collect"},
    )
    incident = {
        "operation_id": "portal-incident",
        "expected_plan_version": own["plan_version"],
        "expected_version": own["availability_version"],
        "allocation_id": allocation,
        "reason": "Vehicle cannot continue normally",
    }
    call(client, "POST", "/portal/volunteer/disruptions", 404, token=other_operator, json=incident)
    assert (
        call(client, "POST", "/portal/volunteer/disruptions", 202, token=operator, json=incident)[
            "status"
        ]
        == "pending"
    )
    operation_path = "/portal/volunteer/operations/portal-incident"
    call(client, "GET", operation_path, 404, token=other_operator)
    call(client, "POST", operation_path + "/run", 404, token=other_operator)
    job = call(client, "POST", operation_path + "/run", token=operator)
    assert job["status"] == "recovery_required"
    assert "result" not in job
    assert (
        call(client, "POST", "/portal/volunteer/disruptions", 202, token=operator, json=incident)
        == job
    )
    resumed = call(client, "GET", "/portal/volunteer", token=operator)
    assert resumed["history"] and resumed["recovery"][0]["allocation_ids"] == [allocation]
    assert resumed["current"][0]["commitments"][0]["status"] == "in_transit"
    ready = {"operation_id": "portal-ready", "expected_version": resumed["availability_version"]}
    call(client, "POST", "/portal/volunteer/available", 409, token=operator, json=ready)
    deliver = {
        **move,
        "operation_id": "portal-deliver",
        "expected_batch_version": resumed["current"][0]["commitments"][0]["version"],
    }
    delivered = call(client, "POST", f"/reservations/{asset}/deliver", token=operator, json=deliver)
    assert delivered["batch_status"] == "delivered"
    assert (
        call(client, "POST", f"/reservations/{asset}/deliver", token=operator, json=deliver)
        == delivered
    )
    call(
        client,
        "POST",
        f"/reservations/{asset}/deliver",
        409,
        token=operator,
        json={**deliver, "operation_id": "duplicate-delivery"},
    )
    call(client, "POST", "/portal/volunteer/available", token=operator, json=ready)
    assert not call(client, "GET", "/portal/volunteer", token=operator)["recovery"]
    view = call(client, "GET", "/portal/shelter", token=SHELTER)
    completed = next(item for item in view["deliveries"] if item["id"] == allocation)
    demand_view = next(item for item in view["demands"] if item["id"] == demand)
    assert completed["status"] == "completed"
    assert completed["completed_at"] == deliver["at"]
    assert completed["receipt_recorded_at"] is None
    assert demand_view["fulfilled_quantity"] == completed["quantity"]
    confirmation["expected_version"] = completed["version"]
    confirmation["received_quantity"] = completed["quantity"] - 1
    confirm_path = f"/portal/shelter/deliveries/{allocation}/receipt"
    application.clock = lambda: scenario.metadata.as_of + timedelta(days=10)
    inventory_before_receipt = call(client, "GET", "/metrics")
    registered = call(client, "POST", confirm_path, 201, token=SHELTER, json=confirmation)
    assert registered["kind"] == "receipt_shortage"
    received_view = call(client, "GET", "/portal/shelter", token=SHELTER)
    received = next(item for item in received_view["deliveries"] if item["id"] == allocation)
    assert received["completed_at"] == completed["completed_at"]
    assert received["receipt_recorded_at"] == registered["at"] != received["completed_at"]
    assert received["received_quantity"] == confirmation["received_quantity"]
    assert call(client, "GET", "/metrics") == inventory_before_receipt
    assert call(client, "POST", confirm_path, 201, token=SHELTER, json=confirmation) == registered
    call(
        client,
        "POST",
        confirm_path,
        409,
        token=SHELTER,
        json={**confirmation, "operation_id": "duplicate-receipt"},
    )
    oversight = call(client, "GET", "/portal/oversight")
    assert {item["kind"] for item in oversight["reports"]} >= {
        "receipt_shortage",
        "shortage_reported",
    }
    assert call(client, "GET", "/metrics")["inventory_conserved"]


def test_concurrent_shelter_writes_use_version_guard(api):
    client, _, scenario = api
    initialize(client)
    request = call(
        client,
        "POST",
        "/portal/shelter/requests",
        201,
        token=SHELTER,
        json={
            "operation_id": "portal-concurrent",
            "resource_id": scenario.resources[0].id,
            "quantity": 3,
            "urgency": "high",
        },
    )
    path = f"/portal/shelter/requests/{request['entity_id']}"

    def concurrent_edit(number):
        return client.post(
            BASE + path,
            headers=headers(SHELTER),
            json={
                "operation_id": f"portal-change-{number}",
                "quantity": number,
                "urgency": "high",
                "expected_version": 1,
            },
        )

    with ThreadPoolExecutor(2) as workers:
        results = tuple(workers.map(concurrent_edit, (4, 5)))
    assert sorted(response.status_code for response in results) == [200, 409]
    portal = call(client, "GET", "/portal/shelter", token=SHELTER)
    assert (
        next(row for row in portal["demands"] if row["id"] == request["entity_id"])["version"] == 2
    )


def test_provider_workflow_keeps_published_basis_and_stock(api):
    from datetime import timedelta
    from urllib.parse import urlsplit

    from test_providers import NOW, waypoints, weather_payload
    from wintergrid.inventory import InventoryService
    from wintergrid.providers.service import Providers
    from wintergrid.providers.transport import WEATHER_HOST

    client, application, scenario = api
    initialize(client)
    now = NOW
    calls = []
    sites = {
        row.id: (row.latitude_deg, row.longitude_deg)
        for row in (*scenario.centers, *scenario.shelters)
    }
    distances = [[value * 2 for value in row] for row in scenario.travel.distance_metres]
    durations = [list(row) for row in scenario.travel.duration_seconds]

    def provider(host, path):
        calls.append((host, path))
        if host == WEATHER_HOST:
            return weather_payload(now)
        parsed = urlsplit(path)
        points = [
            tuple(reversed(tuple(map(float, value.split(",")))))
            for value in parsed.path.rsplit("/", 1)[1].split(";")
        ]
        if "/table/" in path:
            return {
                "code": "Ok",
                "distances": distances,
                "durations": durations,
                "sources": waypoints(points),
                "destinations": waypoints(points),
            }
        return {
            "code": "Ok",
            "waypoints": waypoints(points),
            "routes": [
                {
                    "legs": [{}] * (len(points) - 1),
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [[lon, lat] for lat, lon in points],
                    },
                }
            ],
        }

    def totals():
        service = InventoryService(application.repo)
        return {
            row.id: sum(
                service.stock(row.collection_center_id, row.resource_id)
                .balance.model_dump()
                .values()
            )
            for row in scenario.inventory
        }

    initial = totals()
    options = {"clock": lambda: now, "request": provider, "weather": True, "roads": True}
    application.providers = Providers(application.repo, **options)
    call(client, "POST", "/providers/weather/refresh", 403, token=SHELTER)
    assert call(client, "POST", "/providers/weather/refresh")["outcome"] == "refreshed"
    assert call(client, "POST", "/providers/roads/refresh")["outcome"] == "refreshed"
    application.providers = Providers(application.repo, **options)
    assert call(client, "POST", "/providers/roads/refresh")["outcome"] == "cached"
    mapped = call(client, "GET", "/operations-map")
    assert mapped["providers"]["weather"]["temperature_c"] == 6
    assert any(row["urgency"] != row["base_urgency"] for row in mapped["demands"])
    submit_initial(client, scenario)
    assert run(client, "initial-e2e").status == "succeeded"
    mapped = call(client, "GET", "/operations-map")
    assert mapped["plan_weather"]["source"] == "open_meteo"
    entry = mapped["routes"][0]
    assert entry["basis"]["method"] == "osrm"
    stops = entry["route"]["stops"]
    indices = {key: index for index, key in enumerate(scenario.travel.site_ids)}
    assert entry["route"]["distance_metres"] == sum(
        distances[indices[a["site_id"]]][indices[b["site_id"]]]
        for a, b in zip(stops, stops[1:], strict=False)
    )
    assert all(stop["load_after_grams"] <= entry["route"]["capacity_grams"] for stop in stops)
    assert all(
        stop["arrival_at"]
        <= scenario.demands[0].delivery_deadline.isoformat().replace("+00:00", "Z")
        for stop in stops
        if stop["kind"] == "delivery"
    )
    route = f"/routes/{entry['route']['vehicle_id']}/geometry"
    call(client, "GET", route + "?version=1", 409)
    versioned = route + f"?version={mapped['plan']['version']}"
    assert call(client, "GET", versioned)["outcome"] == "missing"
    assert call(client, "POST", versioned)["outcome"] == "rate_limited"
    now += timedelta(seconds=2)
    shape = call(client, "POST", versioned)
    assert shape["outcome"] == "refreshed"
    assert shape["geometry"]["points"] == [
        [round(value, 6) for value in sites[stop["site_id"]]] for stop in stops
    ]
    assert call(client, "GET", versioned)["geometry"] == shape["geometry"]
    assert len(calls) == 3 and totals() == initial
    now += timedelta(hours=24)
    assert call(client, "GET", versioned)["outcome"] == "unavailable"
    assert application.providers.inputs(scenario).weather is None
    assert application.providers.inputs(scenario).roads is None
    assert call(client, "GET", "/operations-map")["routes"][0]["basis"]["method"] == "osrm"

    # Collect first, then demonstrate that fresh OSRM "null" reachability affects
    # replanning without creating a release or changing custody.
    batch_id = entry["commitments"][0]["batch_id"]
    batch = application.inventory.batch(batch_id)
    at = scenario.metadata.as_of + timedelta(seconds=1)
    call(
        client,
        "POST",
        f"/reservations/{batch_id}/collect",
        json={
            "operation_id": "provider-collect",
            "at": at.isoformat(),
            "expected_batch_version": batch.version,
        },
    )
    pickup = next(i for i, stop in enumerate(stops) if stop["kind"] == "pickup")
    origin, destination = (indices[stops[i]["site_id"]] for i in (pickup, pickup + 1))
    distances[origin][destination] = durations[origin][destination] = None
    assert call(client, "POST", "/providers/roads/refresh")["outcome"] == "refreshed"
    request = scenario.demands[0].request
    call(
        client,
        "POST",
        "/disruptions",
        202,
        json={
            "operation_id": "provider-replan",
            "expected_plan_version": mapped["plan"]["version"],
            "event": {
                "event_type": "demand.urgency.changed",
                "event_id": "provider-replan-event",
                "aggregate_id": request.id,
                "aggregate_version": 2,
                "schema_version": 1,
                "timestamp": at.isoformat(),
                "correlation_id": "test-correlation",
                "payload": "critical",
            },
        },
    )
    outcome = run(client, "provider-replan")
    assert outcome.status == "recovery_required"
    assert batch_id in outcome.result.preserved_commitments
    assert outcome.result.recovery[0].vehicle_id == entry["route"]["vehicle_id"]
    assert application.inventory.batch(batch_id).status == "in_transit"
    assert totals() == initial


def test_published_benchmark_report_is_coordinator_only(api):
    client, _, _ = api
    call(client, "GET", "/benchmarks", 403, token=SHELTER)
    response = call(client, "GET", "/benchmarks")
    assert response["classification"] == "synthetic"
    assert response["seeds"] == [42, 91]
    assert response["run_count"] == 134
    assert sum(group["runs"] for group in response["summary"]) == response["run_count"]
    assert {group["comparison"] for group in response["summary"]} == {
        "end-to-end",
        "fixed-allocations",
        "disruption",
    }


def test_api_responses_carry_security_headers(api):
    client, *_ = api
    response = client.get(BASE + "/health")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cache-control"] == "no-store"
    rejected = client.get(BASE + "/inventory")
    assert rejected.status_code == 401
    assert rejected.headers["x-content-type-options"] == "nosniff"


def test_in_memory_storage_runs_the_seeded_demo_without_dynamodb(monkeypatch):
    monkeypatch.setenv("WINTERGRID_DATABASE_MODE", "local")
    monkeypatch.setenv("WINTERGRID_STORAGE", "memory")
    monkeypatch.setenv("WINTERGRID_DEMO_AUTH", "1")
    monkeypatch.setenv(
        "WINTERGRID_DEMO_TOKENS",
        json.dumps({COORDINATOR: {"role": "coordinator", "subject": "coordinator"}}),
    )
    monkeypatch.setenv("WINTERGRID_CORS_ORIGINS", "")
    monkeypatch.setenv("WINTERGRID_OPEN_METEO", "0")
    monkeypatch.setenv("WINTERGRID_OSRM_DEMO", "0")
    # Point at a closed port: memory mode must never contact DynamoDB.
    monkeypatch.setenv("WINTERGRID_DYNAMODB_ENDPOINT", "http://127.0.0.1:9")
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        assert call(client, "GET", "/ready")["initialized"] is False
        initialize(client)
        assert call(client, "GET", "/ready")["initialized"] is True
        dashboard = Dashboard.model_validate(call(client, "GET", "/dashboard"))
        assert dashboard.synthetic and dashboard.shelters > 0


@pytest.mark.parametrize(("mode", "storage"), [("cloud", "memory"), ("local", "sqlite")])
def test_rejects_unsupported_storage_configuration(monkeypatch, mode, storage):
    monkeypatch.setenv("WINTERGRID_DATABASE_MODE", mode)
    monkeypatch.setenv("WINTERGRID_STORAGE", storage)
    monkeypatch.setenv("WINTERGRID_DEMO_AUTH", "0")
    if mode == "cloud":
        monkeypatch.delenv("WINTERGRID_DYNAMODB_ENDPOINT", raising=False)
    with pytest.raises(ValueError, match="(?i)storage"):
        create_app()
