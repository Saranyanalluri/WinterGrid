"""Local SAM verification and explicitly gated deployment operations."""

import argparse
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "infra/template.json"
ARTIFACTS = ROOT / "test-results/lambda"
IMAGE = "wintergrid-lambda:local"
INTEGRATION_IMAGE = "wintergrid-lambda:integration"


def run(*args, capture=False, env=None, log=None):
    # The Windows SAM installer exposes sam.cmd, which CreateProcess does not
    # find from the extensionless command name.
    executable = shutil.which(args[0], path=env.get("PATH") if env else None) or args[0]
    command = (executable, *args[1:])
    if log is not None:
        with subprocess.Popen(
            command,
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
        ) as process:
            for line in process.stdout:
                log.write(line)
                log.flush()
                print(line, end="", flush=True)
            code = process.wait()
        if code:
            raise subprocess.CalledProcessError(code, command)
        return None
    return subprocess.run(
        command, cwd=ROOT, check=True, text=True, capture_output=capture, env=env
    ).stdout


def validate_template():
    template = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    resources = template["Resources"]
    names = resources.keys() | template["Parameters"].keys()
    conditions = template["Conditions"]

    def validate(value):
        if isinstance(value, list):
            for child in value:
                validate(child)
        elif isinstance(value, dict):
            for key, child in value.items():
                if key == "Ref" and child not in names and not child.startswith("AWS::"):
                    raise ValueError(f"unknown Ref {child}")
                if key == "Fn::GetAtt" and child[0] not in resources:
                    raise ValueError(f"unknown GetAtt {child[0]}")
                if key == "Fn::If" and child[0] not in conditions:
                    raise ValueError(f"unknown condition {child[0]}")
                if key == "Fn::Sub" and isinstance(child, str):
                    for symbol in re.findall(r"\$\{([^}]+)}", child):
                        base = symbol.split(".")[0]
                        if base not in names and not base.startswith("AWS::"):
                            raise ValueError(f"unknown substitution {symbol}")
                validate(child)

    validate(template)
    api = resources["Api"]["Properties"]
    worker = resources["Worker"]["Properties"]
    table = resources["OperationsTable"]["Properties"]
    assert template["Transform"] == "AWS::Serverless-2016-10-31"
    assert api["Environment"]["Variables"]["WINTERGRID_DEMO_AUTH"] == "0"
    assert worker["Architectures"] == ["x86_64"] and "Events" not in worker
    assert worker["Timeout"] < 300 and "ReservedConcurrentExecutions" in worker
    assert all("/run" not in event["Properties"]["Path"] for event in api["Events"].values())
    assert "Auth" not in api["Events"]["Protected"]["Properties"]
    gateway = resources["HttpApi"]["Properties"]
    auth = gateway["Auth"]
    assert auth["DefaultAuthorizer"] == "Oidc"
    jwt = auth["Authorizers"]["Oidc"]
    assert jwt["AuthorizationScopes"] == [{"Ref": "JwtScope"}]
    for name in ("Issuer", "Audience", "Scope"):
        assert api["Environment"]["Variables"][f"WINTERGRID_JWT_{name.upper()}"] == {
            "Ref": f"Jwt{name}"
        }
    assert gateway["DefaultRouteSettings"] == {
        "ThrottlingRateLimit": 30,
        "ThrottlingBurstLimit": 60,
    }
    assert gateway["CorsConfiguration"]["AllowOrigins"] == {"Ref": "CorsOrigins"}
    assert "AllowCredentials" not in gateway["CorsConfiguration"]
    for role in ("ApiRole", "WorkerRole", "RecoveryRole"):
        for policy in resources[role]["Properties"]["Policies"]:
            for statement in policy["PolicyDocument"]["Statement"]:
                assert isinstance(statement["Resource"], dict)
                assert all("*" not in action for action in statement["Action"])
                if "events:PutEvents" in statement["Action"]:
                    assert statement["Resource"] == {"Fn::GetAtt": ["Bus", "Arn"]}
                    assert statement["Condition"]["StringEquals"] == {
                        "events:source": "wintergrid.operations",
                        "events:detail-type": "OptimizationRequested",
                    }
                if "dynamodb:Query" in statement["Action"]:
                    assert role == "RecoveryRole"
                    assert statement["Resource"] == {
                        "Fn::Sub": "${OperationsTable.Arn}/index/operation-due"
                    }
    assert table["BillingMode"] == "PAY_PER_REQUEST"
    assert table["GlobalSecondaryIndexes"][0]["IndexName"] == "operation-due"
    print(f"Local template structure and references verified ({len(resources)} resources).")


def local_validate():
    validate_template()
    if shutil.which("sam") is None:
        print("SAM CLI unavailable. SAM lint validation was not run.")
        return
    env = os.environ.copy()
    # Template validation does not require account credentials.
    env.update(
        AWS_ACCESS_KEY_ID="wintergridlocal",
        AWS_SECRET_ACCESS_KEY="wintergridlocal",
        AWS_SESSION_TOKEN="",
        AWS_DEFAULT_REGION="us-east-1",
        AWS_EC2_METADATA_DISABLED="true",
        SAM_CLI_TELEMETRY="0",
    )
    run("sam", "validate", "--lint", "--template-file", str(TEMPLATE), env=env)


def sam_build(build_dir):
    if shutil.which("sam") is None:
        raise SystemExit("SAM CLI unavailable. SAM build was not run.")
    build_dir = build_dir.resolve()
    build_dir.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update(DOCKER_DEFAULT_PLATFORM="linux/amd64", SAM_CLI_TELEMETRY="0")
    run(
        "sam",
        "build",
        "--use-buildkit",
        "--template-file",
        str(TEMPLATE),
        "--build-dir",
        str(build_dir),
        env=env,
    )


def docker_build(tag, target, *, no_cache=False, log=None):
    run(
        "docker",
        "build",
        *(("--no-cache",) if no_cache else ()),
        "--platform",
        "linux/amd64",
        "--target",
        target,
        "--file",
        "infra/Dockerfile",
        "--tag",
        tag,
        ".",
        log=log,
    )


def measure_image():
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    descriptor = json.loads(run("docker", "image", "inspect", IMAGE, capture=True))[0]
    if (descriptor["Os"], descriptor["Architecture"]) != ("linux", "amd64"):
        raise ValueError("Lambda artifact is not Linux amd64")
    archive = ARTIFACTS / "wintergrid-linux-amd64.tar.gz"
    process = subprocess.Popen(("docker", "image", "save", IMAGE), stdout=subprocess.PIPE, cwd=ROOT)
    with process, gzip.open(archive, "wb", compresslevel=6) as compressed:
        shutil.copyfileobj(process.stdout, compressed)
        if process.wait():
            raise RuntimeError("docker image save failed")
    report = {
        "image_id": descriptor["Id"],
        "uncompressed_docker_image_bytes": descriptor["Size"],
        "compressed_docker_save_bytes": archive.stat().st_size,
    }
    (ARTIFACTS / "sizes.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))


def native(*, no_cache=False):
    docker_build(IMAGE, "lambda", no_cache=no_cache)
    measure_image()
    run(
        "docker",
        "run",
        "--rm",
        "--platform",
        "linux/amd64",
        "--entrypoint",
        "python",
        IMAGE,
        "-m",
        "wintergrid.cloud.native",
    )


def linux_integration(log_file=None):
    database = run("docker", "compose", "ps", "-q", "dynamodb", capture=True).strip()
    if not database:
        raise SystemExit("Start DynamoDB Local with docker compose up -d dynamodb.")
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
    with log_file.open("w", encoding="utf-8") if log_file else nullcontext() as log:
        docker_build(INTEGRATION_IMAGE, "integration", log=log)
        run(
            "docker",
            "run",
            "--rm",
            "--platform",
            "linux/amd64",
            "--network",
            f"container:{database}",
            "-e",
            "WINTERGRID_RUN_DYNAMODB_TESTS=1",
            "-e",
            "WINTERGRID_DYNAMODB_ENDPOINT=http://127.0.0.1:8000",
            INTEGRATION_IMAGE,
            "-q",
            "backend/tests/test_cloud.py",
            "--basetemp",
            "/tmp/wintergrid-cloud",
            log=log,
        )


def cloud_change(args):
    if not args.execute:
        raise SystemExit("Supply --execute only after separately authorizing this AWS change.")
    if not re.fullmatch(r"[0-9]{12}", args.expected_account):
        raise SystemExit("Expected account must be a 12-digit AWS account ID.")
    if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9-]{0,44}", args.stack):
        raise SystemExit("Stack name must start with a letter and contain at most 45 characters.")
    actual = run(
        "aws",
        "sts",
        "get-caller-identity",
        "--profile",
        args.profile,
        "--query",
        "Account",
        "--output",
        "text",
        capture=True,
    ).strip()
    if actual != args.expected_account:
        raise SystemExit("AWS profile is authenticated to a different account.")
    common = ("--stack-name", args.stack, "--region", args.region, "--profile", args.profile)
    if args.command == "deploy":
        run(
            "sam",
            "deploy",
            "--template-file",
            str(args.template.resolve()),
            "--config-file",
            str(args.config.resolve()),
            "--config-env",
            args.config_env,
            "--capabilities",
            "CAPABILITY_IAM",
            "--confirm-changeset",
            *common,
        )
    elif args.command == "teardown":
        run("sam", "delete", *common)
    else:
        seed_stack(args)


def seed_stack(args):
    """Initialize one synthetic layout from an explicitly authorized operator profile."""
    sys.path.insert(0, str(ROOT / "backend"))
    import boto3
    from botocore.config import Config
    from wintergrid.api.application import Application
    from wintergrid.api.schemas import Demo
    from wintergrid.inventory.dynamo import DynamoRepository
    from wintergrid.inventory.settings import DynamoSettings

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    config = Config(ignore_configured_endpoint_urls=True)
    if (
        session.client("sts", config=config).get_caller_identity()["Account"]
        != args.expected_account
    ):
        raise SystemExit("SDK account does not match the expected AWS account.")
    stack = session.client("cloudformation", config=config).describe_stacks(StackName=args.stack)
    outputs = {item["OutputKey"]: item["OutputValue"] for item in stack["Stacks"][0]["Outputs"]}
    settings = DynamoSettings(
        mode="cloud", table=outputs["OperationsTableName"], region=args.region, endpoint=None
    )
    repository = DynamoRepository(settings, sdk_client=session.client("dynamodb", config=config))
    app = Application(repository, 1, 1)
    result = app.initialize(Demo(operation_id="operator-seed", seed=args.seed))
    print(result.model_dump_json())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="command", required=True)
    actions.add_parser("validate")
    actions.add_parser("integration").add_argument("--log-file", type=Path)
    actions.add_parser("sam-build").add_argument(
        "--build-dir", type=Path, default=ARTIFACTS / "sam"
    )
    build = actions.add_parser("build")
    build.add_argument("--no-cache", action="store_true", help="refresh Debian security packages")
    for name in ("deploy", "teardown", "seed-demo"):
        command = actions.add_parser(name)
        command.add_argument("--execute", action="store_true")
        command.add_argument("--expected-account", required=True)
        command.add_argument("--stack", required=True)
        command.add_argument("--region", required=True)
        command.add_argument("--profile", required=True)
        if name == "deploy":
            command.add_argument("--template", type=Path, required=True)
            command.add_argument("--config", type=Path, required=True)
            command.add_argument("--config-env", default="default")
        if name == "seed-demo":
            command.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if args.command == "validate":
        local_validate()
    elif args.command == "sam-build":
        sam_build(args.build_dir)
    elif args.command == "build":
        native(no_cache=args.no_cache)
    elif args.command == "integration":
        linux_integration(args.log_file)
    else:
        cloud_change(args)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        if error.stderr:
            print(error.stderr, file=sys.stderr, end="")
        print(f"{Path(error.cmd[0]).name} exited with status {error.returncode}.", file=sys.stderr)
        raise SystemExit(error.returncode) from None
