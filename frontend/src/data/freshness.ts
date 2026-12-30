/**
 * Snapshot freshness against the CI refresh schedule (.github/workflows/refresh-data.yml:
 * weekdays 14:30 and 21:00 UTC; a run takes ~30 min). Twice-daily data must not read as
 * "old" just because it is more than an hour old.
 */
const RUNS_UTC: [number, number][] = [
  [14, 30],
  [21, 0],
];
const RUN_DURATION_MS = 45 * 60_000; // a run's data lands up to ~45 min after its cron time
const SLACK_MS = 60 * 60_000;

/** Scheduled run times (UTC) at or before `now`, newest first, up to `n` of them. */
export function _scheduledRuns(now: Date, n = 3): Date[] {
  const out: Date[] = [];
  const day = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate()));
  for (let back = 0; out.length < n && back < 14; back++) {
    const d = new Date(day.getTime() - back * 86_400_000);
    const dow = d.getUTCDay();
    if (dow === 0 || dow === 6) continue;
    for (const [h, m] of [...RUNS_UTC].reverse()) {
      const t = new Date(d.getTime() + (h * 60 + m) * 60_000);
      if (t.getTime() + RUN_DURATION_MS <= now.getTime() && out.length < n) out.push(t);
    }
  }
  return out;
}

export type Freshness = "fresh" | "stale" | "old";

/** fresh: has the latest scheduled run; stale: missed one run; old: missed two or more. */
export function _snapshotFreshness(updatedAt: Date, now: Date = new Date()): Freshness {
  const [latest, previous] = _scheduledRuns(now, 2);
  if (!latest || updatedAt.getTime() >= latest.getTime() - SLACK_MS) return "fresh";
  if (previous && updatedAt.getTime() >= previous.getTime() - SLACK_MS) return "stale";
  return "old";
}
