/** Ticker/name search ranking for the hotkey palette. Pure. */
export type TickerRow = [string, string];

const MAX_SUGGESTIONS = 8;

/** Rank: exact ticker, ticker prefix, name prefix, name word prefix, then substring. */
export function searchTickers(rows: TickerRow[], raw: string): TickerRow[] {
  const q = raw.trim().toUpperCase().replace(/\./g, "-");
  if (!q) return [];
  const scored: [number, TickerRow][] = [];
  for (const row of rows) {
    const t = row[0].toUpperCase();
    const n = row[1].toUpperCase();
    let s = -1;
    if (t === q) s = 0;
    else if (t.startsWith(q)) s = 1;
    else if (n.startsWith(q)) s = 2;
    else if (n.includes(` ${q}`)) s = 3;
    else if (t.includes(q) || n.includes(q)) s = 4;
    if (s >= 0) scored.push([s, row]);
  }
  scored.sort((a, b) => a[0] - b[0] || a[1][0].length - b[1][0].length || a[1][0].localeCompare(b[1][0]));
  return scored.slice(0, MAX_SUGGESTIONS).map((x) => x[1]);
}
