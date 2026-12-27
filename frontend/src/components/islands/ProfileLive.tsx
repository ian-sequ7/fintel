import { useEffect, useState } from "react";
import { live, type LiveProfile } from "../../data/live";
import { safeHttpUrl } from "../../data/liveIndicators";
import PanelShell from "./PanelShell";

interface Props {
  ticker: string;
  /** Static rows shown until (or instead of) live data. */
  rows: [string, string][];
}

const _fmtCount = (n: number | null) => (n == null ? "—" : n.toLocaleString("en-US"));

export default function ProfileLive({ ticker, rows }: Props) {
  const [p, setP] = useState<LiveProfile | null>(null);
  useEffect(() => {
    const ctrl = new AbortController();
    live.profile(ticker, ctrl.signal).then(setP, () => {});
    return () => ctrl.abort();
  }, [ticker]);

  const site = safeHttpUrl(p?.website);
  const liveRows: [string, string][] = p
    ? [
        ["Industry", p.industry ?? "—"],
        ["Employees", _fmtCount(p.employees)],
        ["Headquarters", p.headquarters ?? "—"],
      ]
    : [];
  const foot = p
    ? `${p.source} · as of ${new Date(p.asOf).toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit" })}`
    : "Report data. Start the live sidecar (npm run terminal) for the business summary, officers and headquarters.";

  return (
    <PanelShell title="Profile" foot={foot}>
      {p?.summary && <p className="text-xs leading-snug text-text-primary mb-2 line-clamp-6">{p.summary}</p>}
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-xs">
        {[...rows, ...liveRows].map(([k, v]) => (
          <div key={k} className="contents">
            <dt className="text-text-secondary">{k}</dt>
            <dd className="text-text-primary text-right">{v}</dd>
          </div>
        ))}
        {p && (
          <>
            <dt className="text-text-secondary">Website</dt>
            <dd className="text-right">
              {site ? (
                <a href={site} target="_blank" rel="noopener noreferrer" className="text-text-primary hover:underline">
                  {new URL(site).hostname}
                </a>
              ) : (
                "—"
              )}
            </dd>
          </>
        )}
      </dl>
      {p && p.officers.length > 0 && (
        <table className="mt-2 w-full text-xs tabular-nums">
          <caption className="pb-0.5 text-left text-[10px] uppercase tracking-wide text-text-secondary">Officers</caption>
          <tbody>
            {p.officers.slice(0, 6).map((o) => (
              <tr key={`${o.name}-${o.title}`} className="border-t border-border/50">
                <td className="py-0.5 text-text-primary">{o.name}</td>
                <td className="py-0.5 text-right text-text-secondary">{o.title}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </PanelShell>
  );
}
