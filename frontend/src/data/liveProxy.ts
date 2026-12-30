/**
 * Server-side forwarding to the local Python sidecar (`python cli.py live`).
 * Only imported by API routes; never bundled into islands.
 */

export const LIVE_SECTIONS = ['quote', 'chart', 'stats', 'analysis', 'news', 'profile', 'fit', 'gates'] as const;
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

const LOOPBACK_HOSTS = new Set(['localhost', '127.0.0.1', '[::1]']);
const LOOPBACK_ADDRS = new Set(['127.0.0.1', '::1', '::ffff:127.0.0.1']);

function _loopbackHost(hostPort: string | null): boolean {
  if (!hostPort) return false;
  try {
    return LOOPBACK_HOSTS.has(new URL(`http://${hostPort}`).hostname);
  } catch {
    return false;
  }
}

/**
 * Local-only gate for private sections (fit). Defends against DNS rebinding (Host must be a
 * loopback name), cross-origin reads (an Origin, when sent, must be this exact origin: another
 * localhost port, e.g. some other local dev server, is a different origin), browser requests from
 * any other site or port (Sec-Fetch-Site, when sent, must be same-origin) and LAN access when
 * server.mjs runs with HOST=0.0.0.0 (the peer address must be loopback, when known).
 */
export function isLoopbackRequest(request: Request, clientAddress?: string): boolean {
  const host = request.headers.get('host');
  if (!_loopbackHost(host)) return false;
  const origin = request.headers.get('origin');
  if (origin !== null) {
    let originHost: string | null = null;
    try {
      originHost = new URL(origin).host;
    } catch {
      return false; // includes the opaque "null" origin
    }
    if (!_loopbackHost(originHost) || originHost.toLowerCase() !== host!.toLowerCase()) return false;
  }
  const site = request.headers.get('sec-fetch-site');
  if (site !== null && site !== 'same-origin' && site !== 'none') return false;
  return clientAddress === undefined || LOOPBACK_ADDRS.has(clientAddress);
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
