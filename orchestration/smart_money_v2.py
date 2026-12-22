"""
Smart Money v2: report.smartMoneyV2 built from free SEC data (13F-HR, N-PORT-P) + OpenFIGI.

Context only (IPS rule 12): nothing here feeds verdict, reason or rank.
build_smart_money_v2() never raises; failures are returned in the `errors` list.
"""

from __future__ import annotations

import datetime as dt
import time
from pathlib import Path

from adapters import openfigi, sec_13f_v2, sec_nport

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "smart_money.toml"
CONGRESS_LABEL = (
    "NANC copies disclosed trades of Democratic members of Congress; holdings as of {as_of}. "
    "Context only. Evidence that copying Congress beats the market is weak. "
    "One-sided: disclosure and filing lag make this curiosity, not an edge."
)


MAX_CONSECUTIVE_FAILURES = 2
TIME_BUDGET_S = 240  # whole 13F section; warm runs take ~15 s, cold ~80 s


def _load_config(path: Path = CONFIG_PATH) -> dict:
    try:
        import tomllib
    except ModuleNotFoundError:  # Python < 3.11
        import tomli as tomllib
    with open(path, "rb") as f:
        return tomllib.load(f)


def _empty(errors: list[str]) -> dict:
    return {
        "generatedAt": dt.datetime.now(dt.timezone.utc).isoformat(),
        "latestPeriod": "",
        "coverage": {"mappedValuePct": 0.0, "unmappedRows": 0},
        "funds": [],
        "byTicker": {},
        "congress": {"nanc": None, "kruz": None, "note": CONGRESS_LABEL.format(as_of="n/a")},
        "errors": errors,
        "warnings": [],
    }


def _by_ticker(
    holdings: dict[str, sec_13f_v2.Holding], tickers: dict[str, str | None]
) -> dict[str, sec_13f_v2.Holding]:
    """Re-key CUSIP holdings by ticker (two CUSIPs of one ticker are summed); drops unmapped."""
    out: dict[str, sec_13f_v2.Holding] = {}
    for cusip, h in holdings.items():
        t = tickers.get(cusip)
        if not t:
            continue
        if t in out:
            out[t].shares += h.shares
            out[t].value += h.value
        else:
            out[t] = sec_13f_v2.Holding(h.name, h.shares, h.value)
    return out


def build_fund(
    meta: dict,
    snaps: list[sec_13f_v2.Snapshot],
    tickers: dict[str, str | None],
    newest_period: str,
) -> dict:
    cur = snaps[0]
    prev = snaps[1] if len(snaps) > 1 else None
    total = sum(h.value for h in cur.holdings.values())
    changes = sec_13f_v2.diff_holdings(
        _by_ticker(cur.holdings, tickers),
        _by_ticker(prev.holdings, tickers) if prev else None,
    )
    positions = [
        {
            "ticker": c.key,
            "name": c.name,
            "shares": c.shares,
            "value": round(c.value, 2),
            "weightPct": round(c.value / total * 100, 3) if total else 0.0,
            "change": c.change,
            "sharesPrev": c.shares_prev,
            "changePct": c.change_pct,
            "note": c.note,
        }
        for c in changes
    ]
    positions.sort(key=lambda p: (-p["weightPct"], p["ticker"]))
    return {
        "cik": meta["cik"],
        "name": meta["name"],
        "manager": meta["manager"],
        "period": cur.period,
        "filed": cur.filed,
        "prevPeriod": prev.period if prev else None,
        "stale": sec_13f_v2.is_stale(cur.period, newest_period),
        "top10WeightPct": round(sum(p["weightPct"] for p in positions[:10]), 3),
        "positions": positions,
    }


def build_by_ticker(funds: list[dict]) -> dict[str, dict]:
    """Per-ticker holders and change lists (fund names). Stale funds are excluded."""
    out: dict[str, dict] = {}
    keys = {
        "ADDED": "added",
        "TRIMMED": "trimmed",
        "NEW": "new",
        "SOLD_OUT": "soldOut",
    }
    for f in funds:
        if f["stale"]:
            continue
        for p in f["positions"]:
            e = out.setdefault(
                p["ticker"],
                {"holders": [], "added": [], "trimmed": [], "new": [], "soldOut": []},
            )
            if p["change"] != "SOLD_OUT":
                e["holders"].append(f["name"])
            if p["change"] in keys:
                e[keys[p["change"]]].append(f["name"])
    return dict(sorted(out.items()))


def _congress_block(report: sec_nport.NportReport, tickers: dict[str, str | None]) -> dict:
    holdings = [
        {
            "ticker": h.ticker or (tickers.get(h.cusip) if h.cusip else None),
            "name": h.name,
            "weightPct": round(h.pct, 4),
        }
        for h in report.holdings
    ]
    holdings.sort(key=lambda h: -h["weightPct"])
    return {"asOf": report.as_of, "filed": report.filed, "holdings": holdings}


def _build_congress(cfg: dict, errors: list[str]) -> tuple[dict | None, dict | None, str]:
    nanc = kruz = None
    note = ""
    reports: dict[str, sec_nport.NportReport] = {}
    cc = cfg.get("congress", {})
    try:
        n = cc["nanc"]
        r = sec_nport.fetch_latest(n["cik"], n["series_id"])
        if r is None:
            errors.append("NANC: no NPORT-P found for series")
        else:
            reports["nanc"] = r
    except Exception as e:  # noqa: BLE001 - section must never raise
        errors.append(f"NANC: {type(e).__name__}: {e}")
    kruz_sym = cc.get("kruz", {}).get("ticker")
    if kruz_sym:
        try:
            found = sec_nport.find_series_by_symbol(kruz_sym)
            if found is None:
                note = f" {kruz_sym} was not found in SEC fund listings (possibly closed) and is omitted."
            else:
                r = sec_nport.fetch_latest(*found)
                if r is None:
                    note = f" {kruz_sym} has no NPORT-P on file and is omitted."
                else:
                    reports["kruz"] = r
        except Exception as e:  # noqa: BLE001
            errors.append(f"{kruz_sym}: {type(e).__name__}: {e}")

    need = {
        h.cusip: h.name
        for r in reports.values()
        for h in r.holdings
        if not h.ticker and h.cusip
    }
    tickers: dict[str, str | None] = {}
    if need:
        res = openfigi.resolve(need)
        tickers = res.mapping
        errors.extend(res.errors)
    if "nanc" in reports:
        nanc = _congress_block(reports["nanc"], tickers)
    if "kruz" in reports:
        kruz = _congress_block(reports["kruz"], tickers)
    as_of = nanc["asOf"] if nanc else "n/a"
    return nanc, kruz, CONGRESS_LABEL.format(as_of=as_of) + note


def _build() -> dict:
    cfg = _load_config()
    errors: list[str] = []
    warnings: list[str] = []  # data notices (e.g. unit fixes) that are NOT failures
    fetched: list[tuple[dict, list[sec_13f_v2.Snapshot]]] = []
    # Circuit breaker + time budget: a hung or down SEC must not eat the CI timeout.
    start = time.monotonic()
    consecutive_failures = 0
    for meta in cfg["funds"]:
        if consecutive_failures >= MAX_CONSECUTIVE_FAILURES or time.monotonic() - start > TIME_BUDGET_S:
            errors.append(f"{meta['name']}: skipped (SEC unavailable or time budget exceeded)")
            continue
        try:
            snaps = sec_13f_v2.fetch_snapshots(meta["cik"])
            fetched.append((meta, snaps))
            consecutive_failures = 0
            for w in snaps[0].warnings:
                warnings.append(f"{meta['name']} {snaps[0].period}: {w}")
        except Exception as e:  # noqa: BLE001 - one fund failing must not drop the rest
            consecutive_failures += 1
            errors.append(f"{meta['name']} (CIK {meta['cik']}): {type(e).__name__}: {e}")

    need = {c: h.name for _, snaps in fetched for s in snaps for c, h in s.holdings.items()}
    res = openfigi.resolve(need)
    errors.extend(res.errors)

    newest = max((snaps[0].period for _, snaps in fetched), default="")
    funds = [build_fund(meta, snaps, res.mapping, newest) for meta, snaps in fetched]

    latest = [h for _, snaps in fetched for h in [(c, x) for c, x in snaps[0].holdings.items()]]
    total_value = sum(h.value for _, h in latest)
    mapped_value = sum(h.value for c, h in latest if res.mapping.get(c))
    nanc, kruz, note = _build_congress(cfg, errors)

    return {
        "generatedAt": dt.datetime.now(dt.timezone.utc).isoformat(),
        "latestPeriod": newest,
        "coverage": {
            "mappedValuePct": round(mapped_value / total_value * 100, 2) if total_value else 0.0,
            "unmappedRows": sum(1 for c, _ in latest if not res.mapping.get(c)),
        },
        "funds": funds,
        "byTicker": build_by_ticker(funds),
        "congress": {"nanc": nanc, "kruz": kruz, "note": note},
        "errors": errors,
        "warnings": warnings,
    }


def build_smart_money_v2() -> dict:
    """Never raises: any failure becomes an empty section plus an error string."""
    try:
        return _build()
    except Exception as e:  # noqa: BLE001
        return _empty([f"smart money v2 failed: {type(e).__name__}: {e}"])



