import { useEffect, useState } from "react";
import { live, LiveError, type EstimateRow, type LiveAnalysis, type RecommendationRow } from "../../data/live";

interface Props {
  ticker: string;
}

const PERIOD_LABELS: Record<string, string> = {
  "0q": "Current qtr",
  "+1q": "Next qtr",
  "0y": "Current year",
  "+1y": "Next year",
};
const PERIOD_ORDER = ["0q", "+1q", "0y", "+1y"];

const _num = (n: number | null | undefined, digits = 2) =>
  n == null ? "—" : n.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });

const _compact = (n: number | null | undefined) =>
  n == null ? "—" : new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 2 }).format(n);

const _pct = (n: number | null | undefined) => (n == null ? "—" : `${n > 0 ? "+" : ""}${(n * 100).toFixed(1)}%`);

function _sortRows(rows: EstimateRow[]): EstimateRow[] {
  return [...rows].sort((a, b) => PERIOD_ORDER.indexOf(a.period) - PERIOD_ORDER.indexOf(b.period));
}

function _EstimateTable({ title, rows, money }: { title: string; rows: EstimateRow[]; money: boolean }) {
  const fmt = money ? _compact : (n: number | null) => _num(n);
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm tabular-nums">
        <caption className="pb-1 text-left text-xs uppercase tracking-wide text-text-secondary">{title}</caption>
        <thead>
          <tr className="border-b border-border text-xs text-text-secondary">
            <th className="py-1 text-left font-normal">Period</th>
            <th className="py-1 text-right font-normal">Avg</th>
            <th className="py-1 text-right font-normal">Low</th>
            <th className="py-1 text-right font-normal">High</th>
            <th className="py-1 text-right font-normal">Growth</th>
            <th className="py-1 text-right font-normal">Analysts</th>
          </tr>
        </thead>
        <tbody>
          {_sortRows(rows).map((r) => (
            <tr key={r.period} className="border-b border-border/50">
              <td className="py-1">{PERIOD_LABELS[r.period] ?? r.period}</td>
              <td className="py-1 text-right">{fmt(r.avg)}</td>
              <td className="py-1 text-right text-text-secondary">{fmt(r.low)}</td>
              <td className="py-1 text-right text-text-secondary">{fmt(r.high)}</td>
              <td className={`py-1 text-right ${(r.growth ?? 0) >= 0 ? "text-success" : "text-danger"}`}>
                {_pct(r.growth)}
              </td>
              <td className="py-1 text-right text-text-secondary">{r.numberOfAnalysts ?? "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function _Surprises({ data }: { data: LiveAnalysis }) {
  const s = data.surprises;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm tabular-nums">
        <caption className="pb-1 text-left text-xs uppercase tracking-wide text-text-secondary">
          EPS surprises ({s.length} of {data.surprisesWanted})
        </caption>
        <thead>
          <tr className="border-b border-border text-xs text-text-secondary">
            <th className="py-1 text-left font-normal">Reported</th>
            <th className="py-1 text-right font-normal">Est.</th>
            <th className="py-1 text-right font-normal">Actual</th>
            <th className="py-1 text-right font-normal">Surprise</th>
          </tr>
        </thead>
        <tbody>
          {s.map((r) => {
            const beat = (r.surprisePct ?? (r.epsActual != null && r.epsEstimate != null ? r.epsActual - r.epsEstimate : 0)) >= 0;
            return (
              <tr key={r.date} className="border-b border-border/50">
                <td className="py-1">{r.date}</td>
                <td className="py-1 text-right text-text-secondary">{_num(r.epsEstimate)}</td>
                <td className="py-1 text-right">{_num(r.epsActual)}</td>
                <td className={`py-1 text-right ${beat ? "text-success" : "text-danger"}`}>
                  {r.surprisePct == null ? "—" : `${r.surprisePct > 0 ? "+" : ""}${r.surprisePct.toFixed(2)}%`}
                  <span className="ml-1 text-xs">{beat ? "beat" : "miss"}</span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

const REC_SEGMENTS: { key: keyof Omit<RecommendationRow, "period">; label: string; color: string }[] = [
  { key: "strongBuy", label: "Strong buy", color: "bg-success" },
  { key: "buy", label: "Buy", color: "bg-success/60" },
  { key: "hold", label: "Hold", color: "bg-text-secondary/50" },
  { key: "sell", label: "Sell", color: "bg-danger/60" },
  { key: "strongSell", label: "Strong sell", color: "bg-danger" },
];

function _RecommendationBar({ row }: { row: RecommendationRow }) {
  const total = REC_SEGMENTS.reduce((acc, s) => acc + (row[s.key] ?? 0), 0);
  if (total === 0) return null;
  return (
    <div>
      <div className="pb-1 text-xs uppercase tracking-wide text-text-secondary">
        Analyst recommendations ({total} analysts, current month)
      </div>
      <div className="flex h-3 w-full overflow-hidden rounded" role="img" aria-label="Recommendation distribution">
        {REC_SEGMENTS.map((s) => (
          <div key={s.key} className={s.color} style={{ width: `${((row[s.key] ?? 0) / total) * 100}%` }} />
        ))}
      </div>
      <ul className="mt-1 flex flex-wrap gap-x-4 text-xs tabular-nums text-text-secondary">
        {REC_SEGMENTS.map((s) => (
          <li key={s.key}>
            {s.label} {row[s.key]}
          </li>
        ))}
      </ul>
    </div>
  );
}

export default function AnalysisPanel({ ticker }: Props) {
  const [data, setData] = useState<LiveAnalysis | null>(null);
  const [error, setError] = useState<Error | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const ctrl = new AbortController();
    setError(null);
    setData(null); // never show the previous ticker's data under the new ticker
    live
      .analysis(ticker, ctrl.signal)
      .then(setData)
      .catch((e) => !ctrl.signal.aborted && setError(e));
    return () => ctrl.abort();
  }, [ticker, attempt]);

  const heading = <div className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-text-secondary">Analysis</div>;

  if (error && !data) {
    return (
      <section aria-label={`${ticker} analysis`} className="border border-border bg-bg-surface p-4">
        {heading}
        <p role="alert" className="text-sm text-danger">
          {error instanceof LiveError && error.sidecarDown
            ? "Analysis unavailable: sidecar is down. Start it with `python cli.py live` (or scripts/dev.sh)."
            : `Analysis unavailable: ${error.message}`}
        </p>
        <button
          type="button"
          onClick={() => setAttempt((n) => n + 1)}
          className="mt-2 rounded border border-border px-2 py-1 text-xs hover:bg-bg-elevated"
        >
          Retry
        </button>
      </section>
    );
  }
  if (!data) {
    return (
      <section aria-label={`${ticker} analysis`} className="border border-border bg-bg-surface p-4">
        {heading}
        <p className="text-sm text-text-secondary">Loading analysis…</p>
      </section>
    );
  }

  const latestRec = data.recommendationTrend.find((r) => r.period === "0m") ?? data.recommendationTrend[0];
  const mean = data.priceTargets.mean;

  return (
    <section aria-label={`${ticker} analysis`} className="border border-border bg-bg-surface p-4">
      {heading}
      <div className="grid gap-6 md:grid-cols-2">
        {data.earningsEstimate.length > 0 && (
          <_EstimateTable title="EPS estimates" rows={data.earningsEstimate} money={false} />
        )}
        {data.revenueEstimate.length > 0 && (
          <_EstimateTable title="Revenue estimates" rows={data.revenueEstimate} money />
        )}
        {data.surprises.length > 0 ? (
          <_Surprises data={data} />
        ) : (
          <p className="text-sm text-text-secondary">No reported EPS surprises (0 of {data.surprisesWanted}).</p>
        )}
        <div className="space-y-4">
          {latestRec && <_RecommendationBar row={latestRec} />}
          {mean != null && (
            <p className="text-sm tabular-nums">
              <span className="text-xs uppercase tracking-wide text-text-secondary">Price target </span>
              mean {_num(mean)} (low {_num(data.priceTargets.low)} / high {_num(data.priceTargets.high)})
            </p>
          )}
        </div>
      </div>
      {data.errors.length > 0 && (
        <p className="mt-3 text-xs text-warning">Partial data: {data.errors.join("; ")}</p>
      )}
      <p className="mt-3 text-xs text-text-secondary">
        {data.source} · as of {new Date(data.asOf).toLocaleString("en-US")}
        {data.cache === "stale" && " · stale, upstream failing"}
      </p>
    </section>
  );
}
