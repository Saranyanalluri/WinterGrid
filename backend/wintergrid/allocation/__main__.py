"""Optimize or compare resource allocation for a validated scenario JSON file."""

import argparse
import json
import sys
from pathlib import Path

from wintergrid.scenarios import Scenario

from .baselines import BASELINES, run_baseline
from .problem import AllocationProblem
from .results import AllocationResult, Status
from .solver import SolverConfig, SolverUnavailable, optimize


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("optimize", "compare"):
        subparser = commands.add_parser(command)
        subparser.add_argument("scenario", type=Path)
        subparser.add_argument("--time-limit", type=float, default=3.0, help="overall seconds")
        subparser.add_argument("--seed", type=int, default=42, help="CP-SAT seed")
        subparser.add_argument(
            "--output", type=Path, help="UTF-8 JSON destination (default: stdout)"
        )
    args = parser.parse_args()

    try:
        scenario = Scenario.model_validate_json(args.scenario.read_bytes())
        problem = AllocationProblem.from_scenario(scenario)
        config = SolverConfig(time_limit_seconds=args.time_limit, seed=args.seed)
        results: list[AllocationResult] = []
        solver_error = None
        try:
            results.append(optimize(problem, config))
        except SolverUnavailable as error:
            solver_error = str(error)
        if args.command == "compare":
            results.extend(run_baseline(problem, method) for method in BASELINES)
        payload = {
            "schema_version": 1,
            "scenario": scenario.metadata.model_dump(mode="json"),
            "solver_config": config.model_dump(mode="json"),
            "solver_error": solver_error,
            "results": [result.model_dump(mode="json") for result in results],
        }
        data = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        if args.output:
            args.output.write_bytes(data)
        else:
            sys.stdout.buffer.write(data)
        if solver_error:
            print(solver_error, file=sys.stderr)
            return 2
        return int(results[0].status is Status.MODEL_INVALID or results[0].plan is None)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
