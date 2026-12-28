/**
 * Display-only grouping of 13F filers into fund families (one family often files under several CIKs).
 * Pure: no fs, safe in tests. Totals sum separate filers, so sub-advisers can double-count.
 */
import type { SecHolderRow } from "./sec-types";

/** First match wins, so more specific patterns go before broader ones (BNY Mellon before generic "Bank of"). */
const FAMILY_PATTERNS: [string, RegExp][] = [
  ["Vanguard", /\bvanguard\b/i],
  ["BlackRock", /\bblackrock\b/i],
  ["State Street", /\bstate street\b/i],
  ["Fidelity / FMR", /^fmr\b|\bfidelity\b/i],
  ["Geode", /\bgeode capital\b/i],
  ["Morgan Stanley", /\bmorgan stanley\b/i],
  ["JPMorgan", /\bj\.?p\.? ?morgan\b/i],
  ["Goldman Sachs", /\bgoldman sachs\b/i],
  ["Northern Trust", /\bnorthern trust\b/i],
  ["T. Rowe Price", /\bt\.? ?rowe price\b/i],
  ["Capital Group", /\bcapital (group|research|world|international)\b/i],
  ["Invesco", /\binvesco\b/i],
  ["UBS", /\bubs\b/i],
  ["BNY Mellon", /\bbank of new york\b|\bbny\b|\bmellon\b/i],
  ["Charles Schwab", /\bschwab\b/i],
  ["Dimensional", /\bdimensional fund\b/i],
  ["Wellington", /\bwellington management\b/i],
  ["Norges Bank", /\bnorges bank\b/i],
  ["Amundi", /\bamundi\b/i],
  ["Legal & General", /\blegal (&|and) general\b/i],
  ["Bank of America / Merrill", /\bbank of america\b|\bmerrill\b/i],
];

/** Family name for a filer, or null when it is not in the curated map. */
export function familyOf(name: string): string | null {
  for (const [family, re] of FAMILY_PATTERNS) if (re.test(name)) return family;
  return null;
}

export interface HolderFamily {
  name: string;
  shares: number;
  value: number;
  /** Percent of shares outstanding; null when unknown or any member's own % is blank (multi-class). */
  pctOfShares: number | null;
  /** Summed Q/Q share change; null unless every member has one. */
  changeShares: number | null;
  members: SecHolderRow[];
}

/** Group rows by family (unmapped filers stay alone under their own name), largest first. */
export function groupHolders(rows: SecHolderRow[], sharesOutstanding: number | null | undefined): HolderFamily[] {
  const groups = new Map<string, SecHolderRow[]>();
  for (const r of rows) {
    const label = r.name || `CIK ${r.cik}`;
    const key = familyOf(label) ?? `filer:${r.cik}`;
    const list = groups.get(key);
    if (list) list.push(r);
    else groups.set(key, [r]);
  }
  const families: HolderFamily[] = [];
  for (const [key, members] of groups) {
    const shares = members.reduce((s, m) => s + m.shares, 0);
    const value = members.reduce((s, m) => s + m.value, 0);
    const pctKnown = !!sharesOutstanding && sharesOutstanding > 0 && members.every((m) => m.pctOfShares !== null);
    const changeKnown = members.every((m) => m.changeShares !== null);
    families.push({
      name: key.startsWith("filer:") ? members[0].name || `CIK ${members[0].cik}` : key,
      shares,
      value,
      pctOfShares: pctKnown ? (shares / (sharesOutstanding as number)) * 100 : null,
      changeShares: changeKnown ? members.reduce((s, m) => s + (m.changeShares as number), 0) : null,
      members,
    });
  }
  return families.sort((a, b) => b.shares - a.shares);
}
