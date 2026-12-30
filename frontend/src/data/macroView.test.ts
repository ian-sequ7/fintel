import { describe, expect, it } from "vitest";
import { formatChange, formatPercentile, formatValue, stripIndicators } from "./macroView";
import type { MacroIndicator } from "./types";

const base: MacroIndicator = {
  id: "X", name: "x", unit: "%", value: 4.25, date: "2026-12-28", change3m: 0.25,
  direction: "up", percentile10y: 81, status: "context", note: "", source: "FRED", sourceUrl: "u",
};

describe("macroView", () => {
  it("arrow is the 3-month direction, never styling", () => {
    expect(formatChange(base)).toBe("3m ↑ +0.25pt");
    expect(formatChange({ ...base, direction: "down", change3m: -1 })).toBe("3m ↓ -1pt");
    expect(formatChange({ ...base, direction: "none", change3m: null })).toBe("3m –");
    expect(formatChange({ ...base, unit: "Index", change3m: 3, change3mPct: 2.4 })).toBe("3m ↑ +2.4%");
  });
  it("shows a range display and flags short percentile history", () => {
    expect(formatValue({ ...base, display: "4.00–4.25" })).toBe("4.00–4.25%");
    expect(formatPercentile(base)).toBe("81st");
    expect(formatPercentile({ ...base, percentileYears: 3.1 })).toBe("81st (3.1y)");
    expect(formatPercentile({ ...base, percentile10y: null })).toBe("–");
  });
  it("strip keeps configured order and skips absent series", () => {
    const out = stripIndicators([{ ...base, id: "DGS10" }, { ...base, id: "FEDTARGET" }]);
    expect(out.map((i) => i.id)).toEqual(["FEDTARGET", "DGS10"]);
  });
});

describe("ordinals and units (F15)", () => {
  it("uses real ordinal suffixes", async () => {
    const { _ordinal } = await import("./macroView");
    expect([1, 2, 3, 4, 11, 12, 13, 21, 22, 72, 91, 100, 111].map(_ordinal)).toEqual([
      "1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "72nd", "91st", "100th", "111th",
    ]);
  });
  it("absolute changes show the series unit", () => {
    const tb = { ...base, unit: "Millions USD", change3m: -31440, change3mPct: null, direction: "down" as const };
    expect(formatChange(tb)).toBe("3m ↓ -31,440 Millions USD");
  });
});
