import { describe, expect, it } from "vitest";
import { _derivedRows } from "./financialsView";

describe("_derivedRows (U12)", () => {
  it("computes growth and margins per period (MSFT FY24-FY25 from the shard)", () => {
    const block = {
      periods: ["2024-06", "2025-06"],
      lines: { revenue: [245122, 281724], fcf: [74071, 71611], capex: [44477, 64551], grossProfit: [null, null] },
      tags: {},
    };
    const rows = Object.fromEntries(_derivedRows(block, false).map((r) => [r.key, r.values]));
    expect(rows.revGrowth[0]).toBeNull();
    expect(rows.revGrowth[1]).toBeCloseTo(14.93, 1);
    expect(rows.fcfMargin[1]).toBeCloseTo(25.42, 1);
    expect(rows.capexPct[1]).toBeCloseTo(22.91, 1);
    expect("grossMargin" in rows).toBe(false); // all-null rows are dropped
  });
});
