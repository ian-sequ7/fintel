import { describe, expect, it } from "vitest";
import { familyOf, groupHolders } from "./holderFamilies";
import type { SecHolderRow } from "./sec-types";

const row = (cik: number, name: string, shares: number, over: Partial<SecHolderRow> = {}): SecHolderRow => ({
  cik,
  name,
  shares,
  value: shares * 10,
  pctOfShares: 1,
  changeShares: null,
  changeType: null,
  ...over,
});

describe("familyOf", () => {
  it.each([
    ["VANGUARD CAPITAL MANAGEMENT LLC", "Vanguard"],
    ["VANGUARD FIDUCIARY TRUST CO", "Vanguard"],
    ["BlackRock, Inc.", "BlackRock"],
    ["FMR LLC", "Fidelity / FMR"],
    ["Bank of New York Mellon Corp", "BNY Mellon"],
    ["BANK OF AMERICA CORP /DE/", "Bank of America / Merrill"],
    ["JPMORGAN CHASE & CO", "JPMorgan"],
    ["UBS AM, a distinct business unit of UBS ASSET MANAGEMENT AMERICAS LLC", "UBS"],
    ["Legal & General Group Plc", "Legal & General"],
    ["GEODE CAPITAL MANAGEMENT, LLC", "Geode"],
    ["Capital Research Global Investors", "Capital Group"],
  ])("%s -> %s", (name, family) => {
    expect(familyOf(name)).toBe(family);
  });

  it("returns null for unmapped filers", () => {
    expect(familyOf("Berkshire Hathaway Inc")).toBeNull();
  });

  it.each(["ACR Alpine Capital Research, LLC", "Capital One Financial", "Blackstone Inc", "Street Capital", "Bank of Montreal", "Morgan Creek Capital"])(
    "does not false-merge %s",
    (name) => {
      expect(familyOf(name)).toBeNull();
    },
  );
  it("keeps Morgan Stanley and JPMorgan apart", () => {
    expect(familyOf("MORGAN STANLEY")).toBe("Morgan Stanley");
    expect(familyOf("JPMORGAN CHASE & CO")).toBe("JPMorgan");
  });
});

describe("groupHolders", () => {
  const rows = [
    row(1, "VANGUARD CAPITAL MANAGEMENT LLC", 600),
    row(2, "Berkshire Hathaway Inc", 700),
    row(3, "VANGUARD PORTFOLIO MANAGEMENT LLC", 300),
    row(4, "VANGUARD FIDUCIARY TRUST CO", 100),
  ];

  it("sums shares and value per family, sorted largest first", () => {
    const g = groupHolders(rows, 10_000);
    expect(g.map((f) => f.name)).toEqual(["Vanguard", "Berkshire Hathaway Inc"]);
    expect(g[0].shares).toBe(1000);
    expect(g[0].value).toBe(10_000);
    expect(g[0].members).toHaveLength(3);
  });

  it("computes family pct as summed shares over shares outstanding", () => {
    expect(groupHolders(rows, 10_000)[0].pctOfShares).toBeCloseTo(10, 10);
  });

  it("leaves pct blank without shares outstanding or when a member pct is blank", () => {
    expect(groupHolders(rows, null)[0].pctOfShares).toBeNull();
    const multi = [row(1, "VANGUARD A", 5, { pctOfShares: null }), row(2, "VANGUARD B", 5)];
    expect(groupHolders(multi, 100)[0].pctOfShares).toBeNull();
  });

  it("keeps unmapped filers with the same name but different CIK separate", () => {
    const g = groupHolders([row(1, "Acme LLC", 5), row(2, "Acme LLC", 4)], 100);
    expect(g).toHaveLength(2);
  });

  it("sums Q/Q change only when every member has one", () => {
    const all = [row(1, "VANGUARD A", 5, { changeShares: 2 }), row(2, "VANGUARD B", 5, { changeShares: -1 })];
    expect(groupHolders(all, 100)[0].changeShares).toBe(1);
    const some = [row(1, "VANGUARD A", 5, { changeShares: 2 }), row(2, "VANGUARD B", 5)];
    expect(groupHolders(some, 100)[0].changeShares).toBeNull();
  });
});
