import { describe, expect, it } from "vitest";
import { _drawdownText, _fmtComputed, _liveOverridesStatus, _signalState } from "./macroAlarmView";
import { _liveAsOfLabel } from "./liveMeta";

describe("rule C view helpers", () => {
  it("a signal with no as_of is missing, not off", () => {
    expect(_signalState({ fired: false, as_of: null })).toBe("missing");
    expect(_signalState({ fired: false, as_of: "2026-12-29" })).toBe("off");
    expect(_signalState({ fired: true, as_of: "2026-12-29" })).toBe("ON");
  });

  it("formats the computed timestamp", () => {
    expect(_fmtComputed("2026-12-30T01:55:05+00:00")).toBe("2026-12-30 01:55 UTC");
    expect(_fmtComputed(undefined)).toBe("—");
  });

  it("describes the live drawdown and flags a firing the snapshot missed", () => {
    const d = { ticker: "VTI", drawdownPct: -4.26, fired: false, thresholdPct: -20, last: 300.1, high52w: 313.45, closeDate: "2026-12-29" };
    expect(_drawdownText(d)).toBe("-4.3% (VTI 300.10 vs 52-wk high 313.45, close 2026-12-29)");
    expect(_liveOverridesStatus(d, "OK")).toBe(false);
    expect(_liveOverridesStatus({ ...d, fired: true }, "INCOMPLETE")).toBe(true);
    expect(_liveOverridesStatus({ ...d, fired: true }, "REVIEW")).toBe(false);
  });
});

describe("_liveAsOfLabel", () => {
  const now = new Date("2026-12-29T15:00:00");
  it("shows time only for today and marks stale copies", () => {
    expect(_liveAsOfLabel({ asOf: new Date("2026-12-29T10:31:00").toISOString(), cache: "hit" }, now)).toMatch(/^as of \d/);
    expect(_liveAsOfLabel({ asOf: new Date("2026-12-26T10:31:00").toISOString(), cache: "stale" }, now)).toMatch(/Dec.*26.*stale, upstream failing$/);
    expect(_liveAsOfLabel({}, now)).toBe("");
  });
});
