import { useEffect, useState } from "react";

const POLL_MS = 30_000;

/** Header dot: green "Live" when the local sidecar answers /api/live/health, gray "Snapshot" otherwise. */
export default function LiveStatus() {
  const [up, setUp] = useState<boolean | null>(null);

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const ctrl = new AbortController();
    const probe = async () => {
      try {
        const res = await fetch("/api/live/health", { signal: ctrl.signal });
        setUp(res.ok);
      } catch {
        if (!ctrl.signal.aborted) setUp(false);
      }
      if (!ctrl.signal.aborted && document.visibilityState !== "hidden") timer = setTimeout(probe, POLL_MS);
    };
    // Pause polling while the tab is hidden; probe immediately when it becomes visible again.
    const onVisibility = () => {
      clearTimeout(timer);
      if (document.visibilityState === "visible") void probe();
    };
    document.addEventListener("visibilitychange", onVisibility);
    if (document.visibilityState !== "hidden") void probe();
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      ctrl.abort();
      clearTimeout(timer);
    };
  }, []);

  useEffect(() => {
    if (up === null) return;
    document.documentElement.dataset.sidecar = up ? "live" : "down";
  }, [up]);

  // "Live quotes": the sidecar answers. The committed screen's age is shown next to this dot.
  const label = up ? "Live quotes" : "Snapshot";
  return (
    <span
      data-testid="live-status"
      title={up ? "Local live sidecar connected: quotes and market values are live. The policy screen and filings are the committed snapshot (age shown alongside)." : "Sidecar not running: showing committed snapshot data"}
      className="inline-flex items-center gap-1.5 text-[11px] font-medium text-text-secondary"
    >
      <span className={`inline-block h-2 w-2 rounded-full ${up ? "bg-success" : "bg-text-secondary/50"}`} />
      {up === null ? "…" : label}
    </span>
  );
}
