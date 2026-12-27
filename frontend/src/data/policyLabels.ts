/** Human labels for the policy rank metrics (keys come from the Python rank step). */
export const RANK_LABELS: Record<string, string> = {
  "roic_proxy_%": "ROIC proxy %",
  "opm_avg_%": "Op margin avg %",
  fcf_conversion: "FCF / net income",
  "fcf_margin_avg_%": "FCF margin avg %",
  rev_decline_yrs: "Revenue-decline yrs",
  "opm_min_%": "Worst op margin %",
  "maxdd_10y_%": "Worst 10y drop %",
  "rev_cagr_5y_%": "Revenue CAGR 5y %",
  "fcf_yield_%": "FCF yield %",
  fwd_pe: "Forward P/E",
  "shares_chg_4y_%": "Share count chg 4y %",
};

/** Personal checks (D4, D5, G7) stay private: never render them on public pages. */
export const PUBLIC_CHECK_CODES: readonly string[] = ["D1", "D2", "D3", "G1", "G2", "G3", "G4", "G5", "G6"];
