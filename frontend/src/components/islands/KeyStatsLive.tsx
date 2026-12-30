import { useEffect, useState } from "react";
import { live, type LiveBar, type LiveQuote, type LiveStats } from "../../data/live";
import { _liveAsOfLabel } from "../../data/liveMeta";
import { _daysToEarnings, _keyStatsOverlay } from "../../data/keyStatsView";
import { DASH } from "../../data/stockView";
import PanelShell from "./PanelShell";

export interface Cell {
  id?: string;
  label: string;
  value: string;
  tone?: "up" | "down";
  title?: string;
}

interface Props {
  ticker: string;
  cols: Cell[][];
  staticFoot: string;
}

export default function KeyStatsLive({ ticker, cols, staticFoot }: Props) {
  const [stats, setStats] = useState<LiveStats | null>(null);
  const [quote, setQuote] = useState<LiveQuote | null>(null);
  const [bars, setBars] = useState<LiveBar[] | null>(null);
  useEffect(() => {
    const ctrl = new AbortController();
    // Same sidecar entries the quote header and chart already request (served from its cache).
    live.stats(ticker, ctrl.signal).then(setStats, () => {});
    live.quote(ticker, ctrl.signal).then(setQuote, () => {});
    live.chart(ticker, "1y", ctrl.signal).then((c) => setBars(c.bars), () => {});
    return () => ctrl.abort();
  }, [ticker]);

  const { values: over, tones } = _keyStatsOverlay(stats, quote, bars);
  const meta = stats ?? quote;
  const foot = meta
    ? `${meta.source} · ${_liveAsOfLabel(meta)} (live cells marked; returns from 1y daily closes). Revenue growth: SEC filings.`
    : staticFoot;

  const days = _daysToEarnings(stats?.nextEarningsDate);
  return (
    <PanelShell title="Key stats" foot={foot}>
      {days !== null && days <= 30 && (
        <div className="mb-2 rounded border border-warning/40 px-2 py-1 text-xs text-warning" data-testid="earnings-soon">
          Reports in {days} day{days === 1 ? "" : "s"} ({stats?.nextEarningsDate}). A buy now takes the earnings risk; check the thesis tests before acting.
        </div>
      )}
      <div className="grid grid-cols-2 lg:grid-cols-5 gap-x-6 text-[12px] tabular-nums" data-testid="key-stats">
        {cols.map((col, ci) => (
          <div key={ci}>
            {col.map((c) => {
              const liveVal = c.id ? over[c.id] : undefined;
              const isLive = liveVal !== undefined && liveVal !== DASH;
              const value = isLive ? liveVal : c.value;
              const tone = isLive && c.id ? tones[c.id] ?? c.tone : c.tone;
              const color =
                value === DASH ? "text-text-secondary" : tone === "up" ? "text-success" : tone === "down" ? "text-danger" : "text-text-primary";
              return (
                <div key={c.label} className="flex justify-between py-0.5 border-b border-border/60" title={c.title}>
                  <span className="text-text-secondary">{c.label}</span>
                  <span className={`font-medium ${color}`}>
                    {isLive && <span title="Live" className="mr-1 inline-block h-1.5 w-1.5 rounded-full bg-success align-middle" />}
                    {value}
                  </span>
                </div>
              );
            })}
          </div>
        ))}
      </div>
    </PanelShell>
  );
}
