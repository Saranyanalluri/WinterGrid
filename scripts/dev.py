"""Run WinterGrid's development commands on Windows and Linux."""

import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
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


def demo_identities(shelters: int, volunteers: int) -> list[dict[str, str]]:
    """Create fresh, process-local bearer tokens for the synthetic demo personas."""
    people = [("coordinator", "local-coordinator", "Coordinator")]
    people += [
        ("shelter", f"shelter-{index:03d}", f"Shelter {index:03d}")
        for index in range(1, shelters + 1)
    ]
    people += [
        ("volunteer", f"volunteer-{index:03d}", f"Volunteer {index:03d}")
        for index in range(1, volunteers + 1)
    ]
    return [
        {"role": role, "subject": subject, "label": name, "token": secrets.token_hex(24)}
        for role, subject, name in people
    ]


def wait_for_api(url: str, process: subprocess.Popen, seconds: float = 90) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise SystemExit("The API exited during startup. Is port 8080 already in use?")
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return
        except (OSError, urllib.error.URLError):
            time.sleep(0.5)
    raise SystemExit(f"The API did not become ready at {url}.")


def seed_demo(token: str, preset: str, seed: int) -> None:
    request = urllib.request.Request(
        "http://127.0.0.1:8080/api/v1/demo",
        data=json.dumps({"operation_id": "seed-demo", "preset": preset, "seed": seed}).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        if response.status != 201:
            raise SystemExit(f"Seeding the demo failed with HTTP {response.status}.")


def run_demo(preset: str, seed: int, open_browser: bool) -> None:
    """Run the API on in-memory storage, seed the fixture and serve the frontend."""
    if not PYTHON.exists():
        raise SystemExit("Run setup with --optimization first.")
    identities = demo_identities(shelters=3, volunteers=5)
    env = {key: value for key, value in os.environ.items() if not key.startswith("VITE_")}
    env.update(
        PYTHONPATH=str(ROOT / "backend"),
        WINTERGRID_DATABASE_MODE="local",
        WINTERGRID_STORAGE="memory",
        WINTERGRID_DEMO_AUTH="1",
        WINTERGRID_DEMO_TOKENS=json.dumps(
            {
                item["token"]: {"role": item["role"], "subject": item["subject"]}
                for item in identities
            }
        ),
        WINTERGRID_CORS_ORIGINS="http://127.0.0.1:5173",
        WINTERGRID_OPEN_METEO="0",
        WINTERGRID_OSRM_DEMO="0",
    )
    processes: list[subprocess.Popen] = []
    try:
        processes.append(
            subprocess.Popen(
                [str(PYTHON), "-m", "wintergrid.server"], cwd=ROOT / "backend", env=env
            )
        )
        wait_for_api("http://127.0.0.1:8080/api/v1/health", processes[0])
        seed_demo(identities[0]["token"], preset, seed)
        web_env = dict(env, VITE_DEMO_IDENTITIES=json.dumps(identities))
        node = shutil.which("node")
        vite = FRONTEND / "node_modules" / "vite" / "bin" / "vite.js"
        if node is None or not vite.exists():
            raise SystemExit("Install Node.js and run setup so the frontend dependencies exist.")
        # Start Vite directly so stopping the demo also stops the dev server on Windows.
        processes.append(
            subprocess.Popen(
                [node, str(vite), "--host", "127.0.0.1", "--strictPort"],
                cwd=FRONTEND,
                env=web_env,
            )
        )
        url = "http://127.0.0.1:5173/"
        print(
            f"\nWinterGrid demo is running at {url}\n"
            f"Synthetic '{preset}' scenario, seed {seed}, in-memory storage (reset on exit).\n"
            "Choose 'Sign in' and pick a demo persona. Press Ctrl+C to stop.\n",
            flush=True,
        )
        if open_browser:
            webbrowser.open(url)
        while all(process.poll() is None for process in processes):
            time.sleep(0.5)
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
        for process in processes:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("setup", help="install pinned development dependencies")
    setup.add_argument("--optimization", action="store_true", help="include pinned OR-Tools")
    setup.add_argument("--inventory", action="store_true", help="include the pinned DynamoDB SDK")
    commands.add_parser("api", help="serve the local API on port 8080")
    commands.add_parser("web", help="serve the frontend on port 5173")
    commands.add_parser("check", help="run all checks that do not need Docker")
    demo = commands.add_parser(
        "demo", help="run the seeded demo with in-memory storage (no Docker or tokens needed)"
    )
    demo.add_argument("--preset", default="small", choices=("small", "medium", "large"))
    demo.add_argument("--seed", type=int, default=42)
    demo.add_argument("--no-browser", action="store_true", help="do not open a browser tab")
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
    elif args.command == "demo":
        run_demo(args.preset, args.seed, open_browser=not args.no_browser)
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
