/**
 * Typed client for /api/live/* (proxy to the local Python sidecar).
 * Used by islands. Every response carries `source` and `asOf`.
 */

export interface LiveMeta {
  ticker?: string;
  source: string;
  /** ISO timestamp of when the sidecar fetched this from Yahoo. */
  asOf: string;
  /** "hit" | "miss" | "stale" (stale = upstream failed, last cached value served). */
  cache: 'hit' | 'miss' | 'stale';
  upstreamError?: string;
}

export type MarketState = 'PRE' | 'REGULAR' | 'POST' | 'CLOSED';

export interface LiveQuote extends LiveMeta {
  price: number;
  previousClose: number | null;
  change: number | null;
  changePct: number | null;
  dayLow: number | null;
  dayHigh: number | null;
  yearLow: number | null;
  yearHigh: number | null;
  volume: number | null;
  avgVolume: number | null;
  marketCap: number | null;
  currency: string | null;
  marketState: MarketState;
}

export interface LiveBar {
  /** Epoch seconds for intraday ranges, YYYY-MM-DD otherwise. */
  time: number | string;
  open: number | null;
  high: number | null;
  low: number | null;
  close: number;
  volume: number | null;
}

export type ChartRange = '1d' | '5d' | '1mo' | '6mo' | '1y' | '3y' | '5y' | '10y' | 'max';

export interface LiveChart extends LiveMeta {
  range: ChartRange;
  interval: string;
  intraday: boolean;
  bars: LiveBar[];
}

export interface LiveStats extends LiveMeta {
  marketCap: number | null;
  trailingPE: number | null;
  forwardPE: number | null;
  pegRatio: number | null;
  priceToBook: number | null;
  trailingEps: number | null;
  forwardEps: number | null;
  dividendYieldPct: number | null;
  beta: number | null;
  shortPercentOfFloatPct: number | null;
  nextEarningsDate: string | null;
  [k: string]: unknown;
}

export interface EstimateRow {
  period: '0q' | '+1q' | '0y' | '+1y' | string;
  avg: number | null;
  low: number | null;
  high: number | null;
  yearAgoEps?: number | null;
  yearAgoRevenue?: number | null;
  numberOfAnalysts: number | null;
  growth: number | null;
}

export interface Surprise {
  date: string;
  epsEstimate: number | null;
  epsActual: number | null;
  surprisePct: number | null;
}

export interface RecommendationRow {
  period: string;
  strongBuy: number;
  buy: number;
  hold: number;
  sell: number;
  strongSell: number;
}

export interface LiveAnalysis extends LiveMeta {
  earningsEstimate: EstimateRow[];
  revenueEstimate: EstimateRow[];
  surprises: Surprise[];
  surprisesWanted: number;
  recommendationTrend: RecommendationRow[];
  priceTargets: { current?: number; mean?: number; median?: number; high?: number; low?: number };
  errors: string[];
}

export interface LiveNews extends LiveMeta {
  items: { title: string; publisher: string | null; link: string; publishedAt: string | null }[];
  /** Search results about other companies, filtered out by the sidecar. */
  droppedUnrelated?: number;
}

export interface LiveProfile extends LiveMeta {
  name: string | null;
  summary: string | null;
  sector: string | null;
  industry: string | null;
  employees: number | null;
  headquarters: string | null;
  website: string | null;
  officers: { name: string; title: string; age: number | null; totalPay: number | null }[];
}

export interface LiveFitCheck {
  code: 'D4' | 'D5' | 'G7';
  label: string;
  result: string;
  detail: string;
}

/** Personal checks from the local sidecar. Exists only when a private portfolio is configured there. */
export interface LiveFit extends LiveMeta {
  ticker: string;
  sector: string | null;
  industry: string | null;
  checks: LiveFitCheck[];
}

export interface LiveGates extends LiveMeta {
  checks: { code: string; name: string; result: string; value: string; as_of: string | null }[];
}

export interface LiveMarketNews extends LiveMeta {
  items: { title: string; publisher: string | null; link: string; publishedAt: string | null }[];
}

export interface LiveHeatmap extends LiveMeta {
  /** True while the sidecar is still building the first batch (no rows yet); poll again. */
  warming?: boolean;
  /** True while market caps are still being fetched; tiles without one are sized by the minimum. */
  capsPending?: boolean;
  count: number;
  requested: number;
  marketCapSource: string;
  rows: {
    ticker: string;
    price: number;
    change: number;
    changePct: number | null;
    volume: number | null;
    sector: string | null;
    marketCap: number | null;
  }[];
}

/** Failure carrying whether the sidecar itself is unreachable (vs. Yahoo/ticker errors). */
export class LiveError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly sidecarDown: boolean,
  ) {
    super(message);
  }
}

async function _get<T>(path: string, signal?: AbortSignal): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, { signal, headers: { Accept: 'application/json' } });
  } catch (e) {
    if (signal?.aborted) throw e;
    throw new LiveError('Could not reach the app server', 0, true);
  }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new LiveError(body.error ?? `HTTP ${res.status}`, res.status, body.sidecar === 'down');
  }
  return body as T;
}

const _t = (ticker: string) => encodeURIComponent(ticker.toUpperCase());

import type { LiveMarketDrawdown } from './macroAlarmView';

export type LiveMarketDrawdownPayload = LiveMeta & LiveMarketDrawdown;

export const live = {
  quote: (t: string, s?: AbortSignal) => _get<LiveQuote>(`/api/live/${_t(t)}/quote`, s),
  chart: (t: string, range: ChartRange = '1y', s?: AbortSignal) =>
    _get<LiveChart>(`/api/live/${_t(t)}/chart?range=${range}`, s),
  stats: (t: string, s?: AbortSignal) => _get<LiveStats>(`/api/live/${_t(t)}/stats`, s),
  analysis: (t: string, s?: AbortSignal) => _get<LiveAnalysis>(`/api/live/${_t(t)}/analysis`, s),
  news: (t: string, s?: AbortSignal) => _get<LiveNews>(`/api/live/${_t(t)}/news`, s),
  profile: (t: string, s?: AbortSignal) => _get<LiveProfile>(`/api/live/${_t(t)}/profile`, s),
  fit: (t: string, s?: AbortSignal) => _get<LiveFit>(`/api/live/${_t(t)}/fit`, s),
  gates: (t: string, s?: AbortSignal) => _get<LiveGates>(`/api/live/${_t(t)}/gates`, s),
  marketNews: (s?: AbortSignal) => _get<LiveMarketNews>(`/api/live/marketnews`, s),
  heatmap: (s?: AbortSignal) => _get<LiveHeatmap>(`/api/live/heatmap`, s),
  marketDrawdown: (s?: AbortSignal) => _get<LiveMarketDrawdownPayload>(`/api/live/marketdrawdown`, s),
};
