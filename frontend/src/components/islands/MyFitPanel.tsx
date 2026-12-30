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
 * When the checks cannot run (sidecar down, or no private portfolio configured) it shows a one-line
 * placeholder, because G7 is a required gate and silently missing checks read as "passed".
 */
export default function MyFitPanel({ ticker }: { ticker: string }) {
  const [fit, setFit] = useState<LiveFit | null>(null);
  const [why, setWhy] = useState<string | null>(null);
  useEffect(() => {
    const ctrl = new AbortController();
    setFit(null);
    setWhy(null);
    live.fit(ticker, ctrl.signal).then(setFit, (e) => {
      if (ctrl.signal.aborted) return;
      setWhy(
        e?.sidecarDown
          ? "start the local sidecar (npm run terminal)"
          : e?.status === 404
            ? "no private portfolio is configured for the sidecar"
            : `sidecar error${e?.message ? `: ${e.message}` : ""}`,
      );
    });
    return () => ctrl.abort();
  }, [ticker]);

  if (!fit) {
    if (!why) return null;
    return (
      <div className="rounded-md border border-warning/40 p-2 text-xs text-warning" data-testid="my-fit-missing">
        Personal checks D4, D5 and G7 (required) not run: {why}. A policy PASS is not complete without them.
      </div>
    );
  }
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
