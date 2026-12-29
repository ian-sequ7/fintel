import { describe, expect, it } from "vitest";
import { computeIndicators, relTime, rsi, safeHttpUrl, sma } from "./liveIndicators";

describe("sma", () => {
  it("is null during warm-up then the rolling mean", () => {
    expect(sma([1, 2, 3, 4, 5], 3)).toEqual([null, null, 2, 3, 4]);
  });
});

describe("rsi", () => {
  it("matches Wilder by hand on a 4-period series", () => {
    // diffs: +1 +1 -1 +1 ; seed avg gain 3/4, avg loss 1/4 -> RS 3 -> RSI 75
    // next diff -2: gain = 0.75*3/4 = 0.5625, loss = (0.25*3 + 2)/4 = 0.6875 -> RSI = 100 - 100/(1+0.5625/0.6875)
    const out = rsi([10, 11, 12, 11, 12, 10], 4);
    expect(out.slice(0, 4)).toEqual([null, null, null, null]);
    expect(out[4]).toBeCloseTo(75, 10);
    expect(out[5]).toBeCloseTo(100 - 100 / (1 + 0.5625 / 0.6875), 10);
  });

  it("is 100 when there are no losses and null when too short", () => {
    expect(rsi([1, 2, 3, 4], 3)[3]).toBe(100);
    expect(rsi([1, 2, 3], 3)).toEqual([null, null, null]);
  });
});

describe("computeIndicators", () => {
  const closes = Array.from({ length: 40 }, (_, i) => 100 + i);

  it("aligns every series with closes", () => {
    const ind = computeIndicators(closes);
    for (const s of Object.values(ind)) expect(s).toHaveLength(closes.length);
  });

  it("Bollinger on a linear ramp: middle is SMA20, band half-width is 2 * population sd", () => {
    const ind = computeIndicators(closes);
    expect(ind.bbMiddle[18]).toBeNull();
    // window 100..119: mean 109.5, population variance (20^2 - 1)/12 = 33.25
    expect(ind.bbMiddle[19]).toBeCloseTo(109.5, 10);
    const sd = Math.sqrt(33.25);
    expect(ind.bbUpper[19]).toBeCloseTo(109.5 + 2 * sd, 10);
    expect(ind.bbLower[19]).toBeCloseTo(109.5 - 2 * sd, 10);
  });

  it("MACD on a linear ramp: first value at index 25, fast EMA minus slow EMA", () => {
    const ind = computeIndicators(closes);
    expect(ind.macdLine[24]).toBeNull();
    // SMA-seeded EMA on a ramp of slope 1 lags by a constant after seeding; verify by direct recursion
    const ema = (p: number) => {
      const k = 2 / (p + 1);
      let prev = closes.slice(0, p).reduce((a, b) => a + b, 0) / p;
      const out: (number | null)[] = new Array(closes.length).fill(null);
      out[p - 1] = prev;
      for (let i = p; i < closes.length; i++) {
        prev = closes[i] * k + prev * (1 - k);
        out[i] = prev;
      }
      return out as number[];
    };
    const f = ema(12);
    const s = ema(26);
    expect(ind.macdLine[25]).toBeCloseTo(f[25] - s[25], 10);
    expect(ind.macdLine[39]).toBeCloseTo(f[39] - s[39], 10);
    // signal needs 9 MACD values: first at 25 + 8 = 33; histogram = macd - signal
    expect(ind.macdSignal[32]).toBeNull();
    expect(ind.macdSignal[33]).not.toBeNull();
    expect(ind.macdHistogram[33]).toBeCloseTo((ind.macdLine[33] as number) - (ind.macdSignal[33] as number), 10);
  });

  it("SMA50/200 stay null on short input", () => {
    const ind = computeIndicators(closes);
    expect(ind.sma50.every((v) => v === null)).toBe(true);
    expect(ind.sma200.every((v) => v === null)).toBe(true);
  });
});

describe("safeHttpUrl", () => {
  it("accepts http and https and normalizes", () => {
    expect(safeHttpUrl("https://example.com")).toBe("https://example.com/");
    expect(safeHttpUrl("http://example.com/a?b=1")).toBe("http://example.com/a?b=1");
  });

  it.each(["javascript:alert(1)", "data:text/html,x", "ftp://x.com", "/relative", "not a url", "", null, undefined])(
    "rejects %s",
    (raw) => {
      expect(safeHttpUrl(raw as string | null | undefined)).toBeNull();
    },
  );
});

describe("relTime", () => {
  it("handles empty and invalid input", () => {
    expect(relTime(null)).toBe("");
    expect(relTime("garbage")).toBe("");
  });
});
