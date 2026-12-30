import type { PolicyStage1 } from "./types";

/** Why a ticker has no policy-screen row, from the stage-1 outcome lists (audit CR-1/U1/F6). */
export function _notScreenedReason(ticker: string, stage1: PolicyStage1 | undefined | null): string {
  const t = ticker.toUpperCase();
  const st = stage1 ?? {};
  const cap = st.maxStage2 ?? st.stage2;
  if (st.droppedByCap?.includes(t)) {
    const unknown = st.droppedByCapUnknownGrowth?.includes(t);
    return `Not screened this run: over the full-check cap of ${cap ?? "N"} names${
      unknown ? " (revenue growth unknown in SEC data, so it ranked behind names with known growth)" : ""
    }. No verdict or rank.`;
  }
  if (st.belowGrowth?.includes(t)) {
    return "Not screened: latest SEC quarterly revenue growth is below the 15% first-stage bar. No verdict or rank.";
  }
  if (st.secondaryClassesSkipped?.includes(t)) {
    return "Not screened separately: another share class of this company is screened. No verdict or rank.";
  }
  if (st.droppedByCap || st.belowGrowth) {
    return "Not in the screening universe (US-listed large caps, about $10B+ at the last universe build). No verdict or rank.";
  }
  // Older snapshot without per-ticker outcomes: say only what is known.
  return "Not screened in the latest refresh (filtered out at the first stage or over the full-check cap). No verdict or rank.";
}

/** Date to show for a row's verdict: the refresh that really computed it. */
export function _rowAsOf(row: { stale?: boolean; staleSince?: string } | null | undefined, generatedAt?: string): string | undefined {
  const at = row?.stale && row.staleSince ? row.staleSince : generatedAt;
  return at?.slice(0, 10);
}
