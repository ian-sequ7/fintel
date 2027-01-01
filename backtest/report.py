"""Render report.md from the per-year cohort table."""

from __future__ import annotations

import pandas as pd

from backtest.outcomes import BLOWUP, HORIZONS, bootstrap_ci

LABELS = {
    "D2_10y": "D2 history >= 10y (current)",
    "D2_5y": "D2 history >= 5y (alt)",
    "D3": "D3 worst 10y drawdown >= -60% (current)",
    "G1_cur": "G1 quarter revenue y/y >= 15% (current)",
    "G1_alt": "G1 TTM y/y >= 10% and 3y CAGR >= 7% (alt)",
    "G2_cur": "G2 quarter op. income and FCF > 0 (current)",
    "G2_alt": "G2 TTM op. income and FCF > 0 (alt)",
    "G3_cur": "G3 SBC < 10% or FCF-SBC >= 0 (current)",
    "G3_alt": "G3 diluted shares CAGR <= 1% (alt)",
    "G5": "G5 net cash or <= 2.5x EBITDA",
    "G4_tercile": "G4 alt: (FCF-SBC)/cap, top vs bottom tercile",
    "G4_yield4": "G4 alt: (FCF-SBC)/cap >= 4%",
    "composite_cur": "Current-testable (D1-D3, G1, G2, G3, G5; G4 and G6 omitted)",
    "composite_new": "Proposed (floors D1, D2-5y, G2-TTM, G5; top third by rank)",
}
NO_SHARES = "no recent share count filed by year-end"
BANNER = (
    "> NOT EVIDENCE FOR CHANGING RULES. Names were picked using what happened afterwards: they are large today, and this pilot also favors recent fast growers. Young or loss-making companies that failed a rule and then collapsed are absent; those that failed it and then soared are here. Likely direction: D2, D3, G2, G3, G5: fail cohorts are flattered, so the rules probably look worse than they were (D2 most; D3 keeps only drawdowns that recovered). G1 and growth composites: collapsed high-growth names are missing from the pass side and the pilot selects for growth, so G1's positive spread is probably overstated. Yield rules: missing value traps and surviving expensive growers both push against high yield; the negative spread is not reliable. Winners excluded: defined within this survivor set; does not generalize. These directions are reasoning, not measured."
)
SMALL_COHORT = 5  # average names per year below which a spread is mostly noise

PAIRS = [
    ("D2_10y", "D2_5y"),
    ("G1_cur", "G1_alt"),
    ("G2_cur", "G2_alt"),
    ("G3_cur", "G3_alt"),
    ("G4_tercile", "G4_yield4"),
    ("composite_cur", "composite_new"),
]


def summarize(yearly: pd.DataFrame) -> pd.DataFrame:
    """One row per rule: pooled means over years with bootstrap CIs and raw counts."""
    rows = []
    for rule, g in yearly.groupby("rule", sort=False):
        row: dict = {"rule": rule, "label": LABELS[rule]}
        for k in ("pass", "fail", "unknown", "na"):
            row[f"avg_n_{k}"] = g[f"n_{k}"].mean()
        for h in HORIZONS:
            for name in ("spread", "blowup_diff"):
                mean, lo, hi, n = bootstrap_ci(g[f"{name}_{h}y"])
                _, blo, bhi, _ = bootstrap_ci(g[f"{name}_{h}y"], block=h)
                row |= {f"{name}_{h}y": mean, f"{name}_{h}y_lo": lo, f"{name}_{h}y_hi": hi, f"{name}_{h}y_years": n}
                row |= {f"{name}_{h}y_block_lo": blo, f"{name}_{h}y_block_hi": bhi}
            for c in ("pass", "fail"):
                n = g[f"{c}_{h}y_n"].sum()
                row[f"{c}_{h}y_excess"] = g[f"{c}_{h}y_excess"].mean()
                row[f"{c}_{h}y_n"] = int(n)
                row[f"{c}_{h}y_blowups"] = int(g[f"{c}_{h}y_blowups"].sum())
        row["winners_failed"] = int(g["winners_failed"].sum())
        row["winners_decided"] = int(g["winners_decided"].sum())
        row["winners_undecided"] = int(g["winners_undecided"].sum())
        rows.append(row)
    return pd.DataFrame(rows)


def _pct(v: float) -> str:
    return "n/a" if pd.isna(v) else f"{100 * v:+.1f}"


def _ci(mean: float, lo: float, hi: float) -> str:
    if pd.isna(lo):
        return f"{_pct(mean)} (too few years)"
    zero = ", incl. 0" if lo <= 0 <= hi else ""
    return f"{_pct(mean)} [{_pct(lo)}, {_pct(hi)}{zero}]"


def _rate(k: int, n: int) -> str:
    return f"{100 * k / n:.1f}% ({k}/{n})" if n else "n/a"


def pooled_diff(r: pd.Series, h: int) -> float:
    """Pass-minus-fail blowup rate over all name-years (not averaged by year)."""
    if not r[f"pass_{h}y_n"] or not r[f"fail_{h}y_n"]:
        return float("nan")
    return r[f"pass_{h}y_blowups"] / r[f"pass_{h}y_n"] - r[f"fail_{h}y_blowups"] / r[f"fail_{h}y_n"]


def blowup_ci(r: pd.Series, h: int, kind: str = "") -> str:
    """Yearly-mean blowup diff with its CI; never shown as significant if the pooled diff has the
    opposite sign. `kind` = "_block" for the block bootstrap."""
    mean = r[f"blowup_diff_{h}y"]
    text = _ci(mean, r[f"blowup_diff_{h}y{kind}_lo"], r[f"blowup_diff_{h}y{kind}_hi"])
    if pooled_diff(r, h) * mean < 0:
        return f"{_pct(mean)} (pooled sign disagrees: not significant)"
    return text


def _table(head: list[str], rows: list[list]) -> str:
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    lines += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(lines)


def render(yearly: pd.DataFrame, summary: pd.DataFrame, coverage: pd.DataFrame, log: pd.DataFrame, meta: dict) -> str:
    s = summary.set_index("rule")
    main = [
        [
            r["label"],
            f"{r['avg_n_pass']:.0f} / {r['avg_n_fail']:.0f}"
            + (" (tiny)" if min(r["avg_n_pass"], r["avg_n_fail"]) < SMALL_COHORT else ""),
            *[
                _ci(r[f"spread_{h}y"], r[f"spread_{h}y_lo"], r[f"spread_{h}y_hi"]) + f" ({r[f'spread_{h}y_years']}y)"
                for h in HORIZONS
            ],
            _rate(r["winners_failed"], r["winners_decided"]),
            r["winners_undecided"],
        ]
        for _, r in s.iterrows()
    ]
    blow = [
        [
            r["label"],
            *[_rate(r[f"{c}_{h}y_blowups"], r[f"{c}_{h}y_n"]) for h in HORIZONS for c in ("pass", "fail")],
            *[x for h in HORIZONS for x in (_pct(pooled_diff(r, h)), blowup_ci(r, h))],
        ]
        for _, r in s.iterrows()
    ]
    block = [
        [
            r["label"],
            _ci(r["spread_3y"], r["spread_3y_block_lo"], r["spread_3y_block_hi"]),
            blowup_ci(r, 3, "_block"),
        ]
        for _, r in s.iterrows()
    ]
    pairs = []
    for cur, alt in PAIRS:
        a, b = (yearly[yearly["rule"] == k].set_index("year") for k in (cur, alt))
        diffs = []
        for h in HORIZONS:
            mean, lo, hi, _ = bootstrap_ci(b[f"pass_{h}y"] - a[f"pass_{h}y"])
            diffs.append(_ci(mean, lo, hi))
        for k in (cur, alt):
            r = s.loc[k]
            pairs.append(
                [
                    r["label"],
                    f"{r['avg_n_pass']:.0f}",
                    _pct(r["pass_1y_excess"]),
                    _pct(r["pass_3y_excess"]),
                    _rate(r["pass_3y_blowups"], r["pass_3y_n"]),
                    _rate(r["winners_failed"], r["winners_decided"]),
                    "" if k == cur else f"1y {diffs[0]}; 3y {diffs[1]}",
                ]
            )

    cov = _table(list(coverage.columns), coverage.astype(object).values.tolist())
    unknown = _table(
        ["rule", "UNKNOWN name-years", "N/A name-years"],
        [
            [LABELS[k], int(g["n_unknown"].sum()), int(g["n_na"].sum())]
            for k, g in yearly.groupby("rule", sort=False)
        ],
    )
    reasons = log.groupby(["kind", "reason"]).agg(events=("ticker", "size"), tickers=("ticker", "nunique")).reset_index()
    logtab, excl = (
        _table(["reason", "events", "tickers"], reasons[reasons["kind"] == k].drop(columns="kind").astype(object).values.tolist())
        for k in ("fallback", "excluded")
    )
    no_shares = log[log["reason"] == NO_SHARES].groupby("ticker").size()
    no_shares = ", ".join(f"{t} ({n}y)" for t, n in no_shares.items()) or "none"

    return f"""# Rule backtest, stage 1

{BANNER}

**Measured coverage:** {meta['n_tickers']} tickers with usable data out of {meta['eligible']} eligible in today's {meta['source']} ({meta['cached']} had cached companyfacts); {meta['name_years']} name-years, {meta['names_first']} names in {meta['first']} and {meta['names_last']} in {meta['last']}.

**Sample:** year-ends {meta['years']}.
{meta['pilot']}
Entry is the close of the first trading day after each year-end; returns are total returns,
equal-weighted. 3y windows exist only where they have finished. Blowup = return <= {100 * BLOWUP:.0f}%.

## Per rule: pass minus fail (percentage points)

Mean of yearly spreads with a 90% bootstrap CI over years; "incl. 0" means the data cannot tell
the spread from zero. "Winners excluded" = share of each year's top-decile 3y performers that the
rule failed (of those it could decide; UNKNOWN and N/A are "undecided"). "(tiny)" = a cohort averages
under {SMALL_COHORT} names a year: ignore that spread. D1 is the universe definition, so it has no fail cohort.

{_table(["rule", "avg n pass / fail", "1y spread", "3y spread", "winners excluded", "winners undecided"], main)}

## Blowup rates and pass-minus-fail difference (percentage points)

Rates and "pooled" differences use all name-years. "Mean of years" averages each year's difference
and carries the CI. The two weight years differently; where their signs disagree, nothing is claimed.

{_table(["rule", "1y pass", "1y fail", "3y pass", "3y fail", "1y diff, pooled", "1y diff, mean of years [CI]",
  "3y diff, pooled", "3y diff, mean of years [CI]"], blow)}

## 3y results with a 3-year block bootstrap

Consecutive 3y windows overlap, so the year-by-year bootstrap above understates uncertainty.

{_table(["rule", "3y spread", "3y blowup diff, mean of years"], block)}

## Composite definitions

- Current-testable: D1, D2 (10y), D3, G1, G2 all pass, plus the optional gates G3 and G5. G4 and G6
  are omitted (no historical estimates). An N/A gate is not applicable: companies need
  min(2, applicable optional gates), so both G3 and G5 normally and neither for banks/insurers. The
  live screen instead marks such banks INCOMPLETE ("judge manually").
- Proposed: floors D1, D2 (5y), G2-TTM, G5 (N/A does not block), then the top third of floor passers
  by rank. Banks/insurers have no yield or gross-profit input, so they cannot be ranked: they are
  UNKNOWN here unless they fail a floor.

## Current vs alternative (pass cohorts)

Excess is over VTI, in points. The last column is the alternative's pass-cohort return minus the current one's.

{_table(["rule", "avg n pass", "1y excess", "3y excess", "3y blowups", "winners excluded", "alt - current"], pairs)}

## Coverage

{cov}

{unknown}

Share-count fallbacks (every event is in `log.csv`):

{logtab}

## Limits

Every exclusion (an event is a ticker, or a ticker-year):

{excl}

Tickers with at least one year excluded for lack of a recent share count: {no_shares}.

- **Survivorship** (above) is the largest problem and cannot be fixed with these data.
- D2 spreads are the most distorted: the names failing it are young companies that are large today,
  the most survivor-selected group there is.
- UNKNOWN is large for G2 and the yield rules: the live extractor needs a recognized quarterly revenue
  tag, operating (or pre-tax) income for four quarters and gap-free cash-flow quarters.
- About 13 year-ends, fewer for 3y, with overlapping windows and one market regime. Wide CIs are expected.
- Many rules and variants are compared on one sample; some will look good by chance.
- G4 (PEG) and G6 (beats) are **not tested**: no historical analyst estimates. The yield rules are proposals, not G4.
- XBRL starts around 2009, so early year-ends have thin fundamentals and more UNKNOWNs.
- SEC facts are filtered by filing date; prices are today's Yahoo history (adjusted later, possibly revised).
- D2/D3 use Yahoo's first price date. Yahoo stitches some histories across different securities
  (DELL is corrected through `[history_start]`; other cases may not be). History is loaded from 2000.
- Bank/insurer detection uses filed tags plus today's sector; G3, G5 and the yield rules are N/A for them.
- Market cap uses one share count times one price; multi-class companies can be mis-sized. The last
  fallback is a period-average diluted count, and for share classes with very different prices
  (BRK) it can be badly wrong.
- Foreign filers are excluded (their share counts are not in listed-ADR units).
- Debt, FCF and SBC come from tag heuristics built for the live screen, not audited on old filings.
- The proposed rank uses gross profits/assets only where gross profit or cost of revenue is tagged
  ({meta['one_leg']} of {meta['ranked']} ranked name-years ranked on yield alone).
"""
