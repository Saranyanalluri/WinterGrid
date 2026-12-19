"""Versioned HTTP contracts over the WinterGrid application services."""

import json
import logging
import os
import re
from secrets import compare_digest
from time import perf_counter
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.cors import CORSMiddleware

from wintergrid.benchmarking.snapshot import BenchmarkReport, released_report
from wintergrid.domain.common import DomainError, Id, Snapshot, StaleVersionError
from wintergrid.domain.delivery import Volunteer
from wintergrid.domain.resources import Shelter
from wintergrid.inventory import Reserve, Transition, TransitionKind
from wintergrid.inventory.dynamo import DynamoRepository
from wintergrid.inventory.models import AuditEntry, ReservationBatch
from wintergrid.inventory.repository import InMemoryRepository, StorageError, WriteConflict
from wintergrid.inventory.settings import DynamoSettings
from wintergrid.providers.models import ProviderStatus, RefreshResult
from wintergrid.replanning.models import ProcessedEvent
from wintergrid.server import Health

from .application import Application, DispatchError, Forbidden, Missing
from .map_view import operations_map
from .portal_schemas import (
    DemandRequest,
    DemandRevision,
    PortalActivity,
    PortalOperation,
    PortalOversight,
    ReadyForWork,
    ReceiptConfirmation,
    ShelterPortal,
    ShortageReport,
    VolunteerDisruption,
    VolunteerPortal,
)
from .portals import Portals
from .schemas import (
    Dashboard,
    DemandView,
    Demo,
    DemoInfo,
    Disruption,
    Error,
    GeometryView,
    InitialPlan,
    JobStatus,
    Metrics,
    MutationReceipt,
    OperationsMap,
    OperationView,
    Page,
    PlanView,
    Ready,
    ReserveRequest,
    RouteView,
    Stock,
    TransitionRequest,
)

LOGGER = logging.getLogger("wintergrid.api")
MAX_BODY = 64 * 1024
MAX_QUERY = 4096
MAX_AUTH = 8192
CORRELATION = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
HOST = re.compile(rb"(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:]+\])(?::([0-9]{1,5}))?")
Offset = Annotated[int, Query(ge=0)]
Limit = Annotated[int, Query(ge=1, le=100)]
Bearer = HTTPBearer(auto_error=False)
# Operational responses are private and must not be sniffed, framed or cached by intermediaries.
SECURITY_HEADERS = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"cache-control", b"no-store"),
)


class Principal(Snapshot):
    role: Literal["coordinator", "shelter", "volunteer"]
    subject: Id


def error_response(status, code, message, correlation, headers=None):
    return JSONResponse(
        status_code=status,
        content=Error(code=code, message=message, correlation_id=correlation).model_dump(),
        headers=headers,
    )


class RequestBoundary:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])
        request_id = uuid4().hex
        started = perf_counter()
        candidate = headers.get(b"x-correlation-id", b"").decode("latin-1")
        correlation = candidate if CORRELATION.fullmatch(candidate) else request_id
        scope.setdefault("state", {})["correlation_id"] = correlation
        scope["state"]["request_id"] = request_id
        response_started = False

        async def emit(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                existing = {name.lower() for name, _ in message.get("headers", [])}
                message["headers"] = [
                    *message.get("headers", []),
                    (b"x-correlation-id", correlation.encode()),
                    *(header for header in SECURITY_HEADERS if header[0] not in existing),
                ]
                LOGGER.info(
                    json.dumps(
                        {
                            "event": "http_response",
                            "request_id": request_id,
                            "status": message["status"],
                            "duration_ms": round((perf_counter() - started) * 1000, 3),
                        }
                    )
                )
            await send(message)

        async def reject(status, code, message):
            response = error_response(status, code, message, correlation)
            return await response(scope, receive, emit)

        async def dispatch(incoming):
            try:
                return await self.app(scope, incoming, emit)
            except Exception:
                if response_started:
                    raise RuntimeError("API response interrupted") from None
                return await reject(500, "internal_error", "The request could not be completed")

        if len(scope["query_string"]) > MAX_QUERY:
            return await reject(414, "query_too_large", "Query exceeds 4 KiB")
        hosts = [value for name, value in scope["headers"] if name == b"host"]
        if hosts:
            parsed_host = HOST.fullmatch(hosts[0])
            if (
                len(hosts) != 1
                or not parsed_host
                or (parsed_host[1] and not 1 <= int(parsed_host[1]) <= 65_535)
            ):
                return await reject(400, "invalid_host", "Invalid Host header")
        if (
            len(headers.get(b"authorization", b"")) > MAX_AUTH
            or sum(name == b"authorization" for name, _ in scope["headers"]) > 1
        ):
            return await reject(400, "invalid_authorization", "Invalid authorization header")
        if scope["method"] in {"POST", "PUT", "PATCH"}:
            body = bytearray()
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                chunk = message.get("body", b"")
                if len(body) + len(chunk) > MAX_BODY:
                    return await reject(413, "body_too_large", "Request exceeds 64 KiB")
                body.extend(chunk)
                if not message.get("more_body", False):
                    break
            media = headers.get(b"content-type", b"").partition(b";")[0].strip().lower()
            if body and media != b"application/json":
                return await reject(415, "invalid_media_type", "Use application/json")

            async def buffered():
                return {"type": "http.request", "body": bytes(body), "more_body": False}

            return await dispatch(buffered)
        return await dispatch(receive)


def _page(rows, offset, limit):
    return {
        "items": rows[offset : offset + limit],
        "next_offset": offset + limit if offset + limit < len(rows) else None,
    }


def _plan(head, plan, *, current=True):
    return PlanView(
        version=plan.version,
        status=head.status if current else None,
        disabled_vehicles=head.disabled_vehicles if current else (),
        route_count=len(plan.routes),
    )


def _route(item, head):
    return RouteView(
        route=item.route,
        batch_ids=tuple(b.batch_id for b in item.bookings),
        disabled=item.route.vehicle_id in head.disabled_vehicles,
    )


def _find(items, predicate):
    item = next((item for item in items if predicate(item)), None)
    if item is None:
        raise Missing
    return item


def _receipt(receipt):
    return MutationReceipt.model_validate(receipt.model_dump(exclude={"revisions"}))


def _safe_result(result):
    if result is None or re.fullmatch(r"[a-z0-9_]+", result.explanation):
        return result
    return result.model_copy(update={"explanation": "replacement_unavailable"})


def _safe_operation(operation):
    return operation.model_copy(update={"result": _safe_result(operation.result)})


def _cors_origins(value: str, *, cloud: bool) -> list[str]:
    origins = [part.strip() for part in value.split(",") if part.strip()]
    for origin in origins:
        # Browser origins contain a scheme, host and optional port only.
        if not re.fullmatch(r"https?://(?:[a-z0-9.-]+|\[::1\])(?::[0-9]{1,5})?", origin):
            raise ValueError("CORS requires explicit canonical origins")
        parsed = urlsplit(origin)
        if parsed.port == 0 or (
            parsed.scheme == "http"
            and (cloud or parsed.hostname not in {"localhost", "127.0.0.1", "::1"})
        ):
            raise ValueError("CORS requires HTTPS except for local loopback")
    return origins


def create_app(application=None, *, settings=None, resolve_identity=None, dispatch=None):
    settings = settings or DynamoSettings.from_env()
    demo_enabled = os.getenv("WINTERGRID_DEMO_AUTH") == "1"
    if settings.mode == "cloud" and demo_enabled:
        raise ValueError("demo authentication requires local mode")
    tokens = {}
    if demo_enabled:
        tokens = {
            token: Principal.model_validate(value)
            for token, value in json.loads(os.getenv("WINTERGRID_DEMO_TOKENS", "{}")).items()
        }
        if any(len(token) < 32 or not token.isascii() for token in tokens):
            raise ValueError("demo bearer tokens must be ASCII and at least 32 characters")
    storage = os.getenv("WINTERGRID_STORAGE", "dynamodb")
    if storage not in {"dynamodb", "memory"}:
        raise ValueError("WINTERGRID_STORAGE must be dynamodb or memory")
    if storage == "memory" and settings.mode != "local":
        raise ValueError("in-memory storage requires local mode")
    if application is None:
        allocation_seconds = float(os.getenv("WINTERGRID_API_ALLOCATION_SECONDS", "3"))
        routing_seconds = float(os.getenv("WINTERGRID_API_ROUTING_SECONDS", "1"))
        if not 0 <= allocation_seconds <= 60 or not 0 <= routing_seconds <= 60:
            raise ValueError("solver budgets must be between zero and 60 seconds")
        if settings.mode == "local":
            # The in-memory repository keeps the same atomic, versioned commit contract as
            # DynamoDB. It lets reviewers run the full workflow without Docker; data is lost
            # when the process exits.
            repository = InMemoryRepository() if storage == "memory" else DynamoRepository(settings)
            application = Application(repository, allocation_seconds, routing_seconds)
        else:
            # Bind the SDK at request time so the Lambda host supplies its credentials.
            def application_factory():
                return Application(DynamoRepository(settings), allocation_seconds, routing_seconds)

    def app_service():
        return application if application is not None else application_factory()

    def authenticate(
        credential: Annotated[HTTPAuthorizationCredentials | None, Depends(Bearer)],
    ) -> Principal:
        if credential and credential.credentials.isascii():
            if resolve_identity is not None:
                principal = resolve_identity(credential.credentials)
                if principal is not None:
                    return Principal.model_validate(principal)
            for token, principal in tokens.items():
                if compare_digest(token, credential.credentials):
                    return principal
        raise HTTPException(401, headers={"WWW-Authenticate": "Bearer"})

    User = Annotated[Principal, Depends(authenticate)]
    Service = Annotated[Application, Depends(app_service)]

    def coordinator(principal: User):
        if principal.role != "coordinator":
            raise HTTPException(403)
        return principal

    def dispatch_pending(operation):
        if dispatch is not None and operation.status is JobStatus.PENDING:
            try:
                dispatch(operation.operation_id)
            except DispatchError:
                LOGGER.error("dispatch_failed")

    def enqueue(service, body, correlation):
        operation = service.submit(body, correlation)
        dispatch_pending(operation)
        return _safe_operation(operation)

    Coordinator = Annotated[Principal, Depends(coordinator)]

    def shelter_user(principal: User):
        if principal.role != "shelter":
            raise HTTPException(403)
        return principal

    def volunteer_user(principal: User):
        if principal.role != "volunteer":
            raise HTTPException(403)
        return principal

    ShelterUser = Annotated[Principal, Depends(shelter_user)]
    VolunteerUser = Annotated[Principal, Depends(volunteer_user)]

    def owner(principal, role, entity):
        return principal.role == "coordinator" or (
            principal.role == role and principal.subject == entity
        )

    cloud = settings.mode == "cloud"
    app = FastAPI(
        title="WinterGrid API",
        version="1.0.0",
        docs_url=None if cloud else "/docs",
        redoc_url=None if cloud else "/redoc",
        openapi_url=None if cloud else "/openapi.json",
        redirect_slashes=False,
    )
    app.add_middleware(RequestBoundary)
    origins = _cors_origins(os.getenv("WINTERGRID_CORS_ORIGINS", ""), cloud=cloud)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type", "X-Correlation-ID"],
        expose_headers=["X-Correlation-ID"],
    )

    def error(request, status, code, message, headers=None):
        return error_response(status, code, message, request.state.correlation_id, headers)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request, exc):
        codes = {
            401: "unauthenticated",
            403: "forbidden",
            404: "not_found",
            405: "method_not_allowed",
            409: "conflict",
            503: "unavailable",
        }
        return error(
            request,
            exc.status_code,
            codes.get(exc.status_code, "request_error"),
            "The request could not be completed",
            exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def invalid(request, _exc):
        return error(request, 422, "invalid_request", "Request validation failed")

    @app.exception_handler(Missing)
    async def missing(request, _exc):
        return error(request, 404, "not_found", "Resource not found")

    @app.exception_handler(Forbidden)
    async def forbidden(request, _exc):
        return error(request, 403, "forbidden", "The request could not be completed")

    @app.exception_handler(DomainError)
    async def domain(request, exc):
        if isinstance(exc, StaleVersionError):
            return error(request, 409, "stale_version", "The expected version has changed")
        return error(request, 409, "rejected", "The operation conflicts with current state")

    @app.exception_handler(StorageError)
    async def storage(request, exc):
        if isinstance(exc, WriteConflict):
            return error(request, 409, "conflict", "Concurrent or duplicate write")
        return error(request, 503, "unavailable", "Storage is temporarily unavailable")

    @app.exception_handler(Exception)
    async def unexpected(request, _exc):
        LOGGER.error(
            json.dumps(
                {
                    "event": "http_internal_error",
                    "request_id": request.state.request_id,
                    "status": 500,
                }
            )
        )
        return error(
            request,
            500,
            "internal_error",
            "The request could not be completed",
            {"X-Correlation-ID": request.state.correlation_id},
        )

    @app.get("/api/health", include_in_schema=False)
    def legacy_health() -> Health:
        return Health()

    router = APIRouter(
        prefix="/api/v1",
        responses={
            code: {"model": Error}
            for code in (400, 401, 403, 404, 409, 413, 414, 415, 422, 500, 503)
        },
    )

    @router.get("/health")
    def health() -> Health:
        return Health()

    @router.get("/ready")
    def ready(service: Service) -> Ready:
        return Ready(initialized=service.repo.get("api-demo") is not None)

    @router.post("/demo", status_code=201)
    def demo(body: Demo, principal: Coordinator, service: Service) -> DemoInfo:
        if not demo_enabled:
            raise HTTPException(403)
        return service.initialize(body)

    @router.get("/shelters")
    def shelters(
        principal: User, service: Service, offset: Offset = 0, limit: Limit = 25
    ) -> Page[Shelter]:
        return _page(
            tuple(s for s in service.scenario().shelters if owner(principal, "shelter", s.id)),
            offset,
            limit,
        )

    @router.get("/shelters/{entity_id}")
    def shelter(entity_id: Id, principal: User, service: Service) -> Shelter:
        if not owner(principal, "shelter", entity_id):
            raise Missing
        return _find(service.scenario().shelters, lambda s: s.id == entity_id)

    @router.get("/volunteers")
    def volunteers(
        principal: User, service: Service, offset: Offset = 0, limit: Limit = 25
    ) -> Page[Volunteer]:
        return _page(
            tuple(v for v in service.volunteers() if owner(principal, "volunteer", v.id)),
            offset,
            limit,
        )

    @router.get("/volunteers/{entity_id}")
    def volunteer(entity_id: Id, principal: User, service: Service) -> Volunteer:
        if not owner(principal, "volunteer", entity_id):
            raise Missing
        return _find(service.volunteers(), lambda v: v.id == entity_id)

    @router.get("/demands")
    def demands(
        principal: User, service: Service, offset: Offset = 0, limit: Limit = 25
    ) -> Page[DemandView]:
        scenario = service.scenario()
        head, _ = service.planner_for(scenario).snapshot()
        keys = sorted({row.request.id for row in scenario.demands} | head.requests.keys())
        rows = tuple(service.inventory.demand(key) for key in keys)
        visible = tuple(
            DemandView.model_validate(row, from_attributes=True)
            for row in rows
            if owner(principal, "shelter", row.shelter_id)
        )
        return _page(visible, offset, limit)

    @router.get("/inventory")
    def inventory(
        principal: Coordinator, service: Service, offset: Offset = 0, limit: Limit = 25
    ) -> Page[Stock]:
        service.demo()
        return _page(service.stocks(), offset, limit)

    @router.get("/metrics")
    def metrics(principal: Coordinator, service: Service) -> Metrics:
        head, _ = service.planner().snapshot()
        return service.metrics(head.plan_version)

    @router.get("/dashboard")
    def dashboard(principal: Coordinator, service: Service) -> Dashboard:
        scenario = service.scenario()
        head, plan = service.planner_for(scenario).snapshot()
        return Dashboard(
            synthetic=True,
            shelters=len(scenario.shelters),
            volunteers=len(scenario.volunteers),
            plan=_plan(head, plan),
            metrics=service.metrics(plan.version),
        )

    @router.get("/benchmarks")
    def benchmarks(principal: Coordinator) -> BenchmarkReport | None:
        return released_report()

    @router.get("/operations-map")
    def map_snapshot(principal: Coordinator, service: Service) -> OperationsMap:
        return operations_map(service, local=settings.mode == "local")

    @router.get("/providers")
    def provider_status(principal: Coordinator, service: Service) -> ProviderStatus:
        return service.providers.status(service.scenario())

    @router.post("/providers/{kind}/refresh")
    def refresh_provider(
        kind: Literal["weather", "roads"], principal: Coordinator, service: Service
    ) -> RefreshResult:
        return service.providers.refresh(service.scenario(), kind)

    def route_geometry(vehicle_id, version, service, refresh=False):
        scenario = service.scenario()
        head, plan = service.planner_for(scenario).snapshot()
        if version != plan.version:
            raise StaleVersionError("route plan changed")
        entry = _find(plan.routes, lambda item: item.route.vehicle_id == vehicle_id)
        if entry.route.vehicle_id in head.disabled_vehicles:
            return GeometryView(outcome="disabled")
        value, outcome = service.providers.geometry(scenario, entry, refresh=refresh)
        return GeometryView(geometry=value, outcome=outcome)

    @router.get("/routes/{vehicle_id}/geometry")
    def geometry(
        vehicle_id: Id,
        version: Annotated[int, Query(ge=1)],
        principal: Coordinator,
        service: Service,
    ) -> GeometryView:
        return route_geometry(vehicle_id, version, service)

    @router.post("/routes/{vehicle_id}/geometry")
    def refresh_geometry(
        vehicle_id: Id,
        version: Annotated[int, Query(ge=1)],
        principal: Coordinator,
        service: Service,
    ) -> GeometryView:
        return route_geometry(vehicle_id, version, service, refresh=True)

    @router.get("/portal/shelter")
    def shelter_portal(principal: ShelterUser, service: Service) -> ShelterPortal:
        return Portals(service).shelter(principal.subject)

    @router.post("/portal/shelter/requests", status_code=201)
    def submit_requirement(
        body: DemandRequest, principal: ShelterUser, service: Service
    ) -> PortalActivity:
        return Portals(service).mutate(principal.role, principal.subject, body)

    @router.post("/portal/shelter/requests/{demand_id}")
    def update_requirement(
        demand_id: Id, body: DemandRevision, principal: ShelterUser, service: Service
    ) -> PortalActivity:
        return Portals(service).mutate(principal.role, principal.subject, body, demand_id)

    @router.post("/portal/shelter/requests/{demand_id}/shortage", status_code=201)
    def shortage(
        demand_id: Id, body: ShortageReport, principal: ShelterUser, service: Service
    ) -> PortalActivity:
        return Portals(service).mutate(principal.role, principal.subject, body, demand_id)

    @router.post("/portal/shelter/deliveries/{allocation_id}/receipt", status_code=201)
    def receipt(
        allocation_id: Id, body: ReceiptConfirmation, principal: ShelterUser, service: Service
    ) -> PortalActivity:
        return Portals(service).mutate(principal.role, principal.subject, body, allocation_id)

    @router.get("/portal/volunteer")
    def volunteer_portal(
        principal: VolunteerUser,
        service: Service,
        before_version: Annotated[int | None, Query(ge=1)] = None,
    ) -> VolunteerPortal:
        return Portals(service).volunteer(
            principal.subject, local=settings.mode == "local", before_version=before_version
        )

    @router.post("/portal/volunteer/available")
    def volunteer_available(
        body: ReadyForWork, principal: VolunteerUser, service: Service
    ) -> PortalActivity:
        return Portals(service).mutate(principal.role, principal.subject, body)

    @router.post("/portal/volunteer/disruptions", status_code=202)
    def volunteer_disruption(
        body: VolunteerDisruption, request: Request, principal: VolunteerUser, service: Service
    ) -> PortalOperation:
        operation = Portals(service).volunteer_disruption(
            principal.subject, body, request.state.correlation_id
        )
        dispatch_pending(operation)
        return PortalOperation.model_validate(operation, from_attributes=True)

    @router.get("/portal/volunteer/operations/{operation_id}")
    def volunteer_operation(
        operation_id: Id, principal: VolunteerUser, service: Service
    ) -> PortalOperation:
        return Portals(service).volunteer_operation(principal.subject, operation_id)

    if settings.mode == "local":

        @router.post("/portal/volunteer/operations/{operation_id}/run")
        def execute_volunteer_operation(
            operation_id: Id, principal: VolunteerUser, service: Service
        ) -> PortalOperation:
            return Portals(service).volunteer_operation(
                principal.subject, operation_id, execute=True
            )

    @router.get("/portal/oversight")
    def portal_oversight(principal: Coordinator, service: Service) -> PortalOversight:
        return Portals(service).oversight()

    @router.post("/plans", status_code=202)
    def generate_plan(
        body: InitialPlan, request: Request, principal: Coordinator, service: Service
    ) -> OperationView:
        return enqueue(service, body, request.state.correlation_id)

    @router.get("/plans/current")
    def current_plan(principal: Coordinator, service: Service) -> PlanView:
        return _plan(*service.planner().snapshot())

    @router.get("/plans")
    def plan_history(
        principal: Coordinator, service: Service, offset: Offset = 0, limit: Limit = 25
    ) -> Page[PlanView]:
        planner = service.planner()
        head, current = planner.snapshot()
        versions = range(current.version - offset, max(0, current.version - offset - limit), -1)
        return {
            "items": tuple(
                _plan(head, planner.plan_version(v), current=v == current.version) for v in versions
            ),
            "next_offset": offset + limit if offset + limit < current.version else None,
        }

    @router.get("/plans/{version}")
    def plan_detail(
        version: Annotated[int, Path(ge=1)], principal: Coordinator, service: Service
    ) -> PlanView:
        planner = service.planner()
        head, current = planner.snapshot()
        if version > current.version:
            raise Missing
        return _plan(head, planner.plan_version(version), current=version == head.plan_version)

    @router.get("/routes")
    def routes(
        principal: User, service: Service, offset: Offset = 0, limit: Limit = 25
    ) -> Page[RouteView]:
        head, plan = service.planner().snapshot()
        return _page(
            tuple(
                _route(item, head)
                for item in plan.routes
                if owner(principal, "volunteer", item.route.volunteer_id)
            ),
            offset,
            limit,
        )

    @router.get("/routes/{vehicle_id}")
    def route(vehicle_id: Id, principal: User, service: Service) -> RouteView:
        head, plan = service.planner().snapshot()
        item = _find(
            plan.routes,
            lambda r: r.route.vehicle_id == vehicle_id
            and owner(principal, "volunteer", r.route.volunteer_id),
        )
        return _route(item, head)

    @router.post("/reservations", status_code=201)
    def reserve(body: ReserveRequest, principal: Coordinator, service: Service) -> MutationReceipt:
        service.demo()
        if any(
            line.expected_inventory_version is None or line.expected_demand_version is None
            for line in body.lines
        ):
            raise HTTPException(422)
        return _receipt(service.inventory.execute(Reserve(**body.model_dump())))

    def can_access(batch_id, principal, service):
        if principal.role == "coordinator":
            return
        _, plan = service.planner().snapshot()
        _find(
            plan.routes,
            lambda item: owner(principal, "volunteer", item.route.volunteer_id)
            and any(booking.batch_id == batch_id for booking in item.bookings),
        )

    @router.get("/reservations/{batch_id}")
    def reservation(batch_id: Id, principal: User, service: Service) -> ReservationBatch:
        service.demo()
        can_access(batch_id, principal, service)
        if service.repo.get(f"batch#{batch_id}") is None:
            raise Missing
        return service.inventory.batch(batch_id)

    @router.post("/reservations/{batch_id}/{action}")
    def transition(
        batch_id: Id,
        action: Literal["cancel", "collect", "deliver"],
        body: TransitionRequest,
        principal: User,
        service: Service,
    ) -> MutationReceipt:
        service.demo()
        return _receipt(
            service.transition(
                Transition(kind=TransitionKind(action), batch_id=batch_id, **body.model_dump()),
                principal,
            )
        )

    @router.post("/disruptions", status_code=202)
    def disruption(
        body: Disruption, request: Request, principal: Coordinator, service: Service
    ) -> OperationView:
        return enqueue(service, body, request.state.correlation_id)

    @router.get("/operations/{operation_id}")
    def operation(operation_id: Id, principal: Coordinator, service: Service) -> OperationView:
        return _safe_operation(service.operation(operation_id)[1].view)

    def run(operation_id: Id, principal: Coordinator, service: Service) -> OperationView:
        return _safe_operation(service.run(operation_id))

    if settings.mode == "local":
        router.add_api_route("/operations/{operation_id}/run", run, methods=["POST"])

    @router.get("/events")
    def events(
        principal: Coordinator, service: Service, offset: Offset = 0, limit: Limit = 25
    ) -> Page[ProcessedEvent]:
        rows = service.planner().audit()
        return _page(
            tuple(row.model_copy(update={"result": _safe_result(row.result)}) for row in rows),
            offset,
            limit,
        )

    @router.get("/audit")
    def audit(
        principal: Coordinator, service: Service, offset: Offset = 0, limit: Limit = 25
    ) -> Page[AuditEntry]:
        service.demo()
        entries = tuple(
            sorted(
                service.inventory.audit(),
                key=lambda row: (row.recorded_at, row.operation_id, row.inventory_id),
                reverse=True,
            )
        )
        return _page(entries, offset, limit)

    app.include_router(router)
    return app


app = create_app()
