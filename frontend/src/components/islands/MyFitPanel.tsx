import { useEffect, useState } from "react";
import { live, type LiveFit } from "../../data/live";
import PanelShell from "./PanelShell";

const RESULT_CLASS: Record<string, string> = {
  PASS: "text-success",
  FAIL: "text-danger",
  "REASON NEEDED": "text-warning",
  UNKNOWN: "text-warning",
};

/**
 * Personal IPS checks (D4, D5, G7) for this ticker. Local only: rendered with `client:only`, so
 * nothing about it exists in the built HTML, and the data comes from the local sidecar at runtime.
 * Renders nothing at all (no header) unless the fetch succeeds, i.e. sidecar down or no portfolio
 * configured both leave the page unchanged.
 */
export default function MyFitPanel({ ticker }: { ticker: string }) {
  const [fit, setFit] = useState<LiveFit | null>(null);
  useEffect(() => {
    const ctrl = new AbortController();
    setFit(null);
    live.fit(ticker, ctrl.signal).then(setFit, () => {});
    return () => ctrl.abort();
  }, [ticker]);

  if (!fit) return null;
  return (
    <PanelShell
      title="My fit (private, local only)"
      foot={`${fit.source} · as of ${new Date(fit.asOf).toLocaleDateString("en-US")}`}
    >
      <table className="w-full text-xs" data-testid="my-fit">
        <tbody>
          {fit.checks.map((c) => (
            <tr key={c.code} className="border-t border-border/50 first:border-t-0 align-top">
              <td className="py-1 pr-2 whitespace-nowrap text-text-secondary">
                {c.code} {c.label}
              </td>
              <td className={`py-1 pr-2 font-semibold whitespace-nowrap ${RESULT_CLASS[c.result] ?? "text-text-secondary"}`}>
                {c.result}
              </td>
              <td className="py-1 text-text-primary">{c.detail}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </PanelShell>
  );
}
