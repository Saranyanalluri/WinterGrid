"""Native RoutingModel solver for optional pickup-and-delivery routes."""

from time import perf_counter

from wintergrid.domain.common import DomainError

from .baselines import BASELINES, baseline_sequences
from .model import RoutingProblem
from .plan import Sequences, make_result
from .results import RoutingMethod, RoutingResult, RoutingStatus, StopKind

_SAFE_INTEGER = 2**62 - 1
_NATIVE_STATUSES = {
    "ROUTING_SUCCESS": RoutingStatus.FEASIBLE,
    "ROUTING_PARTIAL_SUCCESS_LOCAL_OPTIMUM_NOT_REACHED": RoutingStatus.FEASIBLE,
    "ROUTING_OPTIMAL": RoutingStatus.OPTIMAL,
    "ROUTING_FAIL_TIMEOUT": RoutingStatus.TIMEOUT,
    "ROUTING_INFEASIBLE": RoutingStatus.INFEASIBLE,
    "ROUTING_FAIL": RoutingStatus.FAILURE,
    "ROUTING_INVALID": RoutingStatus.FAILURE,
    "ROUTING_NOT_SOLVED": RoutingStatus.FAILURE,
}


def _costs(problem: RoutingProblem) -> tuple[int, int, int]:
    fleet_count = len(problem.fleet)
    distance_weight = fleet_count + 1
    max_arc = max(map(max, problem.scenario.travel.distance_metres))
    max_distance = max_arc * (2 * len(problem.jobs) + fleet_count)
    change_weight = max_distance * distance_weight + fleet_count + 1
    change_max = sum(
        job.quantity for job in problem.jobs if job.allocation.demand_id in problem.preferred_crews
    )
    drop_weight = change_weight * (change_max + 1)
    max_dropped = sum(job.urgency_weight * job.quantity for job in problem.jobs)
    if (
        max_dropped * drop_weight + drop_weight - 1 > _SAFE_INTEGER
        or max(
            problem.config.shift_seconds,
            problem.config.service_seconds
            + max(map(max, problem.scenario.travel.duration_seconds)),
            *(crew.vehicle.capacity_grams for crew in problem.fleet),
        )
        > _SAFE_INTEGER
    ):
        raise DomainError("routing data exceeds safe OR-Tools integer bounds")
    return distance_weight, change_weight, drop_weight


def _native_model(
    pywrapcp, problem: RoutingProblem, distance_weight: int, change_weight: int, drop_weight: int
):
    site_for_node = sorted({crew.depot for crew in problem.fleet})
    depot_nodes = {site: node for node, site in enumerate(site_for_node)}
    first_visit = len(site_for_node)
    cargo_change = [0] * first_visit
    for job in problem.jobs:
        site_for_node.extend((job.pickup, job.delivery))
        cargo_change.extend((job.load, -job.load))
    depots = [depot_nodes[crew.depot] for crew in problem.fleet]
    manager = pywrapcp.RoutingIndexManager(len(site_for_node), len(depots), depots, depots)
    model = pywrapcp.RoutingModel(manager)
    travel = problem.scenario.travel
    config = problem.config
    solver = model.solver()

    def distance(origin, destination):
        a, b = manager.IndexToNode(origin), manager.IndexToNode(destination)
        return distance_weight * travel.distance_metres[site_for_node[a]][site_for_node[b]]

    def duration(origin, destination):
        a, b = manager.IndexToNode(origin), manager.IndexToNode(destination)
        service = config.service_seconds if a >= first_visit else 0
        return service + travel.duration_seconds[site_for_node[a]][site_for_node[b]]

    def load(index):
        return cargo_change[manager.IndexToNode(index)]

    if problem.preferred_crews:
        for index, crew in enumerate(problem.fleet):
            changes = tuple(problem.change_cost(job, crew.volunteer.id) for job in problem.jobs)

            def assignment_cost(origin, destination, costs=changes):
                node = manager.IndexToNode(origin) - first_visit
                stability = costs[node // 2] if node >= 0 and node % 2 == 0 else 0
                return distance(origin, destination) + change_weight * stability

            model.SetArcCostEvaluatorOfVehicle(
                model.RegisterTransitCallback(assignment_cost), index
            )
    else:
        model.SetArcCostEvaluatorOfAllVehicles(model.RegisterTransitCallback(distance))
    model.SetFixedCostOfAllVehicles(1)
    model.AddDimensionWithVehicleCapacity(
        model.RegisterUnaryTransitCallback(load),
        0,
        [crew.vehicle.capacity_grams for crew in problem.fleet],
        True,
        "Load",
    )
    model.AddDimension(
        model.RegisterTransitCallback(duration),
        config.shift_seconds,
        config.shift_seconds,
        True,
        "Time",
    )
    model.AddConstantDimension(1, 2 * len(problem.jobs) + 1, True, "Order")
    time = model.GetDimensionOrDie("Time")
    order = model.GetDimensionOrDie("Order")
    capacity = model.GetDimensionOrDie("Load")

    for vehicle in range(len(problem.fleet)):
        capacity.CumulVar(model.End(vehicle)).SetValue(0)
    for i, job in enumerate(problem.jobs):
        pickup = manager.NodeToIndex(first_visit + 2 * i)
        delivery = manager.NodeToIndex(first_visit + 2 * i + 1)
        if not config.require_all:
            model.AddDisjunction(
                [pickup, delivery],
                drop_weight * job.urgency_weight * job.quantity,
                2,
                pywrapcp.RoutingModel.PENALIZE_ONCE,
            )
        model.AddPickupAndDelivery(pickup, delivery)
        solver.Add(model.ActiveVar(pickup) == model.ActiveVar(delivery))
        solver.Add(model.VehicleVar(pickup) == model.VehicleVar(delivery))
        solver.Add(order.CumulVar(pickup) + model.ActiveVar(pickup) <= order.CumulVar(delivery))
        model.VehicleVar(pickup).SetValues([-1, *job.eligible_vehicles])
        time.CumulVar(delivery).SetRange(job.opens, job.closes - config.service_seconds)

    return manager, model, first_visit


def _extract(problem: RoutingProblem, manager, model, assignment, first_visit: int) -> Sequences:
    routes = []
    for vehicle in range(len(problem.fleet)):
        index = assignment.Value(model.NextVar(model.Start(vehicle)))
        visits = []
        while not model.IsEnd(index):
            node = manager.IndexToNode(index) - first_visit
            if node < 0 or node >= 2 * len(problem.jobs) or len(visits) >= 2 * len(problem.jobs):
                raise DomainError("solver returned a stop outside the expected lot sequence")
            job, kind = divmod(node, 2)
            visits.append((job, StopKind.PICKUP if kind == 0 else StopKind.DELIVERY))
            index = assignment.Value(model.NextVar(index))
        routes.append(tuple(visits))
    return tuple(routes)


def _priority(problem: RoutingProblem, result: RoutingResult) -> tuple[int, int, int, int]:
    change = 0
    if problem.preferred_crews:
        jobs = {job.id: job for job in problem.jobs}
        change = sum(
            problem.change_cost(jobs[stop.lot_id], route.volunteer_id)
            for route in result.routes
            for stop in route.stops
            if stop.kind is StopKind.DELIVERY
        )
    return result.urgency_weighted_unassigned, change, result.distance_metres, result.vehicles_used


def solve_routing(problem: RoutingProblem) -> RoutingResult:
    started = perf_counter()

    def report(
        status: RoutingStatus,
        routes: Sequences = (),
        solver_status: str | None = None,
        message: str | None = None,
    ) -> RoutingResult:
        return make_result(
            problem,
            RoutingMethod.ROUTING_MODEL,
            status,
            routes,
            started_at=started,
            solver_status=solver_status,
            message=message,
        )

    if problem.config.require_all and problem.blocked:
        return report(
            RoutingStatus.INFEASIBLE,
            solver_status="PROVEN_BY_INPUT_CONSTRAINTS",
            message="At least one required allocation is individually impossible.",
        )
    if not problem.jobs:
        return report(
            RoutingStatus.OPTIMAL,
            solver_status="NO_ELIGIBLE_LOTS",
            message="No eligible lots can improve this plan.",
        )
    if problem.config.time_limit_seconds == 0:
        return report(
            RoutingStatus.TIMEOUT,
            solver_status="BUDGET_EXHAUSTED",
            message="Time budget expired before routing search.",
        )
    try:
        from ortools.constraint_solver import pywrapcp, routing_enums_pb2
    except (ImportError, OSError):
        return report(
            RoutingStatus.FAILURE,
            solver_status="ORTOOLS_UNAVAILABLE",
            message="Install backend/requirements-optimization.txt to run RoutingModel.",
        )

    try:
        distance_weight, change_weight, drop_weight = _costs(problem)
        manager, model, first_visit = _native_model(
            pywrapcp, problem, distance_weight, change_weight, drop_weight
        )
    except (ValueError, OverflowError) as error:
        return report(RoutingStatus.FAILURE, solver_status="INVALID_INPUT", message=str(error))

    seed: Sequences = ()
    seed_result = None
    seed_method = None
    for method in BASELINES:
        routes = baseline_sequences(problem, method)
        full = sum(len(visits) for visits in routes) == 2 * len(problem.jobs)
        if any(routes) and (full or not problem.config.require_all):
            validated = report(RoutingStatus.FEASIBLE, routes)
            if seed_result is None or _priority(problem, validated) < _priority(
                problem, seed_result
            ):
                seed, seed_result, seed_method = routes, validated, method

    retained = f" Retained the independently validated {seed_method} seed." if seed else ""

    remaining = problem.config.time_limit_seconds - (perf_counter() - started)
    if remaining <= 0:
        return report(
            RoutingStatus.TIMEOUT,
            seed,
            "BUDGET_EXHAUSTED",
            "Time budget expired during setup." + retained,
        )
    parameters = pywrapcp.DefaultRoutingSearchParameters()
    parameters.first_solution_strategy = (
        routing_enums_pb2.FirstSolutionStrategy.PARALLEL_CHEAPEST_INSERTION
    )
    parameters.local_search_metaheuristic = (
        routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    )
    parameters.time_limit.FromMilliseconds(max(1, int(remaining * 1000)))
    initial = None
    if seed:
        paths = [
            [
                manager.NodeToIndex(first_visit + 2 * i + int(kind is StopKind.DELIVERY))
                for i, kind in visits
            ]
            for visits in seed
        ]
        model.CloseModelWithParameters(parameters)
        initial = model.ReadAssignmentFromRoutes(paths, True)
        remaining = problem.config.time_limit_seconds - (perf_counter() - started)
        if remaining <= 0:
            return report(
                RoutingStatus.TIMEOUT,
                seed,
                "BUDGET_EXHAUSTED",
                "Time budget expired during warm-start setup." + retained,
            )
        parameters.time_limit.FromMilliseconds(max(1, int(remaining * 1000)))
    assignment = (
        model.SolveWithParameters(parameters)
        if initial is None
        else model.SolveFromAssignmentWithParameters(initial, parameters)
    )
    native = routing_enums_pb2.RoutingSearchStatus.Value.Name(model.status())
    status = _NATIVE_STATUSES.get(native, RoutingStatus.FAILURE)
    if assignment is None:
        if status in {RoutingStatus.FEASIBLE, RoutingStatus.OPTIMAL}:
            status = RoutingStatus.FAILURE
        use_seed = bool(seed) and status is RoutingStatus.TIMEOUT
        return report(
            status,
            seed if use_seed else (),
            native,
            "Native search returned no assignment." + (retained if use_seed else ""),
        )
    if status not in {RoutingStatus.OPTIMAL, RoutingStatus.FEASIBLE, RoutingStatus.TIMEOUT}:
        return report(
            status, solver_status=native, message="Native search did not certify an incumbent."
        )

    try:
        sequences = _extract(problem, manager, model, assignment, first_visit)
        candidate = report(status, sequences, native)
        delivered = {
            job_index for path in sequences for job_index, kind in path if kind is StopKind.DELIVERY
        }
        drop_cost = sum(
            job.quantity * job.urgency_weight
            for i, job in enumerate(problem.jobs)
            if i not in delivered
        )
        native_cost = drop_cost * drop_weight + candidate.distance_metres * distance_weight
        native_cost += candidate.vehicles_used + change_weight * _priority(problem, candidate)[1]
        if assignment.ObjectiveValue() != native_cost:
            raise DomainError("independently scored routing objective disagrees with RoutingModel")
    except ValueError as error:
        return report(RoutingStatus.FAILURE, solver_status=native, message=str(error))

    if seed_result is not None and _priority(problem, seed_result) < _priority(problem, candidate):
        if status is RoutingStatus.OPTIMAL:
            return report(
                RoutingStatus.FAILURE,
                solver_status=native,
                message="Solver proof conflicts with a better independently validated seed.",
            )
        return report(status, seed, native, retained.strip())
    return candidate
