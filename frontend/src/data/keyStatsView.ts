/**
 * Key stats overlay: every cell is filled from the live sidecar (quote, stats, 1y chart; all
 * cached there for this page already) or, for revenue growth, from the committed SEC shard.
 * Nothing vendor-derived is rendered server-side or committed.
 */
import type { LiveBar, LiveQuote, LiveStats } from "./live";
import type { SecStatementBlock } from "./sec-types";
import { DASH, fmtCap, fmtCount, fmtFracPct, fmtMultiple, fmtNum, fmtPct, fmtPrice, fmtSigned } from "./stockView";

const DAY = 86_400_000;

function _barTime(b: LiveBar): number {
  return typeof b.time === "number" ? b.time * 1000 : Date.parse(b.time);
}

/** % return over `days` from daily bars (last close vs the last close on/before the cutoff). */
export function _returnFromBars(bars: LiveBar[], days: number): number | null {
  const pts = bars.filter((b) => Number.isFinite(b.close));
  if (pts.length < 2) return null;
  const last = pts[pts.length - 1];
  const cutoff = _barTime(last) - days * DAY;
  if (_barTime(pts[0]) > cutoff + 7 * DAY) return null; // not enough history
  const base = [...pts].reverse().find((b) => _barTime(b) <= cutoff) ?? pts[0];
  return (last.close / base.close - 1) * 100;
}

export interface Overlay {
  values: Record<string, string>;
  tones: Record<string, "up" | "down" | undefined>;
}

const _tone = (v: number | null): "up" | "down" | undefined => (v == null ? undefined : v >= 0 ? "up" : "down");

export function _keyStatsOverlay(s: LiveStats | null, q: LiveQuote | null, bars: LiveBar[] | null): Overlay {
  const values: Record<string, string> = {};
  const tones: Record<string, "up" | "down" | undefined> = {};
  if (s) {
    Object.assign(values, {
      peTrailing: fmtNum(s.trailingPE),
      peForward: fmtNum(s.forwardPE),
      peg: fmtNum(s.pegRatio),
      pb: fmtNum(s.priceToBook),
      beta: fmtNum(s.beta),
      yield: fmtPct(s.dividendYieldPct),
      epsTtm: fmtNum(s.trailingEps),
      epsFwd: fmtNum(s.forwardEps),
      short: fmtPct(s.shortPercentOfFloatPct),
      earnings: s.nextEarningsDate ?? DASH,
      avgVolume: fmtCount(s.avgVolume as number | null),
      profitMargin: fmtFracPct(s.profitMargin as number | null),
      high52: fmtPrice(s.fiftyTwoWeekHigh as number | null),
      low52: fmtPrice(s.fiftyTwoWeekLow as number | null),
    });
  }
  const cap = s?.marketCap ?? q?.marketCap ?? null;
  if (cap != null) values.marketCap = fmtCap(cap);
  if (q) {
    values.prevClose = fmtPrice(q.previousClose);
    values.volume = fmtCount(q.volume);
    const avg = (s?.avgVolume as number | null | undefined) ?? q.avgVolume;
    values.relVolume = fmtMultiple(q.volume != null && avg ? q.volume / avg : null);
    const high = (s?.fiftyTwoWeekHigh as number | null | undefined) ?? q.yearHigh;
    const fromHigh = high && Number.isFinite(q.price) ? (q.price / high - 1) * 100 : null;
    values.fromHigh = fmtSigned(fromHigh, 2, "%");
    tones.fromHigh = _tone(fromHigh);
  }
  if (bars) {
    for (const [id, days] of [["ret1m", 30], ["ret3m", 91], ["ret6m", 182], ["ret1y", 365]] as const) {
      const r = _returnFromBars(bars, days);
      values[id] = fmtSigned(r, 2, "%");
      tones[id] = _tone(r);
    }
  }
  return { values, tones };
}

/** Latest quarter's y/y revenue growth from the SEC shard, with its period. */
export function _secRevenueGrowth(q: SecStatementBlock | null | undefined): { value: string; tone?: "up" | "down"; period?: string } {
  const rev = q?.lines?.revenue;
  const periods = q?.periods ?? [];
  if (!rev || !periods.length) return { value: DASH };
  let i = rev.length - 1;
  while (i >= 0 && rev[i] == null) i--;
  if (i < 0) return { value: DASH };
  const end = Date.parse(periods[i]);
  const j = periods.findIndex((p, k) => k < i && Math.abs((end - Date.parse(p)) / DAY - 364) <= 10);
  const prior = j >= 0 ? rev[j] : null;
  if (prior == null || prior <= 0) return { value: DASH };
  const g = ((rev[i] as number) / prior - 1) * 100;
  return { value: fmtSigned(g, 1, "%"), tone: _tone(g), period: periods[i] };
}

/** Days until the next earnings report (date-only ISO), or null when unknown or in the past. */
export function _daysToEarnings(next: string | null | undefined, now: Date = new Date()): number | null {
  if (!next) return null;
  const t = Date.parse(next.slice(0, 10));
  if (Number.isNaN(t)) return null;
  const today = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());
  const d = Math.round((t - today) / 86_400_000);
  return d >= 0 ? d : null;
}
