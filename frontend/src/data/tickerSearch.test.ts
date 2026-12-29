import { describe, expect, it } from "vitest";
import { searchTickers, type TickerRow } from "./tickerSearch";

const rows: TickerRow[] = [
  ["APP", "AppLovin Corp"],
  ["AAPL", "Apple Inc."],
  ["APLE", "Apple Hospitality REIT"],
  ["PINE", "Alpine Income Property"],
  ["MSFT", "Microsoft Corp"],
  ["BRK-B", "Berkshire Hathaway Class B"],
];

describe("searchTickers", () => {
  it("returns nothing for a blank query", () => {
    expect(searchTickers(rows, "  ")).toEqual([]);
  });

  it("ranks exact ticker, then ticker prefix, then name prefix, then name word, then substring", () => {
    const r = [
      ["XAPPX", "Contains app inside"],
      ["ZZZ", "Big App Company"],
      ["QQQ", "App Holdings"],
      ["APPL", "Ticker prefix"],
      ["APP", "Exact"],
    ] as TickerRow[];
    expect(searchTickers(r, "app").map((x) => x[0])).toEqual(["APP", "APPL", "QQQ", "ZZZ", "XAPPX"]);
  });

  it("breaks ties by shorter ticker then alphabetically", () => {
    expect(searchTickers(rows, "ap").map((x) => x[0])).toEqual(["APP", "APLE", "AAPL"]);
  });

  it("maps dots to dashes for class shares", () => {
    expect(searchTickers(rows, "brk.b")[0][0]).toBe("BRK-B");
  });

  it("caps results at 8", () => {
    const many: TickerRow[] = Array.from({ length: 20 }, (_, i) => [`A${i}`, "x"]);
    expect(searchTickers(many, "a")).toHaveLength(8);
  });
});
