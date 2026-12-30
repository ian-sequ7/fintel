import { describe, expect, it } from "vitest";
import { _finFlag, _nearMisses, _notScreenedReason, _rowAsOf } from "./policyView";

const st = {
  stage2: 300,
  maxStage2: 300,
  droppedByCap: ["AVGO", "V"],
  droppedByCapUnknownGrowth: ["V"],
  belowGrowth: ["KO"],
  secondaryClassesSkipped: ["GOOG"],
};

describe("_notScreenedReason", () => {
  it("gives the real reason per ticker", () => {
    expect(_notScreenedReason("v", st)).toMatch(/over the full-check cap of 300 names \(revenue growth unknown/);
    expect(_notScreenedReason("AVGO", st)).toMatch(/cap of 300 names\. No verdict/);
    expect(_notScreenedReason("KO", st)).toMatch(/below the 15%/);
    expect(_notScreenedReason("GOOG", st)).toMatch(/another share class/);
    expect(_notScreenedReason("XYZ", st)).toMatch(/Not in the screening universe/);
  });

  it("never claims a market-cap or growth failure without per-ticker data", () => {
    const r = _notScreenedReason("TSM", { universe: 927, stage2: 300 });
    expect(r).not.toMatch(/needs market cap/);
    expect(r).toMatch(/or over the full-check cap/);
  });
});

describe("_rowAsOf", () => {
  it("dates a stale row by when it was really computed", () => {
    expect(_rowAsOf({ stale: true, staleSince: "2026-12-20T21:00:00+00:00" }, "2026-12-30T01:55:03")).toBe("2026-12-20");
    expect(_rowAsOf({}, "2026-12-30T01:55:03")).toBe("2026-12-30");
  });
});

describe("_nearMisses (U6)", () => {
  const ck = (o: Record<string, string>) => Object.entries(o).map(([code, result]) => ({ code, result }));
  it("keeps FAIL rows that miss exactly one required gate", () => {
    const rows = [
      { ticker: "BLK", verdict: "FAIL", checks: ck({ D1: "PASS", G1: "PASS", G2: "PASS", G3: "PASS", G4: "FAIL", G5: "PASS", G6: "PASS" }) },
      { ticker: "TWO", verdict: "FAIL", checks: ck({ G1: "FAIL", G2: "PASS", G4: "FAIL", G3: "PASS", G5: "PASS" }) },
      { ticker: "DATA", verdict: "FAIL", checks: ck({ D3: "FAIL", G4: "FAIL", G3: "PASS", G5: "PASS" }) },
      { ticker: "OPT", verdict: "FAIL", checks: ck({ G4: "FAIL", G3: "FAIL", G5: "FAIL", G6: "PASS" }) },
      { ticker: "OK", verdict: "PASS", checks: ck({ G4: "PASS" }) },
    ];
    expect(_nearMisses(rows)).toEqual([{ ticker: "BLK", failing: ["G4"] }]);
  });
  it("reads the financial-company flag", () => {
    expect(_finFlag({ notes: ["x", "financial company (bank-like cash flows): ..."] })).toMatch(/^financial company/);
    expect(_finFlag({ notes: [] })).toBeUndefined();
  });
});
