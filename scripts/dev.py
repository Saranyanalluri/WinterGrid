"""Run WinterGrid's development commands on Windows and Linux."""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / ".venv"
PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
FRONTEND = ROOT / "frontend"


def run(*args: str | Path, cwd: Path = ROOT, env: dict[str, str] | None = None) -> None:
    subprocess.run(args, cwd=cwd, env=env, check=True)


def npm(*args: str) -> None:
    command = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if command is None:
        raise SystemExit("Install a supported version of Node.js with npm.")
    run(command, *args, cwd=FRONTEND)


def check_database(port: int) -> None:
    cli = shutil.which("aws")
    if cli is None:
        raise SystemExit("Install AWS CLI v2 to run the DynamoDB Local connectivity check.")
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("AWS_")}
    env.update(
        AWS_ACCESS_KEY_ID="local",
        AWS_SECRET_ACCESS_KEY="local",
        AWS_CONFIG_FILE=os.devnull,
        AWS_SHARED_CREDENTIALS_FILE=os.devnull,
        AWS_EC2_METADATA_DISABLED="true",
        AWS_MAX_ATTEMPTS="1",
        NO_PROXY="127.0.0.1",
    )
    subprocess.run(
        [
            cli,
            "dynamodb",
            "list-tables",
            "--endpoint-url",
            f"http://127.0.0.1:{port}",
            "--region",
            "ap-south-1",
            "--no-cli-pager",
            "--output",
            "json",
            "--cli-connect-timeout",
            "3",
            "--cli-read-timeout",
            "3",
        ],
        cwd=ROOT,
        env=env,
        check=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("setup", help="install pinned development dependencies")
    setup.add_argument("--optimization", action="store_true", help="include pinned OR-Tools")
    setup.add_argument("--inventory", action="store_true", help="include the pinned DynamoDB SDK")
    commands.add_parser("api", help="serve the local API on port 8080")
    commands.add_parser("web", help="serve the frontend on port 5173")
    commands.add_parser("check", help="run all checks that do not need Docker")
    scenario = commands.add_parser("scenario", help="generate or validate synthetic scenarios")
    scenario.add_argument("args", nargs=argparse.REMAINDER)
    allocation = commands.add_parser("allocation", help="optimize or compare resource allocation")
    allocation.add_argument("args", nargs=argparse.REMAINDER)
    routing = commands.add_parser("routing", help="route allocations or compare routing baselines")
    routing.add_argument("args", nargs=argparse.REMAINDER)
    inventory = commands.add_parser("inventory", help="initialize or operate inventory storage")
    inventory.add_argument("args", nargs=argparse.REMAINDER)
    contract = commands.add_parser("api-contract", help="export the OpenAPI contract")
    contract.add_argument("output", type=Path)
    replanning = commands.add_parser("replanning", help="benchmark replanning on DynamoDB Local")
    replanning.add_argument("args", nargs=argparse.REMAINDER)
    benchmarking = commands.add_parser("benchmarking", help="run frozen comparative benchmarks")
    benchmarking.add_argument("--output", type=Path, required=True)
    database = commands.add_parser("db-check", help="list tables on the loopback DynamoDB endpoint")
    database.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    if args.command == "setup":
        if sys.version_info[:2] != (3, 11):
            raise SystemExit("Use Python 3.11 to create WinterGrid's virtual environment.")
        run(sys.executable, "-m", "venv", VENV)
        run(PYTHON, "-m", "pip", "install", "-r", "backend/requirements-dev.txt")
        if args.optimization:
            run(PYTHON, "-m", "pip", "install", "-r", "backend/requirements-optimization.txt")
        if args.inventory:
            run(PYTHON, "-m", "pip", "install", "-r", "backend/requirements-inventory.txt")
        npm("ci", "--no-audit", "--no-fund")
    elif args.command == "api":
        run(PYTHON, "-m", "wintergrid.server", cwd=ROOT / "backend")
    elif args.command == "api-contract":
        run(PYTHON, "-m", "wintergrid.api", args.output.resolve(), cwd=ROOT / "backend")
    elif args.command == "web":
        npm("run", "dev")
    elif args.command == "check":
        run(PYTHON, "-m", "ruff", "check", ".")
        run(PYTHON, "-m", "pip", "check")
        run(PYTHON, "-m", "pytest", "-q")
        npm("test")
        npm("run", "build")
    elif args.command in {
        "scenario",
        "allocation",
        "routing",
        "inventory",
        "replanning",
        "benchmarking",
    }:
        env = os.environ.copy()
        python_path = [str(ROOT / "backend")]
        if env.get("PYTHONPATH"):
            python_path.append(env["PYTHONPATH"])
        env["PYTHONPATH"] = os.pathsep.join(python_path)
        module = "scenarios" if args.command == "scenario" else args.command
        module_args = ("--output", args.output) if module == "benchmarking" else args.args
        run(PYTHON, "-m", f"wintergrid.{module}", *module_args, env=env)
    elif args.command == "db-check":
        if not 1 <= args.port <= 65535:
            parser.error("--port must be between 1 and 65535")
        check_database(args.port)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.returncode) from None
    except FileNotFoundError as error:
        message = f"{error}. Run setup before starting the API or checks."
        raise SystemExit(message) from None
    except KeyboardInterrupt:
        raise SystemExit(130) from None
