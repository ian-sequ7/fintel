import { useEffect, useState } from "react";
import { _liveAsOfLabel } from "../../data/liveMeta";
import { live, type LiveHeatmap } from "../../data/live";
import type { StockPick } from "../../data/types";
import HeatMap from "./HeatMap";

interface Props {
  /** ticker -> [company name, sector bucket] from the committed universe. */
  names: Record<string, [string, string | null, string[]]>;
}

const HEATMAP_REQUEST_MS = 20_000;
const HEATMAP_GIVE_UP_MS = 120_000;
const CAPS_REFRESH_MS = 25_000;

/** Live-only heat map: nothing is committed, so tiles exist only while the sidecar answers. */
export default function HeatMapLive({ names }: Props) {
  const [data, setData] = useState<LiveHeatmap | null>(null);
  const [error, setError] = useState<{ msg: string; down: boolean } | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [waited, setWaited] = useState(0);

  useEffect(() => {
    const ctrl = new AbortController();
    const started = Date.now();
    setError(null);
    setData(null);
    const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
    // Each request is bounded; the sidecar answers "warming" until the first batch lands.
    const fetchOnce = () => {
      const t = AbortSignal.timeout(HEATMAP_REQUEST_MS);
      return live.heatmap(AbortSignal.any([ctrl.signal, t]));
    };
    (async () => {
      let d = await fetchOnce();
      while (d.warming) {
        if (Date.now() - started > HEATMAP_GIVE_UP_MS) throw new Error("Yahoo is slow to respond (no data after 2 minutes)");
        setWaited(Math.round((Date.now() - started) / 1000));
        await sleep(2000);
        d = await fetchOnce();
      }
      setData(d);
      // Quotes land first; market caps follow in the background, so refresh once for tile sizes.
      if (d.capsPending) {
        await sleep(CAPS_REFRESH_MS);
        const d2 = await fetchOnce().catch(() => null);
        if (d2 && !d2.warming && !ctrl.signal.aborted) setData(d2);
      }
    })().catch((e) => {
      if (ctrl.signal.aborted) return;
      const timedOut = e?.name === "TimeoutError";
      setError({ msg: timedOut ? "request timed out" : String(e?.message ?? e), down: !!e?.sidecarDown });
    });
    return () => ctrl.abort();
  }, [attempt]);

  if (error) {
    return (
      <div className="rounded border border-border bg-bg-surface p-4 text-sm text-text-secondary" data-testid="live-down">
        {error.down ? (
          <>
            The heat map is live-only. Start the local sidecar with <code className="font-mono">npm run terminal</code>.
          </>
        ) : (
          <>Live heat map failed: {error.msg}.</>
        )}{" "}
        <button type="button" className="underline text-text-primary" onClick={() => setAttempt((a) => a + 1)}>
          Retry
        </button>
      </div>
    );
  }
  if (!data) {
    return (
      <div className="text-sm text-text-secondary" data-testid="heatmap-loading">
        {waited > 0
          ? `Fetching quotes for the universe from Yahoo (${waited}s). First load after a restart can take up to a minute.`
          : "Loading live heat map..."}
      </div>
    );
  }

  const stocks = data.rows
    .filter((r) => r.changePct != null)
    .map((r) => ({
      ticker: r.ticker,
      companyName: names[r.ticker]?.[0] ?? r.ticker,
      currentPrice: r.price,
      priceChange: r.change,
      priceChangePercent: r.changePct as number,
      convictionScore: 0.5,
      timeframe: "medium" as const,
      thesis: "",
      riskFactors: [],
      sector: (r.sector ?? names[r.ticker]?.[1] ?? "other") as StockPick["sector"],
      volume: r.volume ?? undefined,
      marketCap: r.marketCap ?? undefined,
      indices: (names[r.ticker]?.[2] ?? []) as StockPick["indices"],
    })) as StockPick[];

  return (
    <>
      <div className="mb-2 text-xs text-text-secondary">
        {data.count} of {data.requested} tickers. {data.source}, {_liveAsOfLabel(data)}.
        {data.capsPending ? " Market caps still loading; tile sizes will update." : ""}
      </div>
      <HeatMap stocks={stocks} initialSizeBy="marketCap" initialView="all" />
    </>
  );
}
