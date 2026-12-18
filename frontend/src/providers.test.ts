import { describe, expect, it } from "vitest";
import { freshness, roadLabel } from "./providers";

const value = { retrieved_at: "2026-12-17T06:00:00Z", expires_at: "2026-12-17T06:30:00Z" };

describe("provider provenance", () => {
  it("distinguishes disabled, missing, fresh, and expired snapshots", () => {
    expect(freshness(value, false, "2026-12-17T06:00:00Z")).toBe("Disabled");
    expect(freshness(null, true, "2026-12-17T06:00:00Z")).toBe("Unavailable");
    expect(freshness(value, true, "2026-12-17T05:59:00Z")).toBe("Stale");
    expect(freshness(value, true, "2026-12-17T06:00:00Z")).toBe("Fresh");
    expect(freshness(value, true, "2026-12-17T06:30:00Z")).toBe("Stale");
  });

  it("labels road, offline and mixed costs as estimates", () => {
    expect(roadLabel({ method: "osrm" })).toBe("OSRM road-network estimate");
    expect(roadLabel({ method: "haversine" })).toBe("Offline Haversine estimate");
    expect(roadLabel({ method: "mixed_matrix" })).toBe("Planning matrix estimate");
  });
});
