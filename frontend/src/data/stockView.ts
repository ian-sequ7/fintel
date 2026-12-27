/**
 * Pure view helpers for the stock page: number formatting (one style everywhere,
 * an em dash for missing values, never 0) and smart-money row building from smartMoneyV2.
 */
import type { SmartMoneyChange, SmartMoneyV2 } from "./types";

export const DASH = "—";
const MINUS = "−";

const _ok = (v: number | null | undefined): v is number => typeof v === "number" && Number.isFinite(v);

/** $1.23T / $12.34B / $1.23M / $1.23K */
export function fmtCap(v: number | null | undefined): string {
  if (!_ok(v)) return DASH;
  const a = Math.abs(v);
  if (a >= 1e12) return `$${(v / 1e12).toFixed(2)}T`;
  if (a >= 1e9) return `$${(v / 1e9).toFixed(2)}B`;
  if (a >= 1e6) return `$${(v / 1e6).toFixed(2)}M`;
  if (a >= 1e3) return `$${(v / 1e3).toFixed(2)}K`;
  return `$${v.toFixed(2)}`;
}

/** 1.23B / 12.34M shares or volume (no currency sign) */
export function fmtCount(v: number | null | undefined): string {
  if (!_ok(v)) return DASH;
  const a = Math.abs(v);
  if (a >= 1e12) return `${(v / 1e12).toFixed(2)}T`;
  if (a >= 1e9) return `${(v / 1e9).toFixed(2)}B`;
  if (a >= 1e6) return `${(v / 1e6).toFixed(2)}M`;
  if (a >= 1e3) return `${(v / 1e3).toFixed(2)}K`;
  return v.toFixed(0);
}

export function fmtPrice(v: number | null | undefined): string {
  return _ok(v) ? `$${v.toFixed(2)}` : DASH;
}

export function fmtNum(v: number | null | undefined, digits = 2): string {
  return _ok(v) ? v.toFixed(digits) : DASH;
}

/** v is already a percent (2.25 -> "2.25%") */
export function fmtPct(v: number | null | undefined, digits = 2): string {
  return _ok(v) ? `${v.toFixed(digits)}%` : DASH;
}

/** v is a fraction (0.074 -> "7.40%") */
export function fmtFracPct(v: number | null | undefined, digits = 2): string {
  return _ok(v) ? `${(v * 100).toFixed(digits)}%` : DASH;
}

export function fmtSigned(v: number | null | undefined, digits = 2, suffix = ""): string {
  if (!_ok(v)) return DASH;
  return `${v >= 0 ? "+" : MINUS}${Math.abs(v).toFixed(digits)}${suffix}`;
}

export function fmtMultiple(v: number | null | undefined): string {
  return _ok(v) ? `${v.toFixed(2)}x` : DASH;
}

/** Anchor id used on /smartmoney for each tracked fund card. */
export function fundAnchor(cik: number | string): string {
  return `fund-${cik}`;
}

export const CHANGE_LABEL: Record<SmartMoneyChange, string> = {
  NEW: "NEW",
  ADDED: "ADDED",
  TRIMMED: "TRIMMED",
  SOLD_OUT: "SOLD OUT",
  UNCHANGED: "UNCHANGED",
};

/** "ADDED +19%", "TRIMMED −6%", "NEW", "UNCHANGED", "SOLD OUT" */
export function changeText(change: SmartMoneyChange, changePct: number | null): string {
  const base = CHANGE_LABEL[change];
  if ((change === "ADDED" || change === "TRIMMED") && _ok(changePct)) {
    return `${base} ${changePct >= 0 ? "+" : MINUS}${Math.abs(changePct).toFixed(0)}%`;
  }
  return base;
}

export interface FundHoldingRow {
  fund: string;
  cik: number;
  period: string;
  stale: boolean;
  shares: number;
  value: number;
  weightPct: number;
  change: SmartMoneyChange;
  changePct: number | null;
  sharesPrev: number | null;
}

/** Every tracked fund with a position (including SOLD_OUT) in `ticker`; fresh funds first, then by value. */
export function fundHoldings(sm: SmartMoneyV2 | undefined, ticker: string): FundHoldingRow[] {
  const rows: FundHoldingRow[] = [];
  for (const f of sm?.funds ?? []) {
    const p = f.positions.find((x) => x.ticker === ticker);
    if (!p) continue;
    rows.push({
      fund: f.name,
      cik: f.cik,
      period: f.period,
      stale: f.stale,
      shares: p.shares,
      value: p.value,
      weightPct: p.weightPct,
      change: p.change,
      changePct: p.changePct,
      sharesPrev: p.sharesPrev,
    });
  }
  return rows.sort((a, b) => Number(a.stale) - Number(b.stale) || b.value - a.value);
}
