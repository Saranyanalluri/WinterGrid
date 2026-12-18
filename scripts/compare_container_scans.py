"""Summarize a Trivy image report or compare two reports without filtering findings."""

import argparse
import json
from collections import Counter
from pathlib import Path


def read_scan(path):
    report = json.loads(path.read_text(encoding="utf-8-sig"))
    metadata = report["Metadata"]
    if report.get("ArtifactType") != "container_image" or not metadata["ImageID"]:
        raise ValueError(f"{path} is not an identified Trivy container image report")
    findings = {}
    for result in report["Results"]:
        for item in result.get("Vulnerabilities") or ():
            version = item["InstalledVersion"]
            location = item.get("PkgPath", "").replace(f"-{version}.dist-info", ".dist-info")
            key = (result["Type"], item["PkgName"], item["VulnerabilityID"], location)
            findings.setdefault(key, []).append(
                {
                    "type": result["Type"],
                    "package": item["PkgName"],
                    "id": item["VulnerabilityID"],
                    "location": item.get("PkgPath"),
                    "severity": item["Severity"],
                    "version": version,
                    "fixed_version": item.get("FixedVersion"),
                    "status": item.get("Status"),
                }
            )
    return report, findings


def summarize(report, findings):
    rows = [row for group in findings.values() for row in group]
    return {
        "image_id": report["Metadata"]["ImageID"],
        "scanner": report.get("Trivy"),
        "created_at": report.get("CreatedAt"),
        "total": len(rows),
        "by_severity": dict(Counter(row["severity"] for row in rows)),
        "by_type": dict(Counter(row["type"] for row in rows)),
        "with_fixed_version": sum(bool(row["fixed_version"]) for row in rows),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path, nargs="?")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    prior, before = read_scan(args.before)
    output = {"before": summarize(prior, before), "after": None}
    if args.after:
        updated, after = read_scan(args.after)
        output["after"] = summarize(updated, after)
        output["same_image"] = output["before"]["image_id"] == output["after"]["image_id"]
        removed, retained, added = [], [], []
        for key in sorted(before.keys() | after.keys()):
            old_rows = before.get(key, [])
            new_rows = after.get(key, [])
            overlap = min(len(old_rows), len(new_rows))
            removed.extend(old_rows[overlap:])
            retained.extend(new_rows[:overlap])
            added.extend(new_rows[overlap:])
        output.update(not_reported_after=removed, still_reported=retained, newly_reported=added)
    text = json.dumps(output, indent=2) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
