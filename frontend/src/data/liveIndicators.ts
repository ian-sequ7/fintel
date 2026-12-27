/**
 * Client-side indicator math so any ticker gets indicators from fetched closes.
 * Mirrors domain/indicators (Python): Wilder RSI, SMA-seeded EMA, population-std Bollinger.
 * All outputs are index-aligned with `closes`; warm-up positions are null.
 */
import type { PrecomputedIndicators } from "./types";

type Series = (number | null)[];

export function sma(closes: number[], period: number): Series {
  const out: Series = new Array(closes.length).fill(null);
  let sum = 0;
  for (let i = 0; i < closes.length; i++) {
    sum += closes[i];
    if (i >= period) sum -= closes[i - period];
    if (i >= period - 1) out[i] = sum / period;
  }
  return out;
}

function _ema(values: Series, period: number): Series {
  const out: Series = new Array(values.length).fill(null);
  const first = values.findIndex((v) => v !== null);
  if (first < 0 || values.length - first < period) return out;
  const k = 2 / (period + 1);
  let prev = 0;
  for (let i = first; i < first + period; i++) prev += values[i] as number;
  prev /= period;
  out[first + period - 1] = prev;
  for (let i = first + period; i < values.length; i++) {
    prev = (values[i] as number) * k + prev * (1 - k);
    out[i] = prev;
  }
  return out;
}

export function rsi(closes: number[], period = 14): Series {
  const out: Series = new Array(closes.length).fill(null);
  if (closes.length <= period) return out;
  let gain = 0;
  let loss = 0;
  for (let i = 1; i <= period; i++) {
    const d = closes[i] - closes[i - 1];
    gain += Math.max(d, 0);
    loss += Math.max(-d, 0);
  }
  gain /= period;
  loss /= period;
  const val = () => (loss === 0 ? 100 : 100 - 100 / (1 + gain / loss));
  out[period] = val();
  for (let i = period + 1; i < closes.length; i++) {
    const d = closes[i] - closes[i - 1];
    gain = (gain * (period - 1) + Math.max(d, 0)) / period;
    loss = (loss * (period - 1) + Math.max(-d, 0)) / period;
    out[i] = val();
  }
  return out;
}

export function computeIndicators(closes: number[]): PrecomputedIndicators {
  const sma20 = sma(closes, 20);
  const bbUpper: Series = [];
  const bbLower: Series = [];
  for (let i = 0; i < closes.length; i++) {
    const m = sma20[i];
    if (m === null) {
      bbUpper.push(null);
      bbLower.push(null);
      continue;
    }
    let v = 0;
    for (let j = i - 19; j <= i; j++) v += (closes[j] - m) ** 2;
    const sd = Math.sqrt(v / 20);
    bbUpper.push(m + 2 * sd);
    bbLower.push(m - 2 * sd);
  }
  const fast = _ema(closes, 12);
  const slow = _ema(closes, 26);
  const macdLine: Series = closes.map((_, i) => (fast[i] !== null && slow[i] !== null ? (fast[i] as number) - (slow[i] as number) : null));
  const macdSignal = _ema(macdLine, 9);
  const macdHistogram: Series = macdLine.map((v, i) => (v !== null && macdSignal[i] !== null ? v - (macdSignal[i] as number) : null));
  return {
    rsi: rsi(closes),
    macdLine,
    macdSignal,
    macdHistogram,
    bbUpper,
    bbMiddle: sma20,
    bbLower,
    sma50: sma(closes, 50),
    sma200: sma(closes, 200),
  };
}

/** http/https only. Anything else (javascript:, data:, relative) returns null. */
export function safeHttpUrl(raw: string | null | undefined): string | null {
  if (!raw) return null;
  try {
    const u = new URL(raw);
    return u.protocol === "https:" || u.protocol === "http:" ? u.href : null;
  } catch {
    return null;
  }
}

export function relTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return "";
  const m = Math.max(0, Math.round((Date.now() - t) / 60_000));
  if (m < 60) return `${m}m ago`;
  if (m < 1440) return `${Math.round(m / 60)}h ago`;
  return `${Math.round(m / 1440)}d ago`;
}
