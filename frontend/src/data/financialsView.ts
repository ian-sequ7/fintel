import type { SecStatementBlock } from "./sec-types";

export type DerivedRow = { key: string; label: string; values: (number | null)[] };

const _ratio = (a: (number | null)[] | undefined, b: (number | null)[] | undefined, i: number) => {
  const x = a?.[i];
  const y = b?.[i];
  return x == null || y == null || y === 0 ? null : (x / y) * 100;
};

/**
 * COMPUTED rows from the SEC lines of one statement block (same periods): revenue growth vs
 * the period a year earlier, margins, and SBC / capex as % of revenue. Pure; never committed.
 */
export function _derivedRows(block: SecStatementBlock, quarterly: boolean): DerivedRow[] {
  const L = block.lines;
  const rev = L.revenue;
  const n = block.periods.length;
  const DAY = 86_400_000;
  const growth = block.periods.map((p, i) => {
    const t = Date.parse(quarterly ? p : `${p}-28`);
    const j = block.periods.findIndex((q, k) => {
      if (k >= i) return false;
      const days = (t - Date.parse(quarterly ? q : `${q}-28`)) / DAY;
      return Math.abs(days - 364) <= (quarterly ? 10 : 20);
    });
    const cur = rev?.[i];
    const prev = j >= 0 ? rev?.[j] : null;
    return cur == null || prev == null || prev <= 0 ? null : (cur / prev - 1) * 100;
  });
  const rows: DerivedRow[] = [
    { key: "revGrowth", label: "Revenue growth y/y %", values: growth },
    { key: "grossMargin", label: "Gross margin %", values: Array.from({ length: n }, (_, i) => _ratio(L.grossProfit, rev, i)) },
    { key: "opMargin", label: "Operating margin %", values: Array.from({ length: n }, (_, i) => _ratio(L.operatingIncome, rev, i)) },
    { key: "fcfMargin", label: "FCF margin %", values: Array.from({ length: n }, (_, i) => _ratio(L.fcf, rev, i)) },
    { key: "sbcPct", label: "SBC % of revenue", values: Array.from({ length: n }, (_, i) => _ratio(L.sbc, rev, i)) },
    { key: "capexPct", label: "Capex % of revenue", values: Array.from({ length: n }, (_, i) => _ratio(L.capex, rev, i)) },
  ];
  return rows.filter((r) => r.values.some((v) => v != null));
}
