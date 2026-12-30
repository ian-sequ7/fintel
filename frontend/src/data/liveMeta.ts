/**
 * Freshness label for live (sidecar) payloads. The sidecar serves its last cached copy with
 * cache:"stale" when Yahoo fails; that copy can be days old, so the date is shown whenever the
 * fetch was not today, and stale copies say so.
 */
export interface LiveFreshness {
  asOf?: string | null;
  cache?: string;
  upstreamError?: string;
}

export function _liveAsOfLabel(meta: LiveFreshness, now: Date = new Date()): string {
  if (!meta.asOf) return "";
  const d = new Date(meta.asOf);
  if (Number.isNaN(d.getTime())) return "";
  const sameDay = d.toDateString() === now.toDateString();
  const time = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const when = sameDay ? time : `${d.toLocaleDateString([], { month: "short", day: "numeric" })} ${time}`;
  return meta.cache === "stale" ? `as of ${when} · stale, upstream failing` : `as of ${when}`;
}
