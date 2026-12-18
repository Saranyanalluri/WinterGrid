"""Initialize DynamoDB Local, probe connectivity, and operate inventory upkeep."""

import argparse
import json
import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pydantic import TypeAdapter

from wintergrid.domain.common import UtcTimestamp

from .benchmark import run_contention
from .service import InventoryService
from .settings import DynamoSettings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="create the configured DynamoDB Local table")
    commands.add_parser("probe", help="list tables on DynamoDB Local")
    expire = commands.add_parser("expire", help="release due reservations")
    expire.add_argument("--at", help="UTC or offset-aware timestamp (default: now)")
    expire.add_argument("--limit", type=int, default=100)
    bench = commands.add_parser("benchmark", help="run contention against a fresh local-only table")
    bench.add_argument("--requests", type=int, default=100)
    bench.add_argument("--stock", type=int, default=37)
    bench.add_argument("--workers", type=int, help="concurrent workers (default: one per request)")
    bench.add_argument(
        "--processes", type=int, help="independent processes sharing one request wave"
    )
    bench.add_argument("--output", type=Path)
    args = parser.parse_args()

    from .dynamo import DynamoRepository

    settings = DynamoSettings.from_env()
    if args.command in {"init", "probe", "benchmark"} and settings.mode != "local":
        parser.error(f"{args.command} requires DynamoDB Local")
    if args.command == "benchmark":
        if args.processes is not None and args.workers is not None:
            parser.error("--processes and --workers are mutually exclusive")
        settings = replace(settings, table=f"wintergrid-p5-bench-{uuid4().hex}")
    try:
        repository = DynamoRepository(settings)
    except ImportError as error:
        parser.exit(2, f"Install backend/requirements-inventory.txt: {error}\n")
    if args.command == "init":
        repository.initialize_local_table()
        print(f"Ready: {settings.table}")
    elif args.command == "probe":
        print(json.dumps(repository.client.list_tables()["TableNames"]))
    elif args.command == "expire":
        at = TypeAdapter(UtcTimestamp).validate_python(args.at) if args.at else datetime.now(UTC)
        result = InventoryService(repository).expire(at, limit=args.limit)
        print(result.model_dump_json())
        return int(bool(result.pending))
    else:
        repository.initialize_local_table()
        try:
            if args.processes is None:
                result = run_contention(
                    repository, requests=args.requests, stock=args.stock, workers=args.workers
                )
            else:
                from .multiprocess import run_multiprocess

                result = run_multiprocess(repository, args.requests, args.stock, args.processes)
            result.update({"mode": "DynamoDB Local", "endpoint": settings.endpoint})
        finally:
            repository.client.delete_table(TableName=settings.table)
        payload = (json.dumps(result, indent=2) + "\n").encode("utf-8")
        if args.output:
            args.output.write_bytes(payload)
        sys.stdout.buffer.write(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
