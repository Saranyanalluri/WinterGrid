"""Route a validated scenario and export a candidate plan or baseline comparison."""

import argparse
import json
import sys
from pathlib import Path
from time import perf_counter

from pydantic import TypeAdapter

from wintergrid.allocation import AllocationProblem, SolverConfig, SolverUnavailable, optimize
from wintergrid.allocation.results import AllocationResult, Method
from wintergrid.scenarios import Scenario

from .baselines import BASELINES, run_baseline
from .model import DeliveryWindow, RoutingConfig, RoutingProblem
from .results import RoutingStatus
from .solver import solve_routing


def _allocation_result(
    path: Path | None, scenario: Scenario, allocation_time_limit: float, seed: int
) -> AllocationResult:
    if path is None:
        return optimize(
            AllocationProblem.from_scenario(scenario),
            SolverConfig(time_limit_seconds=allocation_time_limit, seed=seed),
        )
    report = json.loads(path.read_bytes())
    if not isinstance(report, dict) or report.get("schema_version") != 1:
        raise ValueError("expected a P3 allocation JSON report with schema version 1")
    if report.get("scenario") != scenario.metadata.model_dump(mode="json"):
        raise ValueError("P3 allocation report scenario metadata does not match the input scenario")
    rows = TypeAdapter(list[AllocationResult]).validate_python(report.get("results"))
    matches = [row for row in rows if row.method is Method.CP_SAT]
    if len(matches) != 1:
        raise ValueError("P3 allocation report must contain one CP-SAT result")
    return matches[0]


def main() -> int:
    started = perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("solve", "compare"):
        sub = commands.add_parser(command)
        sub.add_argument("scenario", type=Path)
        sub.add_argument(
            "--allocations", type=Path, help="previously exported P3 allocation report"
        )
        sub.add_argument(
            "--allocation-time-limit", type=float, default=3.0, help="P3 budget in seconds"
        )
        sub.add_argument("--seed", type=int, default=42, help="P3 CP-SAT seed")
        sub.add_argument("--time-limit", type=float, default=1.5, help="P4 budget in seconds")
        sub.add_argument("--shift-seconds", type=int, default=28_800)
        sub.add_argument("--service-seconds", type=int, default=60)
        sub.add_argument("--windows", type=Path, help="JSON array of hard delivery windows")
        sub.add_argument(
            "--require-all", action="store_true", help="all allocated lots are mandatory"
        )
        sub.add_argument("--output", type=Path, help="UTF-8 JSON destination (default: stdout)")
    args = parser.parse_args()

    try:
        scenario = Scenario.model_validate_json(args.scenario.read_bytes())
        windows = (
            TypeAdapter(tuple[DeliveryWindow, ...]).validate_json(args.windows.read_bytes())
            if args.windows
            else ()
        )
        config = RoutingConfig(
            time_limit_seconds=args.time_limit,
            shift_seconds=args.shift_seconds,
            service_seconds=args.service_seconds,
            delivery_windows=windows,
            require_all=args.require_all,
        )
        allocation = _allocation_result(
            args.allocations, scenario, args.allocation_time_limit, args.seed
        )
        result = None
        results = []
        error = None
        if allocation.plan is None:
            error = "P3 returned no validated allocation plan."
        else:
            problem = RoutingProblem.build(scenario, allocation.plan.allocations, config)
            result = solve_routing(problem)
            results.append(result)
            if args.command == "compare":
                results.extend(run_baseline(problem, method) for method in BASELINES)
        report = {
            "schema_version": 1,
            "scenario": scenario.metadata.model_dump(mode="json"),
            "distance_method": scenario.travel.distance_method,
            "duration_method": scenario.travel.duration_method,
            "routing_config": config.model_dump(mode="json"),
            "allocation": allocation.model_dump(mode="json"),
            "results": [row.model_dump(mode="json") for row in results],
            "error": error,
            "elapsed_seconds": perf_counter() - started,
        }
        payload = (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        if args.output:
            args.output.write_bytes(payload)
        else:
            sys.stdout.buffer.write(payload)
        if result is None:
            return 1
        return int(
            result.status in {RoutingStatus.FAILURE, RoutingStatus.INFEASIBLE}
            or (result.status is RoutingStatus.TIMEOUT and not result.routes)
        )
    except SolverUnavailable as error:
        parser.exit(2, f"{parser.prog}: {error}\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
