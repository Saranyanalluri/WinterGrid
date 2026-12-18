"""API Gateway and EventBridge handler verification against DynamoDB Local."""

import json
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from time import time
from uuid import uuid4

import pytest
from wintergrid.api.application import Application, DispatchError
from wintergrid.api.http import create_app
from wintergrid.api.schemas import Demo
from wintergrid.cloud import handlers
from wintergrid.cloud.events import DETAIL_TYPE, SOURCE, Publisher
from wintergrid.cloud.gateway import principal_from_gateway, resolve_verified_principal
from wintergrid.inventory.dynamo import DynamoRepository
from wintergrid.inventory.repository import StorageError, action_key
from wintergrid.inventory.settings import DynamoSettings

ISSUER = "https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_Example"
CLIENT = "wintergrid-fixture-client"
SCOPE = "wintergrid/access"


@pytest.fixture
def cognito_settings(monkeypatch):
    monkeypatch.setenv("WINTERGRID_JWT_ISSUER", ISSUER)
    monkeypatch.setenv("WINTERGRID_JWT_AUDIENCE", CLIENT)
    monkeypatch.setenv("WINTERGRID_JWT_SCOPE", SCOPE)


def jwt_claims(**changes):
    now = int(time())
    return {
        "iss": ISSUER,
        "sub": "5010170b-9244-4161-adef-fcdcd7530dac",
        "client_id": CLIENT,
        "token_use": "access",
        "scope": SCOPE,
        "iat": str(now - 1),
        "exp": str(now + 300),
        "cognito:groups": ["wintergrid-coordinator"],
        **changes,
    }


@pytest.fixture
def operation_env(monkeypatch, cognito_settings):
    if os.getenv("WINTERGRID_RUN_DYNAMODB_TESTS") != "1":
        pytest.skip("set WINTERGRID_RUN_DYNAMODB_TESTS=1")
    settings = DynamoSettings.from_env()
    assert settings.mode == "local"
    repo = DynamoRepository(replace(settings, table=f"wintergrid-p8-{uuid4().hex}"))
    repo.initialize_local_table(operation_index=True)
    current = [datetime.now(UTC)]
    app = Application(repo, 5, 1, max_attempts=1, clock=lambda: current[0])
    fixture = app.initialize(Demo(operation_id="fixture"))
    assert fixture.synthetic
    monkeypatch.delenv("WINTERGRID_DEMO_AUTH", raising=False)
    monkeypatch.setenv("WINTERGRID_CORS_ORIGINS", "https://wintergrid.example")
    monkeypatch.setattr(handlers, "application", lambda: app)
    monkeypatch.setattr(handlers, "repository", lambda: repo)
    try:
        yield app, current
    finally:
        repo.client.delete_table(TableName=repo.table)


def gateway(method, path, body=None, *, claims=None, authorized=True):
    context = {"http": {"method": method, "sourceIp": "127.0.0.1"}}
    if authorized:
        context["authorizer"] = {"jwt": {"claims": jwt_claims() if claims is None else claims}}
    return {
        "version": "2.0",
        "requestContext": context,
        "rawPath": f"/api/v1{path}",
        "headers": {
            "authorization": "Bearer fixture-token",
            "content-type": "application/json",
            "x-role": "coordinator",
            "x-correlation-id": "cloud-test",
        },
        "body": json.dumps(body) if body else None,
    }


def install_api(monkeypatch, app, dispatch):
    api = create_app(
        app,
        settings=DynamoSettings(mode="cloud", endpoint=None),
        dispatch=dispatch,
        resolve_identity=resolve_verified_principal,
    )
    monkeypatch.setattr(handlers, "api_app", lambda: api)
    return api


def submit(app, operation_id):
    demand = app.scenario().demands[0].request
    payload = {"operation_id": operation_id, "expected_plan_version": 1, "demand_ids": [demand.id]}
    return handlers.api(gateway("POST", "/plans", payload), None)


def event(operation_id):
    return {
        "source": SOURCE,
        "detail-type": DETAIL_TYPE,
        "detail": {"schema_version": 1, "operation_id": operation_id},
    }


def test_cloud_async_dispatch_failure_recovery_and_replay(operation_env, monkeypatch):
    app, _ = operation_env

    def unavailable(_operation_id):
        raise DispatchError

    api = install_api(monkeypatch, app, unavailable)
    assert "/api/v1/operations/{operation_id}/run" not in api.openapi()["paths"]
    assert handlers.api(gateway("GET", "/dashboard", authorized=False), None)["statusCode"] == 401
    assert (
        handlers.api(
            gateway(
                "GET",
                "/dashboard",
                claims=jwt_claims(**{"cognito:groups": ["wintergrid-volunteer-vol-0001"]}),
            ),
            None,
        )["statusCode"]
        == 403
    )
    assert (
        handlers.api(gateway("POST", "/demo", {"operation_id": "demo"}), None)["statusCode"] == 403
    )
    submitted = submit(app, "plan-one")
    assert submitted["statusCode"] == 202
    assert json.loads(submitted["body"])["status"] == "pending"
    assert app.planner().snapshot()[0].plan_version == 1
    assert submit(app, "plan-stale")["statusCode"] == 202
    ids = []

    class Capture:
        publish = ids.extend

    monkeypatch.setattr(handlers, "publisher", Capture)
    assert handlers.recovery({"source": "aws.events", "detail-type": "Scheduled Event"}, None) == {
        "dispatched": 2
    }
    assert set(ids) == {"plan-one", "plan-stale"}
    result = handlers.worker(event("plan-one"), None)
    assert result["status"] == "succeeded", result
    assert handlers.worker(event("plan-one"), None) == result
    assert handlers.worker(event("plan-stale"), None)["error_code"] == "stale_version"
    assert handlers.recovery({"source": "aws.events", "detail-type": "Scheduled Event"}, None) == {
        "dispatched": 0
    }
    assert app.metrics(2).inventory_conserved
    polled = handlers.api(gateway("GET", "/operations/plan-one"), None)
    assert json.loads(polled["body"]) == result


@pytest.mark.parametrize(
    "changes",
    [
        {"iss": "https://identity.example"},
        {"aud": "wrong-resource"},
        {"client_id": "wrong-client"},
        {"exp": 1},
        {"exp": "invalid"},
        {"iat": 9_999_999_999},
        {"nbf": 9_999_999_999},
        {"token_use": "id"},
        {"scope": "openid"},
        {"cognito:groups": []},
        {"cognito:groups": ["wintergrid-coordinator", "wintergrid-volunteer-volunteer-001"]},
        {"cognito:groups": [], "wintergrid_role": "coordinator"},
        {"cognito:groups": ["wintergrid-shelter-INVALID"]},
    ],
)
def test_cognito_rejects_invalid_claims(cognito_settings, changes):
    assert (
        principal_from_gateway(gateway("GET", "/dashboard", claims=jwt_claims(**changes))) is None
    )


def test_cognito_access_scope_and_entity_boundary(operation_env, monkeypatch):
    app, _ = operation_env
    install_api(monkeypatch, app, lambda _: None)
    scenario = app.scenario()
    first, second = (shelter.id for shelter in scenario.shelters[:2])
    claims = jwt_claims(aud=CLIENT, **{"cognito:groups": f"[wintergrid-shelter-{first}]"})
    owned = gateway("GET", f"/shelters/{first}", claims=claims)
    assert handlers.api(owned, None)["statusCode"] == 200
    assert (
        handlers.api(gateway("GET", f"/shelters/{second}", claims=claims), None)["statusCode"]
        == 404
    )
    request = next(row.request for row in scenario.demands if row.request.shelter_id == second)
    revision = {
        "operation_id": "invalid-owner",
        "expected_version": request.version,
        "urgency": "critical",
        "quantity": request.requested_quantity + 1,
    }
    path = f"/portal/shelter/requests/{request.id}"
    denied = handlers.api(gateway("POST", path, revision, claims=claims), None)
    assert denied["statusCode"] == 404
    assert app.inventory.demand(request.id) == request
    assert app.repo.get("portal-op#invalid-owner") is None


def test_production_rejects_cleartext_and_non_origin_cors(monkeypatch):
    cloud = DynamoSettings(mode="cloud", endpoint=None)
    monkeypatch.delenv("WINTERGRID_DEMO_AUTH", raising=False)
    for value in ("http://localhost:5173", "https://wintergrid.example/path", "*"):
        monkeypatch.setenv("WINTERGRID_CORS_ORIGINS", value)
        with pytest.raises(ValueError, match="CORS"):
            create_app(settings=cloud)


def test_invalid_worker_input_is_not_logged_as_validation_data(monkeypatch):
    monkeypatch.setattr(handlers, "application", lambda: object())
    invalid = event("invalid-choice")
    invalid["detail"]["schema_version"] = True
    invalid["detail"]["private_note"] = "private-worker-payload"
    with pytest.raises(ValueError, match="^invalid optimization event detail$") as found:
        handlers.worker(invalid, None)
    assert found.value.__suppress_context__


@pytest.mark.parametrize("after_publication", [False, True])
def test_interruption_at_retry_limit(operation_env, monkeypatch, after_publication):
    app, current = operation_env
    install_api(monkeypatch, app, lambda _: None)
    assert submit(app, "interrupted")["statusCode"] == 202
    commit = app.repo.commit

    def interrupted(actions):
        keys = tuple(action_key(action) for action in actions)
        if not after_publication and any(key.startswith("replan-plan#") for key in keys):
            raise StorageError("interrupted before publication")
        if after_publication and keys == ("api-operation#interrupted",):
            if '"status":"succeeded"' in actions[0].record.payload:
                raise StorageError("interrupted storing receipt")
        return commit(actions)

    monkeypatch.setattr(app.repo, "commit", interrupted)
    with pytest.raises(StorageError):
        handlers.worker(event("interrupted"), None)
    assert app.repo.due_operations(int(current[0].timestamp()), 10) == ()
    current[0] += timedelta(minutes=6)
    assert app.repo.due_operations(int(current[0].timestamp()), 10) == ("interrupted",)
    monkeypatch.setattr(app.repo, "commit", commit)
    result = handlers.worker(event("interrupted"), None)
    expected = "succeeded" if after_publication else "failed"
    assert result["status"] == expected
    if not after_publication:
        assert result["error_code"] == "retry_exhausted"
    assert app.planner().snapshot()[0].plan_version == (2 if after_publication else 1)
    assert app.metrics(2).inventory_conserved


def test_publisher_rejects_partial_acceptance():
    class Partial:
        def put_events(self, Entries):
            assert json.loads(Entries[0]["Detail"]) == {
                "operation_id": "example",
                "schema_version": 1,
            }
            assert Entries[0]["Source"] == SOURCE
            return {"FailedEntryCount": 1}

    with pytest.raises(DispatchError):
        Publisher(Partial(), "fixture-bus")("example")
