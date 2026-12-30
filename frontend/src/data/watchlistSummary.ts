/**
 * Watchlist summary: breadth of today's move across the names being watched.
 *
 * A sum of share prices across different tickers has no meaning, so the page
 * shows how many names are up / down / flat and how many have a live quote.
 */
export interface WatchlistQuote {
  priceChangePercent: number;
}

export interface WatchlistSummary {
  up: number;
  down: number;
  flat: number;
  live: number;
  total: number;
}

export function _watchlistSummary(
  tickers: readonly string[],
  quotes: Readonly<Record<string, WatchlistQuote | undefined>>,
): WatchlistSummary {
  let up = 0;
  let down = 0;
  let flat = 0;
  let live = 0;
  for (const t of tickers) {
    const q = quotes[t];
    if (!q || !Number.isFinite(q.priceChangePercent)) continue;
    live += 1;
    if (q.priceChangePercent > 0) up += 1;
    else if (q.priceChangePercent < 0) down += 1;
    else flat += 1;
  }
  return { up, down, flat, live, total: tickers.length };
}
