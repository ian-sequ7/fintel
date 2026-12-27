import { useEffect, useState } from "react";
import { live, type LiveStats } from "../../data/live";
import { DASH, fmtNum, fmtPct } from "../../data/stockView";
import PanelShell from "./PanelShell";

export interface Cell {
  id?: string;
  label: string;
  value: string;
  tone?: "up" | "down";
}

interface Props {
  ticker: string;
  cols: Cell[][];
  staticFoot: string;
}

function _overlay(s: LiveStats): Record<string, string> {
  return {
    peTrailing: fmtNum(s.trailingPE),
    peForward: fmtNum(s.forwardPE),
    peg: fmtNum(s.pegRatio),
    pb: fmtNum(s.priceToBook),
    beta: fmtNum(s.beta),
    yield: fmtPct(s.dividendYieldPct),
    epsTtm: fmtNum(s.trailingEps),
    epsFwd: fmtNum(s.forwardEps),
    short: fmtPct(s.shortPercentOfFloatPct),
    earnings: s.nextEarningsDate ?? DASH,
  };
}

export default function KeyStatsLive({ ticker, cols, staticFoot }: Props) {
  const [stats, setStats] = useState<LiveStats | null>(null);
  useEffect(() => {
    const ctrl = new AbortController();
    live.stats(ticker, ctrl.signal).then(setStats, () => {});
    return () => ctrl.abort();
  }, [ticker]);

  const over = stats ? _overlay(stats) : {};
  const foot = stats
    ? `${stats.source} · as of ${new Date(stats.asOf).toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit" })} (live cells marked); returns computed from daily closes`
    : staticFoot;

  return (
    <PanelShell title="Key stats" foot={foot}>
      <div className="grid grid-cols-2 lg:grid-cols-5 gap-x-6 text-[12px] tabular-nums" data-testid="key-stats">
        {cols.map((col, ci) => (
          <div key={ci}>
            {col.map((c) => {
              const liveVal = c.id ? over[c.id] : undefined;
              const value = liveVal !== undefined && liveVal !== DASH ? liveVal : c.value;
              const isLive = liveVal !== undefined && liveVal !== DASH;
              const color =
                value === DASH ? "text-text-secondary" : c.tone === "up" ? "text-success" : c.tone === "down" ? "text-danger" : "text-text-primary";
              return (
                <div key={c.label} className="flex justify-between py-0.5 border-b border-border/60">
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
