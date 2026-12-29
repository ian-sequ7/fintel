import type { Direction3m, MacroIndicator } from "./types";

export const ARROWS: Record<Direction3m, string> = {
  up: "↑",
  down: "↓",
  flat: "→",
  none: "–",
};

/** Overview strip order. Series that are absent from the report are skipped. */
export const STRIP_IDS = [
  "FEDTARGET",
  "DGS10",
  "MORTGAGE30US",
  "CPIAUCSL",
  "CPILFESL",
  "DTWEXBGS",
  "DCOILWTICO",
] as const;

export function stripIndicators(all: MacroIndicator[]): MacroIndicator[] {
  const byId = new Map(all.map((i) => [i.id, i]));
  return STRIP_IDS.flatMap((id) => {
    const i = byId.get(id);
    return i ? [i] : [];
  });
}

export function formatValue(i: MacroIndicator): string {
  if (i.display) return `${i.display}${i.unit.startsWith("%") ? "%" : ""}`;
  const v = Math.abs(i.value) >= 1000 ? i.value.toLocaleString("en-US", { maximumFractionDigits: 0 }) : String(i.value);
  return i.unit.startsWith("%") ? `${v}%` : v;
}

/** "3m ↑ +0.25pt" or "3m ↑ +4.1%"; "3m –" when there is no reference point. */
export function formatChange(i: MacroIndicator): string {
  const arrow = ARROWS[i.direction];
  if (i.change3m === null || i.change3m === undefined) return `3m ${arrow}`;
  const pct = i.change3mPct !== null && i.change3mPct !== undefined;
  const n = pct ? (i.change3mPct as number) : i.change3m;
  const sign = n > 0 ? "+" : "";
  const suffix = pct ? "%" : i.unit.startsWith("%") ? "pt" : "";
  return `3m ${arrow} ${sign}${n}${suffix}`;
}

export function formatPercentile(i: MacroIndicator): string {
  if (i.percentile10y === null || i.percentile10y === undefined) return "–";
  const yrs = i.percentileYears && i.percentileYears < 9.5 ? ` (${i.percentileYears}y)` : "";
  return `${i.percentile10y}th${yrs}`;
}
