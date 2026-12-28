import { useEffect, useState } from "react";
import { live } from "../../data/live";
import { relTime, safeHttpUrl } from "../../data/liveIndicators";

interface Props {
  limit?: number;
}

/** Market headlines fetched live from the local sidecar; nothing is committed. */
export default function MarketNewsLive({ limit = 40 }: Props) {
  const [items, setItems] = useState<Awaited<ReturnType<typeof live.marketNews>>["items"] | null>(null);
  const [error, setError] = useState<{ msg: string; down: boolean } | null>(null);

  useEffect(() => {
    const ctrl = new AbortController();
    live.marketNews(ctrl.signal).then(
      (n) => setItems(n.items),
      (e) => {
        if (!ctrl.signal.aborted) setError({ msg: String(e?.message ?? e), down: !!e?.sidecarDown });
      },
    );
    return () => ctrl.abort();
  }, []);

  if (error) {
    return (
      <div className="rounded border border-border bg-bg-surface p-4 text-sm text-text-secondary" data-testid="live-down">
        {error.down ? (
          <>
            Market news is live-only. Start the local sidecar with <code className="font-mono">npm run terminal</code>.
          </>
        ) : (
          <>Market news failed: {error.msg}</>
        )}
      </div>
    );
  }
  if (!items) return <div className="text-sm text-text-secondary">Loading headlines...</div>;
  if (items.length === 0) return <div className="text-sm text-text-secondary">No headlines right now.</div>;
  return (
    <ul className="space-y-2">
      {items.slice(0, limit).map((n) => {
        const href = safeHttpUrl(n.link);
        return (
          <li key={`${n.link}-${n.title}`} className="text-sm leading-snug">
            {href ? (
              <a href={href} target="_blank" rel="noopener noreferrer" className="text-text-primary hover:underline">
                {n.title}
              </a>
            ) : (
              <span className="text-text-primary">{n.title}</span>
            )}
            <div className="text-xs text-text-secondary">
              {n.publisher ?? "-"} {"·"} {relTime(n.publishedAt)}
            </div>
          </li>
        );
      })}
    </ul>
  );
}
