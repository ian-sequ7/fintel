import { describe, expect, it } from "vitest";
import { _daysToEarnings, _keyStatsOverlay, _returnFromBars, _secRevenueGrowth } from "./keyStatsView";
import type { LiveBar, LiveQuote, LiveStats } from "./live";

function bars(days: number, start = 100, step = 1): LiveBar[] {
  const t0 = Date.parse("2026-01-01");
  return Array.from({ length: days }, (_, i) => ({
    time: new Date(t0 + i * 86_400_000).toISOString().slice(0, 10),
    open: null, high: null, low: null, volume: null,
    close: start + i * step,
  }));
}

const stats = {
  source: "Yahoo", asOf: "2026-12-29T15:00:00Z", cache: "miss",
  marketCap: 1202853249024, trailingPE: 50, forwardPE: 30, pegRatio: 1.47, priceToBook: 40, trailingEps: 20, forwardEps: 25,
  dividendYieldPct: 0.6, beta: 0.4, shortPercentOfFloatPct: 1, nextEarningsDate: "2027-02-05",
  avgVolume: 2830366, profitMargin: 0.31898, fiftyTwoWeekHigh: 1475.25, fiftyTwoWeekLow: 850.51,
} as unknown as LiveStats;
const quote = { price: 1327.73, previousClose: 1323.58, volume: 1415183, avgVolume: null, marketCap: null, yearHigh: null } as unknown as LiveQuote;

describe("key stats overlay (F2/U5)", () => {
  it("fills every cell that used to stay blank", () => {
    const { values } = _keyStatsOverlay(stats, quote, bars(400));
    for (const id of ["marketCap", "prevClose", "volume", "avgVolume", "relVolume", "profitMargin", "high52", "low52", "fromHigh", "ret1m", "ret3m", "ret6m", "ret1y"]) {
      expect(values[id], id).toBeDefined();
      expect(values[id], id).not.toBe("—");
    }
    expect(values.profitMargin).toBe("31.90%");
    expect(values.fromHigh).toBe("\u221210.00%");
  });

  it("computes returns from daily bars and refuses short history", () => {
    expect(_returnFromBars(bars(400), 365)).toBeCloseTo(((499 / 134) - 1) * 100, 5);
    expect(_returnFromBars(bars(20), 365)).toBeNull();
  });

  it("revenue growth comes from the SEC shard's same fiscal quarter a year earlier", () => {
    const q = { periods: ["2025-11-02", "2026-02-01", "2026-05-03", "2026-08-02", "2026-11-01"], lines: { revenue: [18015e6, 19311e6, 22187e6, 29591e6, 35442e6] }, tags: {} };
    expect(_secRevenueGrowth(q)).toMatchObject({ value: "+96.7%", tone: "up", period: "2026-11-01" });
    expect(_secRevenueGrowth(null).value).toBe("—");
  });
});

describe("_daysToEarnings (U15)", () => {
  it("counts days to the next report and ignores past dates", () => {
    const now = new Date("2026-12-30T15:00:00Z");
    expect(_daysToEarnings("2027-01-27", now)).toBe(28);
    expect(_daysToEarnings("2026-12-30", now)).toBe(0);
    expect(_daysToEarnings("2026-12-01", now)).toBeNull();
    expect(_daysToEarnings(null, now)).toBeNull();
  });
});
