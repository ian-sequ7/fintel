"""
Per-ticker SEC shards: frontend/public/data/sec/{T}.json (schema 1, SEC-derived data only).

Incremental by design, because the committed shard is the cache:
- one submissions call per ticker drives everything below;
- companyfacts is refetched only when the newest 10-K/10-Q/20-F/40-F accession differs from the
  shard's sourceFiling;
- only Form 4 accessions the shard has not seen are downloaded;
- 13F holders Q/Q change is computed against the previous shard;
- a shard whose content is unchanged is not rewritten, so git churn stays low
  (`_index.json` carries the per-run timestamp instead).

Context only (IPS rule 12): nothing here feeds a verdict or rank.
build_shards() never raises for a ticker: a failure keeps that ticker's previous shard.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import time
from pathlib import Path

from adapters import sec_13f_dataset, sec_13f_v2, sec_facts, sec_form4

log = logging.getLogger(__name__)

SCHEMA = 1
ROOT = Path(__file__).resolve().parent.parent
SHARD_DIR = ROOT / "frontend" / "public" / "data" / "sec"
REPORT_PATH = ROOT / "frontend" / "src" / "data" / "report.json"
UNIVERSE_PATH = ROOT / "config" / "universe.json"
HOLDERS_CACHE = sec_13f_dataset.CACHE_DIR
SEC_GATE_CODES = frozenset({"G1", "G2", "G3", "G5"})  # explicit allowlist: never Yahoo-fed checks
SOURCE_FORMS = ("10-K", "10-Q", "20-F", "40-F")
WINDOW_DAYS = 90
MAX_INSIDER_ROWS = 200
MAX_CONSECUTIVE_FAILURES = 5
HOLDERS_MIN_REMAINING_S = 1500
TIME_BUDGET_S = 2400  # whole run; the next run resumes (shards are the cache)


# Bump when sec_facts.statements() output changes so committed shards re-extract
# financials on the next run (v2: per-share lines on one split basis; v3: ifrs-full + currency;
# v4: all annual forms, predecessor CIKs, revenue fallbacks; v5: preTaxIncome line).
STATEMENTS_VERSION = 5


def universe_from_report(path: Path = UNIVERSE_PATH) -> list[str]:
    """Tickers in the committed universe (config/universe.json)."""
    data = json.loads(path.read_text())
    return sorted({s["ticker"] for s in data.get("tickers", []) if s.get("ticker")})


def read_shard(ticker: str, shard_dir: Path = SHARD_DIR) -> dict | None:
    p = shard_dir / f"{ticker}.json"
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text())
    except json.JSONDecodeError:
        return None
    return data if data.get("schema") == SCHEMA else None


# ---------------------------------------------------------------------------
# Pure helpers (unit-tested)
# ---------------------------------------------------------------------------


def newest_source_filing(sub: dict) -> dict | None:
    """Most recently filed 10-K/10-Q/20-F/40-F in the submissions `recent` block."""
    r = sub.get("filings", {}).get("recent", {})
    best: dict | None = None
    for acc, form, filed in zip(
        r.get("accessionNumber", []),
        r.get("form", []),
        r.get("filingDate", []),
        strict=False,
    ):
        if form in SOURCE_FORMS and (
            best is None or (filed, acc) > (best["filed"], best["accession"])
        ):
            best = {"accession": acc, "form": form, "filed": filed}
    return best


def shares_outstanding(facts: dict) -> dict | None:
    """Latest dei EntityCommonStockSharesOutstanding as {value, asOf}; None when absent."""
    rows = (
        facts.get("facts", {})
        .get("dei", {})
        .get("EntityCommonStockSharesOutstanding", {})
        .get("units", {})
        .get("shares", [])
    )
    if not rows:
        return None
    r = max(rows, key=lambda x: (x.get("end", ""), x.get("filed", "")))
    return {"value": int(r["val"]), "asOf": r["end"]}


def insider_window_summary(
    rows: list[dict], as_of: dt.date, days: int = WINDOW_DAYS
) -> dict:
    """Open-market buys (P) and sells (S) by transaction date within the window."""
    start = (as_of - dt.timedelta(days=days)).isoformat()
    out: dict = {"buys": 0, "sells": 0, "buyValue": 0.0, "sellValue": 0.0}
    partial = False
    for r in rows:
        d = r.get("transaction_date") or ""
        code = (r.get("transaction_code") or "").upper()
        if not start <= d <= as_of.isoformat() or code not in ("P", "S"):
            continue
        price = r.get("transaction_price")
        partial = partial or not price  # no price: counted in buys/sells, absent from the value
        value = (r.get("shares_change") or 0) * (price or 0)
        key = "buy" if code == "P" else "sell"
        out[f"{key}s"] += 1
        out[f"{key}Value"] += value
    out["buyValue"], out["sellValue"] = (
        round(out["buyValue"], 2),
        round(out["sellValue"], 2),
    )
    if partial:
        out["valuePartial"] = True
    return out


def merge_insiders(
    prev: dict | None,
    new_rows: list[dict],
    refs: list[sec_form4.Form4Ref],
    failed: set[str],
    as_of: dt.date,
) -> dict:
    """Window = filings in `refs`. Rows of accessions already seen come from the previous shard."""
    in_window = {r.accession for r in refs}
    rows = [
        r for r in (prev or {}).get("rows", []) if r["accession"] in in_window
    ] + new_rows
    rows.sort(
        key=lambda r: (r.get("transaction_date") or "", r["accession"]), reverse=True
    )
    seen = sorted(
        (in_window & set((prev or {}).get("accessions", [])))
        | {r.accession for r in refs if r.accession not in failed}
    )
    out = {
        "windowDays": WINDOW_DAYS,
        "asOf": as_of.isoformat(),
        "accessions": seen,
        "rows": rows[:MAX_INSIDER_ROWS],
        "summary": insider_window_summary(rows, as_of),
    }
    if failed:
        out["error"] = (
            f"{len(failed)} Form 4 filing(s) could not be fetched; retried next run"
        )
    return out


def add_changes(
    rows: list[dict],
    prev: dict | None,
    period: str,
    shares_out: int | None,
    single_class: bool,
) -> list[dict]:
    """Add pctOfShares and Q/Q change to dataset rows.

    Change is vs the previous shard's top-N, so a holder missing there has unknown change (null),
    not NEW. Same period as the previous shard: the previous change fields are kept.
    """
    prev_rows = {r["cik"]: r for r in (prev or {}).get("rows", [])}
    same_period = bool(prev) and prev.get("period") == period
    out = []
    for r in rows:
        pct = None
        if single_class and shares_out:
            pct = round(r["shares"] / shares_out * 100, 3)
            pct = pct if pct <= 100 else None
        p = prev_rows.get(r["cik"])
        change, kind = None, None
        if same_period and p:
            change, kind = p.get("changeShares"), p.get("changeType")
        elif p and not same_period and p["shares"] > 0:
            change = r["shares"] - p["shares"]
            frac = r["shares"] / p["shares"] - 1
            kind = (
                "UNCHANGED"
                if abs(frac) <= sec_13f_v2.BAND
                else ("ADDED" if frac > 0 else "TRIMMED")
            )
        out.append(
            {
                "cik": r["cik"],
                "name": r["name"],
                "shares": r["shares"],
                "value": round(r["value"], 2),
                "pctOfShares": pct,
                "changeShares": change,
                "changeType": kind,
            }
        )
    return out


def sec_gates(policy_row: dict | None) -> list[dict]:
    """SEC-sourced checks of a policy-screen row as {code, result, value, source, asOf}."""
    if not policy_row:
        return []
    return [
        {
            "code": c["code"],
            "result": c["result"],
            "value": c.get("value"),
            "source": c.get("source"),
            "asOf": c.get("as_of"),
        }
        for c in policy_row.get("checks", [])
        if c.get("code") in SEC_GATE_CODES and str(c.get("source", "")).startswith("SEC")
    ]


def _comparable(shard: dict) -> dict:
    s = dict(shard)
    s.pop("generatedAt", None)
    s["insiders"] = {k: v for k, v in (s.get("insiders") or {}).items() if k != "asOf"}
    return s


# ---------------------------------------------------------------------------
# Fetch + assemble
# ---------------------------------------------------------------------------


def build_shard(
    ticker: str,
    cik: int,
    prev: dict | None,
    as_of: dt.date,
    holders: dict | None,
    multi_class: bool,
    gates: list[dict] | None = None,
) -> dict:
    """One ticker. Raises SecError if the submissions call fails (caller keeps the old shard)."""
    sub = sec_form4.get_submissions(cik)
    source = newest_source_filing(sub)

    # Financials: only when the newest periodic filing changed.
    reuse = bool(
        prev
        and source
        and prev.get("sourceFiling", {}).get("accession") == source["accession"]
        and (prev.get("financials") or {}).get("version") == STATEMENTS_VERSION
    )
    if reuse and prev.get("financials"):
        financials, shares_out = prev["financials"], prev.get("sharesOutstanding")
    else:
        facts = sec_facts.merge_company_facts(
            *(
                sec_facts.company_facts(c, max_age_hours=0)
                for c in [cik, *sec_facts.PREDECESSOR_CIKS.get(cik, [])]
            )
        )
        financials, shares_out = sec_facts.statements(facts), shares_outstanding(facts)
        financials["version"] = STATEMENTS_VERSION

    # Form 4: fetch only unseen accessions.
    refs = sec_form4.list_form4(sub, as_of - dt.timedelta(days=WINDOW_DAYS))
    prev_ins = (prev or {}).get("insiders")
    seen = set((prev_ins or {}).get("accessions", []))
    new_rows: list[dict] = []
    failed: set[str] = set()
    for ref in (r for r in refs if r.accession not in seen):
        try:
            new_rows += sec_form4.fetch_rows(cik, [ref])
        except sec_facts.SecError as e:
            log.info("%s Form 4 %s: %s", ticker, ref.accession, e)
            failed.add(ref.accession)
    insiders = merge_insiders(prev_ins, new_rows, refs, failed, as_of)

    # 13F holders: from the data set when available, else keep the previous block.
    prev_h = (prev or {}).get("holders13f")
    h13f = prev_h
    if holders is not None:
        d = holders["byTicker"].get(ticker)
        if d is not None:
            h13f = {
                "period": holders["period"],
                "datasetFile": holders["datasetFile"],
                "rows": add_changes(
                    d["rows"],
                    prev_h,
                    holders["period"],
                    (shares_out or {}).get("value"),
                    not multi_class,
                ),
                "filers": d["filers"],
            }

    shard = {
        "schema": SCHEMA,
        "ticker": ticker,
        "cik": cik,
        "generatedAt": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "sourceFiling": source,
        "sharesOutstanding": shares_out,
        "financials": financials,
        "insiders": insiders,
        "holders13f": h13f,
        "gates": gates if gates is not None else (prev or {}).get("gates", []),
    }
    if prev and _comparable(prev) == _comparable(shard):
        # Unchanged content keeps its stamps, so write_shard leaves the file alone. insiders.asOf
        # moves every day; without this every refresh rewrote all ~924 shards.
        shard["generatedAt"] = prev["generatedAt"]
        prev_asof = (prev.get("insiders") or {}).get("asOf")
        if shard.get("insiders") is not None and prev_asof is not None:
            shard["insiders"] = {**shard["insiders"], "asOf": prev_asof}
    return shard


def write_shard(shard: dict, shard_dir: Path = SHARD_DIR) -> bool:
    """Write the shard when its content changed. Returns True if written."""
    shard_dir.mkdir(parents=True, exist_ok=True)
    p = shard_dir / f"{shard['ticker']}.json"
    text = json.dumps(shard, separators=(",", ":"), ensure_ascii=False) + "\n"
    if p.exists() and p.read_text() == text:
        return False
    p.write_text(text)
    return True


def newest_dataset_name() -> str:
    """File name of the newest 13F data set zip (one page fetch)."""
    page = sec_facts.get_text(sec_13f_dataset.DATASETS_PAGE)
    return sec_13f_dataset.newest_zip_url(page).rsplit("/", 1)[-1]


def read_index(shard_dir: Path = SHARD_DIR) -> dict:
    try:
        return json.loads((shard_dir / "_index.json").read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def load_holders(universe: set[str], cache_dir: Path = HOLDERS_CACHE) -> dict:
    """Processed 13F data set for the universe; parsed once per zip and cached next to it."""
    page = sec_facts.get_text(sec_13f_dataset.DATASETS_PAGE)
    url = sec_13f_dataset.newest_zip_url(page)
    name = url.rsplit("/", 1)[-1]
    cached = cache_dir / f"holders_{name}.json"
    if cached.exists():
        data = json.loads(cached.read_text())
        if universe <= set(data.get("universe", [])):
            return data
    zip_path = sec_13f_dataset.download(url, cache_dir)
    data = sec_13f_dataset.process_zip(zip_path, universe)
    data["universe"] = sorted(universe)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached.write_text(json.dumps(data, separators=(",", ":")))
    return data


def build_shards(
    universe: list[str],
    *,
    shard_dir: Path = SHARD_DIR,
    policy_rows: list[dict] | None = None,
    with_holders: bool = True,
    as_of: dt.date | None = None,
    time_budget_s: float = TIME_BUDGET_S,
    holders: dict | None = None,
    deadline: float | None = None,
) -> dict:
    """Write shards for the universe. Never raises; returns {written, unchanged, errors[]}."""
    as_of = as_of or dt.date.today()
    errors: list[str] = []
    result = {"written": 0, "unchanged": 0, "errors": errors, "holdersPeriod": None}
    try:
        cik_map = sec_facts.ticker_cik_map()
    except Exception as e:  # noqa: BLE001 - section must never raise
        errors.append(f"ticker to CIK map unavailable: {type(e).__name__}: {e}")
        return result
    per_cik: dict[int, int] = {}
    for c in cik_map.values():
        per_cik[c] = per_cik.get(c, 0) + 1
    if deadline is not None and deadline - time.monotonic() < HOLDERS_MIN_REMAINING_S:
        with_holders = False  # 13F zip + CUSIP resolution can take ~20 min cold
        errors.append("13F data set skipped: not enough time left before the deadline")
    prev_index = read_index(shard_dir)
    prev_dataset = prev_index.get("holdersDataset")
    dataset_name = prev_dataset  # carried forward unless this run loads or confirms a new one
    if holders is None and with_holders:
        try:
            dataset_name = newest_dataset_name()
            if dataset_name == prev_dataset and all(
                read_shard(t, shard_dir) for t in universe
            ):
                pass  # same data set, every shard exists: holders are carried forward
            else:
                holders = load_holders(set(universe))
                errors.extend(holders.get("errors", []))
        except Exception as e:  # noqa: BLE001
            dataset_name = prev_dataset
            errors.append(f"13F data set unavailable: {type(e).__name__}: {e}")
    elif holders is not None:
        dataset_name = holders.get("datasetFile", prev_dataset)
    result["holdersPeriod"] = (holders or {}).get("period") or prev_index.get(
        "holdersPeriod"
    )
    rows_by_ticker = {r["ticker"]: r for r in policy_rows or []}
    # A screen that ran: unscreened tickers get no gates (stale years-old gates were kept forever).
    # No screen this run (policy_rows None/empty): keep each shard's previous gates.
    screened = bool(policy_rows)

    start = time.monotonic()
    consecutive = 0
    skipped = False
    for t in universe:
        if (
            consecutive >= MAX_CONSECUTIVE_FAILURES
            or time.monotonic() - start > time_budget_s
            or (deadline is not None and time.monotonic() > deadline)
        ):
            errors.append(f"{t}: skipped (SEC unavailable or time budget exceeded)")
            skipped = True
            continue
        cik = cik_map.get(t.upper().replace(".", "-"))
        if cik is None:
            errors.append(f"{t}: no CIK in SEC ticker list")
            continue
        try:
            shard = build_shard(
                t,
                cik,
                read_shard(t, shard_dir),
                as_of,
                holders,
                per_cik.get(cik, 1) > 1,
                sec_gates(rows_by_ticker[t]) if t in rows_by_ticker else ([] if screened else None),
            )
            result["written" if write_shard(shard, shard_dir) else "unchanged"] += 1
            consecutive = 0
        except Exception as e:  # noqa: BLE001 - one ticker must not stop the run
            consecutive += 1
            skipped = True  # this ticker may lack the new holders block
            errors.append(f"{t}: {type(e).__name__}: {e}")
    index = {
        "schema": SCHEMA,
        "checkedAt": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "count": len(list(shard_dir.glob("*.json")))
        - (1 if (shard_dir / "_index.json").exists() else 0),
        "holdersPeriod": result["holdersPeriod"],
        # Set only after a loop that skipped nothing, so a partial run retries the data set.
        "holdersDataset": prev_dataset if skipped else dataset_name,
        "errorCount": len(errors),
    }
    shard_dir.mkdir(parents=True, exist_ok=True)
    (shard_dir / "_index.json").write_text(
        json.dumps(index, separators=(",", ":")) + "\n"
    )
    return result
