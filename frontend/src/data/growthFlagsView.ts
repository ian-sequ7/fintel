import type { GrowthFlags } from "./types";

const LABELS = { acquired: "ACQUIRED", cyclicalPeak: "CYCLICAL-PEAK" } as const;
const KEYS = Object.keys(LABELS) as (keyof typeof LABELS)[];

/** One badge per fired flag; the tooltip carries values, source and date. */
export function _flagBadges(flags: GrowthFlags | null | undefined): { label: string; tip: string }[] {
  if (!flags) return [];
  return KEYS.filter((k) => flags[k]?.status === "FLAG").map((k) => ({
    label: LABELS[k],
    tip: [
      ...(flags[k].legs ?? []).map((l) => `${l.leg}: ${l.detail}`),
      `${flags.source}, as of ${flags.asOf ?? "n/a"}. Context only: does not affect pass/fail or rank.`,
    ].join("\n"),
  }));
}

/** Labels of the flags that could not be decided either way. */
export function _unknownFlags(flags: GrowthFlags | null | undefined): string[] {
  if (!flags) return [];
  return KEYS.filter((k) => flags[k]?.status === "UNKNOWN").map((k) => LABELS[k]);
}
