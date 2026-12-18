"""Deterministic feasible route construction by appending pickup/delivery pairs."""

from time import perf_counter

from .model import RoutingProblem
from .plan import Sequences, Visit, make_result
from .results import RoutingMethod, RoutingResult, RoutingStatus, StopKind

BASELINES = (RoutingMethod.FIFO, RoutingMethod.NEAREST_NEIGHBOR, RoutingMethod.URGENCY_FIRST)


def baseline_sequences(problem: RoutingProblem, method: RoutingMethod) -> Sequences:
    if method not in BASELINES:
        raise ValueError(f"unknown routing baseline: {method}")
    rows: list[list[Visit]] = [[] for _ in problem.fleet]
    site = [crew.depot for crew in problem.fleet]
    ready = [0 for _ in problem.fleet]
    travel = problem.scenario.travel
    config = problem.config

    def fitting_finish(vehicle: int, job_index: int) -> int | None:
        job = problem.jobs[job_index]
        if vehicle not in job.eligible_vehicles:
            return None
        arrive = (
            ready[vehicle]
            + travel.duration_seconds[site[vehicle]][job.pickup]
            + config.service_seconds
            + travel.duration_seconds[job.pickup][job.delivery]
        )
        finish = max(arrive, job.opens) + config.service_seconds
        home = problem.fleet[vehicle].depot
        if (
            finish > job.closes
            or finish + travel.duration_seconds[job.delivery][home] > config.shift_seconds
        ):
            return None
        return finish

    def append(vehicle: int, job_index: int, finish: int) -> None:
        rows[vehicle].extend(((job_index, StopKind.PICKUP), (job_index, StopKind.DELIVERY)))
        site[vehicle] = problem.jobs[job_index].delivery
        ready[vehicle] = finish

    order = list(range(len(problem.jobs)))
    if method is RoutingMethod.NEAREST_NEIGHBOR:
        pending = set(order)
        for vehicle in range(len(problem.fleet)):
            while pending:
                best = None
                for job_index in pending:
                    finish = fitting_finish(vehicle, job_index)
                    if finish is not None:
                        pickup = problem.jobs[job_index].pickup
                        choice = (travel.distance_metres[site[vehicle]][pickup], job_index, finish)
                        if best is None or choice < best:
                            best = choice
                if best is None:
                    break
                _, job_index, finish = best
                append(vehicle, job_index, finish)
                pending.remove(job_index)
    else:
        if method is RoutingMethod.URGENCY_FIRST:
            order.sort(key=lambda i: (-problem.jobs[i].urgency_weight, i))
        for job_index in order:
            for vehicle in problem.jobs[job_index].eligible_vehicles:
                finish = fitting_finish(vehicle, job_index)
                if finish is not None:
                    append(vehicle, job_index, finish)
                    break

    return tuple(tuple(visits) for visits in rows)


def run_baseline(problem: RoutingProblem, method: RoutingMethod) -> RoutingResult:
    started = perf_counter()
    sequences = baseline_sequences(problem, method)
    completed = sum(len(visits) for visits in sequences) == 2 * len(problem.jobs)
    status = RoutingStatus.FEASIBLE
    message = None
    if problem.config.require_all and (problem.blocked or not completed):
        sequences = ()
        if problem.blocked:
            status = RoutingStatus.INFEASIBLE
            message = "A required allocation cannot be transported under the input constraints."
        else:
            status = RoutingStatus.FAILURE
            message = "Baseline did not construct a complete required plan."
    return make_result(
        problem,
        method,
        status,
        sequences,
        started_at=started,
        message=message,
    )
