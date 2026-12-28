/**
 * Server-side forwarding to the local Python sidecar (`python cli.py live`).
 * Only imported by API routes; never bundled into islands.
 */

export const LIVE_SECTIONS = ['quote', 'chart', 'stats', 'analysis', 'news', 'profile', 'fit'] as const;
export type LiveSection = (typeof LIVE_SECTIONS)[number];

const SIDECAR = `http://127.0.0.1:${process.env.FINTEL_LIVE_PORT ?? '8765'}`;
const TICKER_RE = /^[A-Z0-9.-]{1,10}$/;
const RANGES = new Set(['1d', '5d', '1mo', '6mo', '1y', '3y', '5y', '10y', 'max']);

const JSON_HEADERS = { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' };

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: JSON_HEADERS });
}

export function isLiveSection(s: string | undefined): s is LiveSection {
  return !!s && (LIVE_SECTIONS as readonly string[]).includes(s);
}

export function isValidTicker(t: string | undefined): t is string {
  return !!t && TICKER_RE.test(t.toUpperCase());
}

export function isValidRange(r: string): boolean {
  return RANGES.has(r);
}

/** Forward `path` to the sidecar. Sidecar unreachable or timed out -> 503 `{sidecar:"down"}`. */
export async function forward(path: string, timeoutMs = 25_000): Promise<Response> {
  try {
    const res = await fetch(`${SIDECAR}${path}`, { signal: AbortSignal.timeout(timeoutMs) });
    // Pass sidecar JSON (including its own error bodies and status) straight through.
    return new Response(await res.text(), { status: res.status, headers: JSON_HEADERS });
  } catch (e) {
    const timedOut = e instanceof DOMException && e.name === 'TimeoutError';
    return json(503, {
      error: timedOut ? `Live sidecar timed out after ${timeoutMs}ms` : 'Live sidecar is not running',
      sidecar: 'down',
    });
  }
}

export { json };
