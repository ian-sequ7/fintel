import { useEffect, useState } from "react";
import { live, type LiveMarketDrawdownPayload } from "../../data/live";
import { _liveAsOfLabel } from "../../data/liveMeta";
import { _drawdownText, _liveOverridesStatus } from "../../data/macroAlarmView";

interface Props {
  /** Committed rule C status (CI snapshot). */
  committedStatus?: string;
  /** Committed market signal: evaluated in CI (fired/as_of) but its % is never committed. */
  committedFired: boolean;
  committedAsOf: string | null;
}

/** Rule C market row, "Now" cell: the live VTI drawdown from the local sidecar, with a fallback. */
export default function MarketDrawdownLive({ committedStatus, committedFired, committedAsOf }: Props) {
  const [d, setD] = useState<LiveMarketDrawdownPayload | null>(null);
  const [down, setDown] = useState<string | null>(null);

  useEffect(() => {
    const ctrl = new AbortController();
    live.marketDrawdown(ctrl.signal).then(setD, (e) => {
      if (ctrl.signal.aborted) return;
      setDown(
        e?.sidecarDown
          ? "% not shown: start the sidecar with npm run terminal"
          : e?.status === 404
            ? "% not shown: this sidecar predates the drawdown endpoint; restart it (npm run terminal)"
            : `% not shown: ${e?.message ?? "sidecar error"}`,
      );
    });
    return () => ctrl.abort();
  }, []);

  if (d) {
    return (
      <span data-testid="vti-live">
        <span className={d.fired ? "text-danger font-semibold" : "text-text-primary"}>{_drawdownText(d)}</span>
        <span className="ml-1 rounded bg-accent/15 px-1 text-[10px] uppercase text-accent">live</span>
        <span className="block text-xs text-text-secondary">{_liveAsOfLabel(d)}</span>
        {_liveOverridesStatus(d, committedStatus) && (
          <span className="block text-xs font-semibold text-danger">
            Live: more than {Math.abs(d.thresholdPct)}% below the high, so rule C fires now (the snapshot status above predates this).
          </span>
        )}
      </span>
    );
  }
  const snapshot = committedAsOf
    ? `${committedFired ? "fired" : "not fired"} at the ${committedAsOf} close (snapshot)`
    : "not evaluated in the last refresh";
  return (
    <span className="text-text-secondary" data-testid="vti-fallback">
      {snapshot}
      <span className="block text-xs">
        {down ?? "loading live %…"}
      </span>
    </span>
  );
}
