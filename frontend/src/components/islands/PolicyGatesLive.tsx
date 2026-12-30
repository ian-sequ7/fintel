import { useEffect, useState } from "react";
import { _liveAsOfLabel } from "../../data/liveMeta";
import { live, type LiveGates } from "../../data/live";
import PanelShell from "./PanelShell";

interface Props {
  ticker: string;
  /** Committed results by check code (value is never committed for these). */
  committed: Record<string, string>;
  committedAsOf?: string;
}

/** Live values for D1/D2/D3/G4/G6, next to the committed results. */
export default function PolicyGatesLive({ ticker, committed, committedAsOf }: Props) {
  const [data, setData] = useState<LiveGates | null>(null);
  const [error, setError] = useState<{ msg: string; down: boolean } | null>(null);

  useEffect(() => {
    const ctrl = new AbortController();
    live.gates(ticker, ctrl.signal).then(setData, (e) => {
      if (!ctrl.signal.aborted) setError({ msg: String(e?.message ?? e), down: !!e?.sidecarDown });
    });
    return () => ctrl.abort();
  }, [ticker]);

  const foot = data
    ? `${data.source}, live ${_liveAsOfLabel(data)}; committed results as of ${committedAsOf ?? "n/a"}`
    : undefined;
  return (
    <PanelShell title="My rules: live values" foot={foot}>
      {error ? (
        <div className="text-xs text-text-secondary" data-testid="live-down">
          {error.down ? (
            <>
              Live values need the local sidecar. Run <code className="font-mono">npm run terminal</code>.
            </>
          ) : (
            <>Live values failed: {error.msg}</>
          )}
        </div>
      ) : !data ? (
        <div className="text-xs text-text-secondary">Loading live values...</div>
      ) : (
        <table className="w-full text-[11px] tabular-nums">
          <thead>
            <tr className="text-left text-text-secondary border-b border-border">
              <th className="py-0.5 pr-2 font-medium">Check</th>
              <th className="py-0.5 pr-2 font-medium">Committed</th>
              <th className="py-0.5 pr-2 font-medium">Live result</th>
              <th className="py-0.5 pr-2 font-medium">Live value</th>
              <th className="py-0.5 font-medium">As of</th>
            </tr>
          </thead>
          <tbody>
            {data.checks.map((c) => (
              <tr key={c.code} className="border-b border-border/60 align-top">
                <td className="py-1 pr-2 text-text-primary">
                  <span className="font-mono font-semibold">{c.code}</span> <span className="text-text-secondary">{c.name}</span>
                </td>
                <td className="py-1 pr-2">{committed[c.code] ?? "-"}</td>
                <td className="py-1 pr-2 font-semibold">{c.result}</td>
                <td className="py-1 pr-2 text-text-primary">{c.value}</td>
                <td className="py-1 text-text-secondary whitespace-nowrap">{c.as_of ?? "-"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </PanelShell>
  );
}
