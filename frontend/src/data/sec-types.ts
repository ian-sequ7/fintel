/** Shape of frontend/public/data/sec/{TICKER}.json (schema 1). Written by orchestration/sec_shards.py. */

export interface SecSourceFiling {
  accession: string;
  form: string;
  filed: string;
}

export interface SecStatementBlock {
  periods: string[];
  lines: Record<string, (number | null)[]>;
  /** line -> XBRL tag used ("ocf - capex" for the derived fcf line) */
  tags: Record<string, string>;
  /** Presentation currency of a foreign (ifrs-full) filer; absent means USD. */
  currency?: string;
}

export interface SecInsiderRow {
  transaction_date: string | null;
  transaction_code: string;
  shares_change: number | null;
  transaction_price: number | null;
  acquired_disposed: string | null;
  shares_after: number | null;
  name: string;
  title: string;
  accession: string;
  is10b5_1: boolean;
  filed: string;
}

export interface SecInsiders {
  windowDays: number;
  asOf: string;
  accessions: string[];
  rows: SecInsiderRow[];
  summary: { buys: number; sells: number; buyValue: number; sellValue: number; valuePartial?: boolean };
  error?: string;
}

export interface SecHolderRow {
  cik: number;
  name: string;
  shares: number;
  value: number;
  pctOfShares: number | null;
  changeShares: number | null;
  changeType: "ADDED" | "TRIMMED" | "UNCHANGED" | null;
}

export interface SecHolders13f {
  period: string;
  datasetFile: string;
  rows: SecHolderRow[];
  filers: number;
}

export interface SecGate {
  code: string;
  result: string;
  value: string | null;
  source: string | null;
  asOf: string | null;
}

export interface SecShard {
  schema: 1;
  ticker: string;
  cik: number;
  generatedAt: string;
  sourceFiling: SecSourceFiling | null;
  sharesOutstanding: { value: number; asOf: string } | null;
  financials: { annual: SecStatementBlock; quarterly: SecStatementBlock } | null;
  insiders: SecInsiders | null;
  holders13f: SecHolders13f | null;
  gates: SecGate[];
}
