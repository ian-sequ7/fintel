import { describe, expect, it } from "vitest";
import { _scheduledRuns, _snapshotFreshness } from "./freshness";

describe("snapshot freshness vs the CI schedule (F8)", () => {
  it("lists weekday runs only", () => {
    // Monday 2026-12-28 10:00 UTC: latest runs are Friday 21:00 and 14:30
    const runs = _scheduledRuns(new Date("2026-12-28T10:00:00Z"), 2).map((d) => d.toISOString());
    expect(runs).toEqual(["2026-12-25T21:00:00.000Z", "2026-12-25T14:30:00.000Z"]);
  });

  it("a 5h-old snapshot from the latest run is fresh, not red", () => {
    expect(_snapshotFreshness(new Date("2026-12-30T01:55:03Z"), new Date("2026-12-30T07:00:00Z"))).toBe("fresh");
  });

  it("Friday evening data is still fresh on Monday morning", () => {
    expect(_snapshotFreshness(new Date("2026-12-25T21:30:00Z"), new Date("2026-12-28T12:00:00Z"))).toBe("fresh");
  });

  it("missing one run is stale, two is old", () => {
    const now = new Date("2026-12-30T22:00:00Z"); // runs: 12-30 21:00, 12-30 14:30, 12-29 21:00
    expect(_snapshotFreshness(new Date("2026-12-30T15:00:00Z"), now)).toBe("stale");
    expect(_snapshotFreshness(new Date("2026-12-29T21:30:00Z"), now)).toBe("old");
  });
});
