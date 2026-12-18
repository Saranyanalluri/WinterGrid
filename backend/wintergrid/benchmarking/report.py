"""Render summaries and accessible standalone comparison charts."""

from collections import Counter, defaultdict
from html import escape
from statistics import median

SUMMARY_FIELDS = (
    "urgency_weighted_unmet",
    "covered",
    "requested",
    "critical_shelters_full",
    "critical_shelters_total",
    "fairness_bps",
    "travel_metres",
    "wall_seconds",
    "allocation_seconds",
    "routing_seconds",
    "replan_prepare_seconds",
    "assignment_changes",
    "protected_commitments",
    "capacity_violations",
    "deadline_violations",
    "atomic_actions",
)
LABELS = {
    "fifo": "FIFO",
    "nearest-first": "Nearest-first",
    "urgency-first": "Urgency-first",
    "wintergrid": "WinterGrid",
    "static": "Static",
    "full": "Full",
    "incremental": "Incremental",
    "split-lot-sensitivity": "Split-lot sensitivity",
    "require-all-diagnostic": "Require all",
}


def summarize(rows):
    groups = defaultdict(list)
    for row in rows:
        key = (row["comparison"], row["workload"], row.get("event"), row["method"])
        groups[key].append(row)
    summaries = []
    for (comparison, workload, event, method), group in groups.items():
        stats = {}
        for field in SUMMARY_FIELDS:
            measured = [row[field] for row in group if row.get(field) is not None]
            if measured:
                stats[field] = {
                    "count": len(measured),
                    "min": min(measured),
                    "median": median(measured),
                    "max": max(measured),
                }
        summaries.append(
            {
                "comparison": comparison,
                "workload": workload,
                "event": event,
                "method": method,
                "runs": len(group),
                "validated": sum(row.get("validated") is True for row in group),
                "dispositions": dict(Counter(row["disposition"] for row in group)),
                "allocation_statuses": dict(
                    Counter(row.get("allocation_status") or "not run" for row in group)
                ),
                "routing_statuses": dict(
                    Counter(row.get("routing_status") or "not run" for row in group)
                ),
                "stats": stats,
            }
        )
    return summaries


def chart(summaries, comparison, title):
    rows = [entry for entry in summaries if entry["comparison"] == comparison]
    height = 85 + 25 * len(rows)
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="{height}" '
        f'viewBox="0 0 1080 {height}" role="img" aria-labelledby="title description">',
        f'<title id="title">{escape(title)}</title>',
        '<desc id="description">Synthetic scenarios, median across frozen seeds. '
        "Lower values indicate less unmet demand or lower latency. "
        "Exact values are labelled.</desc>",
        f'<rect width="1080" height="{height}" fill="#fff"/>',
        '<g fill="#142536" font-family="sans-serif" font-size="12">',
        f'<text x="14" y="29" font-size="20" font-weight="bold">{escape(title)}</text>',
        '<text x="14" y="52">Synthetic data · Median across seeds · '
        "See summary for run status</text>",
    ]
    for index, row in enumerate(rows):
        y = 81 + 25 * index
        label = " / ".join(filter(None, (row["workload"], row["event"], LABELS[row["method"]])))
        svg.append(f'<text x="14" y="{y}">{escape(label)}</text>')
    for field, x, label in (
        ("urgency_weighted_unmet", 355, "Urgency-weighted unmet"),
        ("wall_seconds", 710, "Wall time (seconds)"),
    ):
        svg.append(f'<text x="{x}" y="53" font-weight="bold">{label}</text>')
        maximum = max((row["stats"].get(field, {}).get("median", 0) for row in rows), default=0)
        for index, row in enumerate(rows):
            value = row["stats"].get(field, {}).get("median")
            y = 81 + 25 * index
            if value is None:
                svg.append(f'<text x="{x}" y="{y}">Unavailable</text>')
                continue
            size = 265 * value / maximum if maximum else 0
            svg.append(
                f'<rect x="{x}" y="{y - 10}" width="{size:.2f}" height="12" fill="#17857a"/>'
            )
            number = f"{value:,.3f}" if field == "wall_seconds" else f"{value:,g}"
            svg.append(f'<text x="{x + size + 6:.1f}" y="{y}">{number}</text>')
    return "\n".join([*svg, "</g>", "</svg>", ""])
