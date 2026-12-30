import { describe, expect, it } from "vitest";
import { _notScreenedReason, _rowAsOf } from "./policyView";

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
