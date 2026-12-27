import { useCallback, useEffect, useRef, useState } from "react";

type TickerRow = [string, string];

const CHORDS: Record<string, { href: string; label: string }> = {
  p: { href: "/policy", label: "Policy screen" },
  s: { href: "/smartmoney", label: "Smart money" },
};
const CHORD_TIMEOUT_MS = 1200;
const MAX_SUGGESTIONS = 8;

function _isTyping(el: EventTarget | null): boolean {
  if (!(el instanceof HTMLElement)) return false;
  return el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName);
}

/** Rank: exact ticker, ticker prefix, name prefix, name word prefix, then substring. */
function _search(rows: TickerRow[], raw: string): TickerRow[] {
  const q = raw.trim().toUpperCase().replace(/\./g, "-");
  if (!q) return [];
  const scored: [number, TickerRow][] = [];
  for (const row of rows) {
    const t = row[0].toUpperCase();
    const n = row[1].toUpperCase();
    let s = -1;
    if (t === q) s = 0;
    else if (t.startsWith(q)) s = 1;
    else if (n.startsWith(q)) s = 2;
    else if (n.includes(` ${q}`)) s = 3;
    else if (t.includes(q) || n.includes(q)) s = 4;
    if (s >= 0) scored.push([s, row]);
  }
  scored.sort((a, b) => a[0] - b[0] || a[1][0].length - b[1][0].length || a[1][0].localeCompare(b[1][0]));
  return scored.slice(0, MAX_SUGGESTIONS).map((x) => x[1]);
}

export default function HotkeyNav() {
  const inputRef = useRef<HTMLInputElement>(null);
  const rowsRef = useRef<TickerRow[] | null>(null);
  const loadingRef = useRef(false);
  const chordRef = useRef<{ key: string; at: number } | null>(null);
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const [help, setHelp] = useState(false);
  const [rows, setRows] = useState<TickerRow[]>([]);
  const [failed, setFailed] = useState(false);

  const load = useCallback(async () => {
    if (rowsRef.current || loadingRef.current) return;
    loadingRef.current = true;
    try {
      const res = await fetch("/api/tickers");
      if (!res.ok) throw new Error(String(res.status));
      rowsRef.current = (await res.json()) as TickerRow[];
      setRows(rowsRef.current);
      setFailed(false);
    } catch {
      setFailed(true);
    } finally {
      loadingRef.current = false;
    }
  }, []);

  const go = useCallback((ticker: string) => {
    window.location.assign(`/stock/${encodeURIComponent(ticker)}`);
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "Escape") {
        setHelp(false);
        setOpen(false);
        inputRef.current?.blur();
        return;
      }
      if (_isTyping(e.target)) return;

      if (e.key === "/") {
        e.preventDefault();
        inputRef.current?.focus();
        inputRef.current?.select();
        return;
      }
      if (e.key === "?") {
        e.preventDefault();
        setHelp((h) => !h);
        return;
      }
      const chord = chordRef.current;
      chordRef.current = null;
      if (chord && chord.key === "g" && Date.now() - chord.at < CHORD_TIMEOUT_MS && CHORDS[e.key]) {
        e.preventDefault();
        window.location.assign(CHORDS[e.key].href);
        return;
      }
      if (e.key === "g") chordRef.current = { key: "g", at: Date.now() };
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const matches = _search(rows, query);
  const showList = open && query.trim().length > 0;

  const submit = () => {
    const pick = matches[active] ?? matches[0];
    if (pick) go(pick[0]);
  };

  return (
    <>
      <div className="relative">
        <input
          ref={inputRef}
          type="text"
          value={query}
          placeholder="Jump to ticker"
          aria-label="Jump to ticker"
          autoComplete="off"
          spellCheck={false}
          onFocus={() => {
            setOpen(true);
            void load();
          }}
          onBlur={() => setTimeout(() => setOpen(false), 120)}
          onChange={(e) => {
            setQuery(e.target.value);
            setActive(0);
            setOpen(true);
          }}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") {
              e.preventDefault();
              setActive((a) => Math.min(a + 1, Math.max(matches.length - 1, 0)));
            } else if (e.key === "ArrowUp") {
              e.preventDefault();
              setActive((a) => Math.max(a - 1, 0));
            } else if (e.key === "Enter") {
              e.preventDefault();
              submit();
            }
          }}
          className="w-36 lg:w-44 bg-bg-elevated border border-border rounded px-2 py-1 pr-6 text-xs font-mono text-text-primary placeholder:text-text-secondary focus:outline-none focus:border-text-secondary"
        />
        <kbd className="pointer-events-none absolute right-1.5 top-1/2 -translate-y-1/2 text-[10px] leading-none text-text-secondary border border-border rounded px-1 py-0.5">
          /
        </kbd>
        {showList && (
          <ul
            role="listbox"
            className="absolute right-0 top-full mt-1 w-72 bg-bg-surface border border-border rounded shadow-lg z-[60] text-xs overflow-hidden"
          >
            {matches.length === 0 && (
              <li className="px-2 py-1.5 text-text-secondary">
                {failed ? "Ticker list unavailable" : rows.length === 0 ? "Loading..." : "No matching ticker"}
              </li>
            )}
            {matches.map(([t, n], i) => (
              <li
                key={t}
                role="option"
                aria-selected={i === active}
                onMouseDown={(e) => {
                  e.preventDefault();
                  go(t);
                }}
                onMouseEnter={() => setActive(i)}
                className={`flex items-baseline gap-2 px-2 py-1 cursor-pointer ${i === active ? "bg-bg-elevated" : ""}`}
              >
                <span className="font-mono font-semibold text-text-primary w-14 shrink-0">{t}</span>
                <span className="text-text-secondary truncate">{n}</span>
              </li>
            ))}
          </ul>
        )}
      </div>

      {help && (
        <div
          className="fixed inset-0 z-[70] flex items-center justify-center bg-black/40"
          onClick={() => setHelp(false)}
          role="dialog"
          aria-label="Keyboard shortcuts"
        >
          <div
            className="bg-bg-surface border border-border rounded-lg p-4 w-72 text-xs shadow-lg"
            onClick={(e) => e.stopPropagation()}
          >
            <p className="font-semibold text-text-primary mb-2 uppercase tracking-wide">Keyboard</p>
            <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1.5 text-text-secondary">
              <dt>
                <kbd className="border border-border rounded px-1">/</kbd>
              </dt>
              <dd>Jump to a ticker (Enter to open)</dd>
              <dt>
                <kbd className="border border-border rounded px-1">g</kbd> <kbd className="border border-border rounded px-1">p</kbd>
              </dt>
              <dd>Policy screen</dd>
              <dt>
                <kbd className="border border-border rounded px-1">g</kbd> <kbd className="border border-border rounded px-1">s</kbd>
              </dt>
              <dd>Smart money</dd>
              <dt>
                <kbd className="border border-border rounded px-1">?</kbd>
              </dt>
              <dd>This help</dd>
              <dt>
                <kbd className="border border-border rounded px-1">Esc</kbd>
              </dt>
              <dd>Close</dd>
            </dl>
          </div>
        </div>
      )}
    </>
  );
}
