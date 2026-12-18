import { describe, expect, it } from "vitest";
import type { Schemas } from "./api/contract";
import { benchmarkGroups } from "./benchmarks";

const group = (
  comparison: Schemas["BenchmarkGroup"]["comparison"], workload: string, event: string | null, method: string,
): Schemas["BenchmarkGroup"] => ({
  comparison, workload, event, method, runs: 2, validated: 2, dispositions: {},
  allocation_statuses: {}, routing_statuses: {}, stats: {},
});

describe("benchmark analytics filters", () => {
  it("keeps paired methods in a selected workload and disruption", () => {
    const report: Schemas["BenchmarkReport"] = {
      version: "p13-v1", classification: "synthetic", travel: "Offline", seeds: [42, 91],
      environment: {}, run_count: 8, summary: [
        group("end-to-end", "small", null, "fifo"),
        group("disruption", "small", "road-closure", "static"),
        group("disruption", "small", "road-closure", "full"),
        group("disruption", "small", "volunteer-withdrawal", "incremental"),
      ],
    };
    expect(benchmarkGroups(report, "disruption", "small", "road-closure").map((row) => row.method))
      .toEqual(["static", "full"]);
    expect(benchmarkGroups(report, "end-to-end", "large", "")).toEqual([]);
  });
});
