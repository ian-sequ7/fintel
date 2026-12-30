import { describe, expect, it } from "vitest";
import { _insiderBreakdown } from "./insiderView";
import type { SecInsiderRow } from "./sec-types";

const row = (o: Partial<SecInsiderRow>): SecInsiderRow => ({
  transaction_date: "2026-12-01", transaction_code: "S", shares_change: -100, transaction_price: 10,
  acquired_disposed: "D", shares_after: 0, name: "A", title: "", accession: "x", is10b5_1: false, filed: "2026-12-02", ...o,
});

describe("_insiderBreakdown (U18)", () => {
  it("splits 10b5-1 plan sales from discretionary sales", () => {
    // MSFT: Numoto discretionary $2.66M, five Hood plan sales.
    const rows = [row({ name: "Numoto", shares_change: -5000, transaction_price: 531 }), ...Array.from({ length: 5 }, () => row({ name: "Hood", is10b5_1: true }))];
    const b = _insiderBreakdown(rows);
    expect([b.discretionarySells, b.planSells]).toEqual([1, 5]);
    expect(b.discretionarySellValue).toBe(2_655_000);
  });
  it("flags cluster buys: 3+ insiders within 30 days", () => {
    const buy = (name: string, d: string) => row({ transaction_code: "P", name, transaction_date: d, shares_change: 10 });
    expect(_insiderBreakdown([buy("A", "2026-11-01"), buy("B", "2026-11-10"), buy("C", "2026-11-25")]).clusterBuy).toBe(true);
    expect(_insiderBreakdown([buy("A", "2026-09-01"), buy("B", "2026-11-10"), buy("C", "2026-11-25")]).clusterBuy).toBe(false);
    expect(_insiderBreakdown([buy("A", "2026-11-01"), buy("A", "2026-11-02"), buy("B", "2026-11-03")]).clusterBuy).toBe(false);
  });
});
