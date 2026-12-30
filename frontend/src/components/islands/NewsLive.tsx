import { useEffect, useState } from "react";
import { _liveAsOfLabel } from "../../data/liveMeta";
import { live } from "../../data/live";
import { relTime, safeHttpUrl } from "../../data/liveIndicators";
import PanelShell from "./PanelShell";

interface Item {
  title: string;
  publisher: string | null;
  link: string;
  publishedAt: string | null;
}

interface Props {
  ticker: string;
  /** Static RSS headlines shown until (or instead of) live news. */
  fallback: Item[];
  fallbackAsOf?: string;
}

export default function NewsLive({ ticker, fallback, fallbackAsOf }: Props) {
  const [items, setItems] = useState<Item[] | null>(null);
  const [meta, setMeta] = useState<string | null>(null);
  useEffect(() => {
    const ctrl = new AbortController();
    live.news(ticker, ctrl.signal).then(
      (n) => {
        setItems(n.items);
        setMeta(
          `${n.source} · ${_liveAsOfLabel(n)}${n.droppedUnrelated ? ` · ${n.droppedUnrelated} headlines about other companies hidden` : ""}`,
        );
      },
      () => {},
    );
    return () => ctrl.abort();
  }, [ticker]);

  const list = items ?? fallback;
  const foot = meta ?? `Report news feed (RSS headlines)${fallbackAsOf ? ` · as of ${fallbackAsOf}` : ""}`;
  const seen = new Set<string>();
  const shown = list
    .filter((n) => {
      const id = n.link || n.title;
      if (seen.has(id)) return false;
      seen.add(id);
      return true;
    })
    .map((n) => ({ ...n, id: n.link || n.title, href: safeHttpUrl(n.link) }))
    .slice(0, 10);

  return (
    <PanelShell title="News" foot={foot}>
      {shown.length === 0 ? (
        <div className="text-xs text-text-secondary">No recent headlines for {ticker}.</div>
      ) : (
        <ul className="space-y-1.5">
          {shown.map((n) => (
            <li key={n.id} className="text-xs leading-snug">
              {n.href ? (
                <a href={n.href} target="_blank" rel="noopener noreferrer" className="text-text-primary hover:underline">
                  {n.title}
                </a>
              ) : (
                <span className="text-text-primary">{n.title}</span>
              )}
              <div className="text-[10px] text-text-secondary">
                {n.publisher ?? "—"} {"·"} {relTime(n.publishedAt)}
              </div>
            </li>
          ))}
        </ul>
      )}
    </PanelShell>
  );
}
