import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { _watchlistSummary } from "./watchlistSummary";

describe("_watchlistSummary", () => {
  it("counts up/down/flat only for tickers with a live quote", () => {
    const s = _watchlistSummary(["MSFT", "LLY", "BLK", "PANW"], {
      MSFT: { priceChangePercent: -0.41 },
      LLY: { priceChangePercent: 0.5 },
      BLK: { priceChangePercent: 0 },
    });
    expect(s).toEqual({ up: 1, down: 1, flat: 1, live: 3, total: 4 });
  });

  it("handles one item with no quote yet", () => {
    expect(_watchlistSummary(["MSFT"], {})).toEqual({ up: 0, down: 0, flat: 0, live: 0, total: 1 });
  });
});

describe("WatchlistView hook order (regression: page crashed once the list had items)", () => {
  it("calls no React hook after the first early return", () => {
    const src = readFileSync(
      fileURLToPath(new URL("../components/islands/WatchlistView.tsx", import.meta.url)),
      "utf8",
    );
    const body = src.slice(src.indexOf("export default function WatchlistView"));
    const firstReturn = body.search(/\n\s+if \([^)]*\) \{\s*\n\s+return/);
    expect(firstReturn).toBeGreaterThan(0);
    const afterReturn = body.slice(firstReturn);
    expect(afterReturn).not.toMatch(/\buse(State|Effect|Memo|Callback|Ref|Reducer|Context)\s*\(/);
  });
});
