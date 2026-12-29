import { describe, expect, it } from "vitest";
import {
  DASH,
  changeText,
  fmtCap,
  fmtCount,
  fmtFracPct,
  fmtMultiple,
  fmtNum,
  fmtPct,
  fmtPrice,
  fmtSigned,
  fundAnchor,
  fundHoldings,
} from "./stockView";
import type { SmartMoneyV2 } from "./types";

describe("formatters", () => {
  it("use a dash for missing or non-finite values, never 0", () => {
    for (const f of [fmtCap, fmtCount, fmtPrice, fmtNum, fmtPct, fmtFracPct, fmtSigned, fmtMultiple]) {
      expect(f(null)).toBe(DASH);
      expect(f(undefined)).toBe(DASH);
      expect(f(Number.NaN)).toBe(DASH);
    }
  });

  it("fmtCap scales", () => {
    expect(fmtCap(3.5e12)).toBe("$3.50T");
    expect(fmtCap(1.234e9)).toBe("$1.23B");
    expect(fmtCap(5e6)).toBe("$5.00M");
    expect(fmtCap(2500)).toBe("$2.50K");
    expect(fmtCap(12.3)).toBe("$12.30");
  });

  it("fmtCount scales without currency", () => {
    expect(fmtCount(1.5e9)).toBe("1.50B");
    expect(fmtCount(999)).toBe("999");
  });

  it("percent helpers differ in input scale", () => {
    expect(fmtPct(2.25)).toBe("2.25%");
    expect(fmtFracPct(0.074)).toBe("7.40%");
  });

  it("fmtSigned uses a true minus sign", () => {
    expect(fmtSigned(1.5, 1, "%")).toBe("+1.5%");
    expect(fmtSigned(-1.5, 1, "%")).toBe("−1.5%");
    expect(fmtSigned(0)).toBe("+0.00");
  });

  it("price, number, multiple", () => {
    expect(fmtPrice(12)).toBe("$12.00");
    expect(fmtNum(1.23456, 3)).toBe("1.235");
    expect(fmtMultiple(18.456)).toBe("18.46x");
  });

  it("fundAnchor and changeText", () => {
    expect(fundAnchor(1067983)).toBe("fund-1067983");
    expect(changeText("ADDED", 19.4)).toBe("ADDED +19%");
    expect(changeText("TRIMMED", -6)).toBe("TRIMMED −6%");
    expect(changeText("ADDED", null)).toBe("ADDED");
    expect(changeText("SOLD_OUT", null)).toBe("SOLD OUT");
  });
});

describe("fundHoldings", () => {
  const pos = (ticker: string, value: number) => ({
    ticker,
    shares: 10,
    value,
    weightPct: 5,
    change: "UNCHANGED" as const,
    changePct: null,
    sharesPrev: 10,
  });
  const sm = {
    funds: [
      { name: "Stale Big", cik: 1, period: "2026-06-30", stale: true, positions: [pos("AAPL", 900)] },
      { name: "Fresh Small", cik: 2, period: "2026-09-30", stale: false, positions: [pos("AAPL", 100)] },
      { name: "Fresh Big", cik: 3, period: "2026-09-30", stale: false, positions: [pos("AAPL", 500), pos("MSFT", 1)] },
      { name: "Other", cik: 4, period: "2026-09-30", stale: false, positions: [pos("MSFT", 50)] },
    ],
  } as unknown as SmartMoneyV2;

  it("keeps only funds holding the ticker, fresh first then by value", () => {
    expect(fundHoldings(sm, "AAPL").map((r) => r.fund)).toEqual(["Fresh Big", "Fresh Small", "Stale Big"]);
  });

  it("handles missing smart money", () => {
    expect(fundHoldings(undefined, "AAPL")).toEqual([]);
  });
});
