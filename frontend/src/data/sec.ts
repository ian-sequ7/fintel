/**
 * Reader for the committed SEC shards (public/data/sec/{TICKER}.json) plus display formatters.
 * Server-side only (fs). Shards are re-read on each call so a pipeline run shows up without a rebuild.
 */
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import type { SecShard } from "./sec-types";

const SHARD_DIR = process.env.FINTEL_SEC_DIR ?? resolve(process.cwd(), "public", "data", "sec");
const TICKER_RE = /^[A-Z0-9][A-Z0-9.-]{0,9}$/;

/** Shard for a ticker, or null when missing, unreadable or of another schema. */
export function getSecShard(ticker: string): SecShard | null {
  const t = ticker.toUpperCase();
  if (!TICKER_RE.test(t)) return null;
  const path = resolve(SHARD_DIR, `${t}.json`);
  if (!existsSync(path)) return null;
  try {
    const shard = JSON.parse(readFileSync(path, "utf-8")) as SecShard;
    return shard.schema === 1 ? shard : null;
  } catch {
    return null;
  }
}

const DASH = "-";

/** Whole dollars to $M with thousands separators ("1,234"). */
export function fmtMillions(v: number | null | undefined): string {
  if (v === null || v === undefined) return DASH;
  const m = v / 1e6;
  return m.toLocaleString("en-US", { maximumFractionDigits: Math.abs(m) < 100 ? 1 : 0 });
}

export function fmtNumber(v: number | null | undefined, digits = 0): string {
  if (v === null || v === undefined) return DASH;
  return v.toLocaleString("en-US", { maximumFractionDigits: digits });
}

/** Compact dollars: $1.2B, $340M, $12K. */
export function fmtUsdCompact(v: number | null | undefined): string {
  if (v === null || v === undefined) return DASH;
  const a = Math.abs(v);
  const s = a >= 1e9 ? `${(a / 1e9).toFixed(2)}B` : a >= 1e6 ? `${(a / 1e6).toFixed(1)}M` : a >= 1e3 ? `${(a / 1e3).toFixed(0)}K` : a.toFixed(0);
  return `${v < 0 ? "-" : ""}$${s}`;
}

export function fmtShares(v: number | null | undefined): string {
  if (v === null || v === undefined) return DASH;
  const a = Math.abs(v);
  if (a >= 1e9) return `${(v / 1e9).toFixed(2)}B`;
  if (a >= 1e6) return `${(v / 1e6).toFixed(2)}M`;
  if (a >= 1e3) return `${(v / 1e3).toFixed(1)}K`;
  return v.toLocaleString("en-US");
}

export function fmtPrice(v: number | null | undefined): string {
  return v === null || v === undefined ? DASH : `$${v.toFixed(2)}`;
}
