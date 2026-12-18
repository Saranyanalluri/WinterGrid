"""Run local DynamoDB benchmarks for P6 planning."""

import argparse
import json
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from wintergrid.inventory.dynamo import DynamoRepository
from wintergrid.inventory.settings import DynamoSettings
from wintergrid.scenarios import Preset

from .benchmark import compare_preset


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["benchmark"])
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    settings = DynamoSettings.from_env()
    if settings.mode != "local":
        parser.error("replanning benchmark requires DynamoDB Local")

    def factory():
        repo = DynamoRepository(replace(settings, table=f"wintergrid-p6-bench-{uuid4().hex}"))
        repo.initialize_local_table()
        return repo, lambda: repo.client.delete_table(TableName=repo.table)

    results = [
        compare_preset(preset, args.seed, factory)
        for preset in (Preset.SMALL, Preset.MEDIUM, Preset.LARGE)
    ]
    encoded = json.dumps(results, indent=2) + "\n"
    if args.output:
        args.output.write_bytes(encoded.encode())
    else:
        print(encoded, end="")


if __name__ == "__main__":
    main()
