"""Run P13 offline planning benchmarks and DynamoDB Local disruption benchmarks."""

import argparse
import csv
import json
import os
import platform
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

from .report import chart, summarize
from .runner import compare_planning, compare_replanning


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def execute(output):
    protocol = json.loads(Path(__file__).with_name("protocol.json").read_text(encoding="utf-8-sig"))
    environment = {
        "started_at": datetime.now(UTC).isoformat(),
        "platform": platform.platform(),
        "cpu": platform.processor(),
        "logical_processors": os.cpu_count(),
        "python": platform.python_version(),
        "ortools": version("ortools"),
        "boto3": version("boto3"),
    }
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / "session.json", {"protocol": protocol, "environment": environment})
    rows = []
    for seed in protocol["seeds"]:
        for workload in protocol["workloads"]:
            print(f"Planning {workload}, seed {seed}", flush=True)
            rows.extend(compare_planning(protocol, workload, seed))
        for workload in protocol["replanning_workloads"]:
            print(f"Replanning {workload}, seed {seed}", flush=True)
            rows.extend(compare_replanning(protocol, workload, seed))
    write_json(
        output / "raw.json", {"protocol": protocol, "environment": environment, "rows": rows}
    )
    cols = sorted({key for row in rows for key in row})
    with (output / "raw.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=cols)
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    key: json.dumps(value) if isinstance(value, (list, dict)) else value
                    for key, value in row.items()
                }
            )
    summary = summarize(rows)
    write_json(
        output / "report.json",
        {
            "version": protocol["version"],
            "classification": protocol["classification"],
            "seeds": protocol["seeds"],
            "travel": protocol["travel"],
            "environment": environment,
            "run_count": len(rows),
            "summary": summary,
        },
    )
    for comparison, stem, title in (
        ("end-to-end", "planning", "Allocation and routing"),
        ("disruption", "disruptions", "Static, full and incremental replanning"),
        ("fixed-allocations", "transport", "Transport scarcity with fixed allocations"),
    ):
        (output / f"{stem}.svg").write_text(chart(summary, comparison, title), encoding="utf-8")
    errors = sum(
        row.get("validated") is False or row["disposition"] == "initial_setup_failed"
        for row in rows
    )
    print(f"Exported {len(rows)} attempts, {errors} execution or validation errors.", flush=True)
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    raise SystemExit(1 if execute(args.output) else 0)


if __name__ == "__main__":
    main()
