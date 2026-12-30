import type { MacroAlarmSignal } from "./types";

/** "missing" when the input was never evaluated (no as_of): a missing input is not "off". */
export function _signalState(sig: Pick<MacroAlarmSignal, "fired" | "as_of">): "ON" | "off" | "missing" {
  if (!sig.as_of) return "missing";
  return sig.fired ? "ON" : "off";
}

/** ISO timestamp -> "2026-12-30 01:55 UTC" (deterministic, no locale). */
export function _fmtComputed(iso: string | undefined | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return `${d.toISOString().slice(0, 16).replace("T", " ")} UTC`;
}

export interface LiveMarketDrawdown {
  ticker: string;
  drawdownPct: number | null;
  fired: boolean;
  thresholdPct: number;
  last: number;
  high52w: number;
  closeDate: string | null;
}

export function _drawdownText(d: LiveMarketDrawdown): string {
  if (d.drawdownPct === null) return "no data";
  const pct = d.drawdownPct.toFixed(1);
  return `${pct}% (${d.ticker} ${d.last.toFixed(2)} vs 52-wk high ${d.high52w.toFixed(2)}, close ${d.closeDate ?? "?"})`;
}

/** True when the live drawdown fires but the committed status does not already say REVIEW. */
export function _liveOverridesStatus(d: LiveMarketDrawdown, committedStatus: string | undefined): boolean {
  return d.fired && committedStatus !== "REVIEW";
}
