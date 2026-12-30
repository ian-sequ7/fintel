import type { SecInsiderRow } from "./sec-types";

export interface InsiderBreakdown {
  buys: number;
  buyValue: number;
  discretionarySells: number;
  discretionarySellValue: number;
  planSells: number;
  planSellValue: number;
  /** >= 3 different insiders bought on the open market within 30 days. */
  clusterBuy: boolean;
}

const _val = (r: SecInsiderRow) => Math.abs((r.shares_change ?? 0) * (r.transaction_price ?? 0));

/**
 * Open-market buys (P) and sales (S), with sales split into pre-planned Rule 10b5-1 sales and
 * discretionary ones: planned sales carry little information (Cohen, Malloy & Pomorski 2012,
 * routine vs opportunistic trades). Context only (IPS rule 12).
 */
export function _insiderBreakdown(rows: SecInsiderRow[]): InsiderBreakdown {
  const out: InsiderBreakdown = {
    buys: 0, buyValue: 0, discretionarySells: 0, discretionarySellValue: 0, planSells: 0, planSellValue: 0, clusterBuy: false,
  };
  const buys: { t: number; who: string }[] = [];
  for (const r of rows) {
    if (r.transaction_code === "P") {
      out.buys += 1;
      out.buyValue += _val(r);
      if (r.transaction_date) buys.push({ t: Date.parse(r.transaction_date), who: r.name });
    } else if (r.transaction_code === "S") {
      if (r.is10b5_1) {
        out.planSells += 1;
        out.planSellValue += _val(r);
      } else {
        out.discretionarySells += 1;
        out.discretionarySellValue += _val(r);
      }
    }
  }
  buys.sort((a, b) => a.t - b.t);
  for (let i = 0; i < buys.length && !out.clusterBuy; i++) {
    const who = new Set(buys.filter((b) => b.t >= buys[i].t && b.t - buys[i].t <= 30 * 86_400_000).map((b) => b.who));
    out.clusterBuy = who.size >= 3;
  }
  return out;
}
