import { useCallback, useEffect, useRef, useState } from "react";
import { live, LiveError, type LiveQuote } from "../../data/live";

/** Static report values shown instantly and kept when the sidecar is down. */
export interface QuoteSnapshot {
  price: number;
  change: number | null;
  changePct: number | null;
  dayLow: number | null;
  dayHigh: number | null;
  yearLow: number | null;
  yearHigh: number | null;
  volume: number | null;
  avgVolume: number | null;
  marketCap: number | null;
  asOf: string;
  source: string;
}

interface Props {
  ticker: string;
  companyName?: string;
  /** Render without the outer card and the ticker/name row (the page header already has them). */
  bare?: boolean;
  fallback?: QuoteSnapshot;
}

const POLL_OPEN_MS = 15_000;
const POLL_CLOSED_MS = 5 * 60_000;
const FLASH_MS = 700;

const _usd = (n: number | null | undefined, digits = 2) =>
  n == null || !Number.isFinite(n) ? "—" : n.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });

// SSR sees the NaN placeholder from the stock page; island props serialize it as null. Treat both alike.
const _missing = (n: number | null | undefined): boolean => n == null || !Number.isFinite(n);

function _compact(n: number | null | undefined): string {
  if (n == null) return "—";
  return new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 2 }).format(n);
}

function _asOf(iso: string): string {
  return new Date(iso).toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function _tone(n: number | null | undefined): string {
  if (n == null || _missing(n) || n === 0) return "text-text-secondary";
  return n > 0 ? "text-success" : "text-danger";
}

function _rangeBar(low: number | null, high: number | null, price: number) {
  if (low == null || high == null || high <= low) return null;
  return Math.min(100, Math.max(0, ((price - low) / (high - low)) * 100));
}

function _Range({ label, low, high, price }: { label: string; low: number | null; high: number | null; price: number }) {
  const pos = _rangeBar(low, high, price);
  return (
    <div className="min-w-[9rem]">
      <div className="text-xs text-text-secondary">{label}</div>
      <div className="flex items-center gap-2 text-xs tabular-nums">
        <span>{_usd(low)}</span>
        <div className="relative h-1 flex-1 rounded bg-border">
          {pos != null && (
            <span
              className="absolute top-1/2 h-2 w-0.5 -translate-y-1/2 bg-text-primary"
              style={{ left: `${pos}%` }}
            />
          )}
        </div>
        <span>{_usd(high)}</span>
      </div>
    </div>
  );
}

export default function QuoteHeaderLive({ ticker, companyName, bare = false, fallback }: Props) {
  const [liveQuote, setQuote] = useState<LiveQuote | null>(null);
  const [error, setError] = useState<LiveError | Error | null>(null);
  const [flash, setFlash] = useState<"up" | "down" | null>(null);
  const prevPrice = useRef<number | null>(null);
  const flashTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const load = useCallback(
    async (signal: AbortSignal): Promise<LiveQuote | null> => {
      try {
        const q = await live.quote(ticker, signal);
        if (prevPrice.current != null && q.price !== prevPrice.current) {
          setFlash(q.price > prevPrice.current ? "up" : "down");
          clearTimeout(flashTimer.current);
          flashTimer.current = setTimeout(() => setFlash(null), FLASH_MS);
        }
        prevPrice.current = q.price;
        setQuote(q);
        setError(null);
        return q;
      } catch (e) {
        if (!signal.aborted) setError(e as Error);
        return null;
      }
    },
    [ticker],
  );

  useEffect(() => {
    const ctrl = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let state: LiveQuote["marketState"] = "CLOSED";
    let busy = false; // a visibility change mid-request must not start a second poll chain

    const tick = async () => {
      if (busy) return;
      busy = true;
      try {
        // Skip the network while the tab is hidden; resume on visibilitychange.
        if (document.visibilityState === "visible") {
          const q = await load(ctrl.signal);
          if (q) state = q.marketState;
        }
      } finally {
        busy = false;
      }
      if (ctrl.signal.aborted) return;
      timer = setTimeout(tick, state === "REGULAR" ? POLL_OPEN_MS : POLL_CLOSED_MS);
    };
    const onVisible = () => {
      if (document.visibilityState === "visible") {
        clearTimeout(timer);
        void tick();
      }
    };

    void tick();
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      ctrl.abort();
      clearTimeout(timer);
      clearTimeout(flashTimer.current);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [load]);

  const quote: LiveQuote | null =
    liveQuote ??
    (fallback
      ? {
          ...fallback,
          ticker,
          cache: "hit",
          previousClose: null,
          currency: "USD",
          marketState: "CLOSED",
        }
      : null);

  if (!quote) {
    return (
      <section aria-label={`${ticker} live quote`} className="border border-border bg-bg-surface p-4">
        <div className="flex items-baseline gap-3">
          <span className="font-mono text-lg font-semibold">{ticker}</span>
          {companyName && <span className="text-text-secondary">{companyName}</span>}
        </div>
        {error ? (
          <p role="alert" className="mt-2 text-sm text-danger">
            {error instanceof LiveError && error.sidecarDown
              ? "Live quote unavailable: sidecar is down. Start it with `python cli.py live` (or scripts/dev.sh)."
              : `Live quote unavailable: ${error.message}`}
          </p>
        ) : (
          <p className="mt-2 text-sm text-text-secondary">Loading live quote…</p>
        )}
      </section>
    );
  }

  const flashBg = flash === "up" ? "bg-success/20" : flash === "down" ? "bg-danger/20" : "bg-transparent";
  const sign = !_missing(quote.change) && (quote.change as number) > 0 ? "+" : "";

  return (
    <section
      aria-label={`${ticker} live quote`}
      data-testid="live-quote"
      data-live={liveQuote ? "true" : "false"}
      className={bare ? "" : "border border-border bg-bg-surface p-4"}
    >
      {!bare && (
        <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
          <span className="font-mono text-lg font-semibold">{ticker}</span>
          {companyName && <span className="text-text-secondary">{companyName}</span>}
          <span className="rounded border border-border px-1.5 text-xs uppercase text-text-secondary">
            {quote.marketState}
          </span>
        </div>
      )}

      <div className={`${bare ? "" : "mt-2 "}flex flex-wrap items-end gap-x-6 gap-y-3`}>
        <div className={`px-1 transition-colors duration-500 ${flashBg}`}>
          {bare && liveQuote && (
            <span className="mr-2 rounded border border-border px-1.5 text-xs uppercase text-text-secondary">
              {quote.marketState}
            </span>
          )}
          <span className="font-mono text-3xl font-semibold tabular-nums">{_usd(quote.price)}</span>
          <span className={`ml-3 font-mono text-lg tabular-nums ${_tone(quote.change)}`}>
            {_missing(quote.change) ? "—" : `${sign}${_usd(quote.change)}`}
            {!_missing(quote.changePct) && ` (${sign}${_usd(quote.changePct)}%)`}
          </span>
        </div>
        <_Range label="Day range" low={quote.dayLow} high={quote.dayHigh} price={quote.price} />
        <_Range label="52-week range" low={quote.yearLow} high={quote.yearHigh} price={quote.price} />
        <dl className="flex gap-x-6 text-xs tabular-nums">
          <div>
            <dt className="text-text-secondary">Volume</dt>
            <dd>{_compact(quote.volume)}</dd>
          </div>
          <div>
            <dt className="text-text-secondary">Avg vol (3m)</dt>
            <dd>{_compact(quote.avgVolume)}</dd>
          </div>
          <div>
            <dt className="text-text-secondary">Mkt cap</dt>
            <dd>{_compact(quote.marketCap)}</dd>
          </div>
        </dl>
      </div>

      <p className="mt-3 text-xs text-text-secondary">
        {liveQuote ? `${quote.source} · as of ${_asOf(quote.asOf)}` : `Snapshot · ${quote.source} · as of ${quote.asOf}`}
        {liveQuote && quote.cache === "stale" && " · stale, upstream failing"}
        {!liveQuote && error && " · live quote unavailable (sidecar down?)"}
        {liveQuote && error && (
          <span role="alert" className="ml-2 text-danger">
            refresh failed: {error.message}
          </span>
        )}
      </p>
    </section>
  );
}
