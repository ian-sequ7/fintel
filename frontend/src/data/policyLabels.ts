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

/** Definitions shown as tooltips (match adapters/sec_facts.py annual_metrics). */
export const RANK_TIPS: Record<string, string> = {
  "roic_proxy_%":
    "Latest fiscal year's operating income x 0.79 (flat tax) / (latest equity + long-term debt). One year only, cash not netted, so cash-rich or bank-like companies read differently from a standard ROIC.",
  "opm_avg_%": "Average operating margin over the last 9 fiscal years (SEC 10-K; pre-tax income where no operating-income line).",
  fcf_conversion: "Sum of free cash flow / sum of net income over the last 9 fiscal years.",
  "fcf_margin_avg_%": "Average of (operating cash flow - capex) / revenue per fiscal year.",
  rev_decline_yrs: "Number of years revenue fell, within the last 9 fiscal years.",
  "opm_min_%": "Lowest annual operating margin in the last 9 fiscal years.",
  "rev_cagr_5y_%": "Revenue compound annual growth over the last 5 fiscal years.",
  "shares_chg_4y_%": "Change in diluted share count over 4 fiscal years (split-adjusted).",
};

/** Personal checks (D4, D5, G7) stay private: never render them on public pages. */
export const PUBLIC_CHECK_CODES: readonly string[] = ["D1", "D2", "D3", "G1", "G2", "G3", "G4", "G5", "G6"];
