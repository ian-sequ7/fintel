import { describe, expect, it } from "vitest";
import { _flagBadges, _unknownFlags } from "./growthFlagsView";
import type { GrowthFlags } from "./types";

const flags: GrowthFlags = {
  source: "SEC XBRL",
  asOf: "2026-09-30",
  acquired: { status: "FLAG", legs: [{ leg: "goodwill", detail: "goodwill +47%", asOf: "2026-09-30" }] },
  cyclicalPeak: { status: "UNKNOWN" },
};

describe("growth flag badges", () => {
  it("shows fired flags with values, source and date", () => {
    const [badge, ...rest] = _flagBadges(flags);
    expect(rest).toEqual([]);
    expect(badge.label).toBe("ACQUIRED");
    for (const part of ["goodwill +47%", "SEC XBRL", "2026-09-30", "Context only"]) expect(badge.tip).toContain(part);
  });
  it("lists undecided flags separately and tolerates older rows", () => {
    expect(_unknownFlags(flags)).toEqual(["CYCLICAL-PEAK"]);
    expect(_flagBadges(undefined)).toEqual([]);
    expect(_unknownFlags(undefined)).toEqual([]);
  });
});
