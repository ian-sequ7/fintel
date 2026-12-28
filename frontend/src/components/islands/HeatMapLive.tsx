import { useEffect, useState } from "react";
import { live, type LiveHeatmap } from "../../data/live";
import type { StockPick } from "../../data/types";
import HeatMap from "./HeatMap";

interface Props {
  /** ticker -> [company name, sector bucket] from the committed universe. */
  names: Record<string, [string, string | null]>;
}

/** Live-only heat map: nothing is committed, so tiles exist only while the sidecar answers. */
export default function HeatMapLive({ names }: Props) {
  const [data, setData] = useState<LiveHeatmap | null>(null);
  const [error, setError] = useState<{ msg: string; down: boolean } | null>(null);

  useEffect(() => {
    const ctrl = new AbortController();
    live.heatmap(ctrl.signal).then(setData, (e) => {
      if (!ctrl.signal.aborted) setError({ msg: String(e?.message ?? e), down: !!e?.sidecarDown });
    });
    return () => ctrl.abort();
  }, []);

  if (error) {
    return (
      <div className="rounded border border-border bg-bg-surface p-4 text-sm text-text-secondary" data-testid="live-down">
        {error.down ? (
          <>
            The heat map is live-only. Start the local sidecar with <code className="font-mono">npm run terminal</code>.
          </>
        ) : (
          <>Live heat map failed: {error.msg}</>
        )}
      </div>
    );
  }
  if (!data) return <div className="text-sm text-text-secondary">Loading live heat map...</div>;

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
      indices: [],
    })) as StockPick[];

  return (
    <>
      <div className="mb-2 text-xs text-text-secondary">
        {data.count} of {data.requested} tickers. {data.source}, as of {new Date(data.asOf).toLocaleTimeString()}.
      </div>
      <HeatMap stocks={stocks} initialSizeBy="marketCap" initialView="all" />
    </>
  );
}
