"""Compare Yahoo with Tiingo on a sample of living companies."""

from __future__ import annotations

import datetime as dt
import json
import random
from pathlib import Path

from . import config, prices
from .yahoo import living, yahoo_path


def sample(
    universe: dict, n: int = config.CROSSCHECK_SAMPLE, seed: int = 0
) -> list[prices.Target]:
    """Living targets, spread over size thirds and decades of listing."""
    wanted = living(universe)  # ordered by largest float
    strata: dict[tuple, list] = {}
    for rank, target in enumerate(wanted):
        strata.setdefault((rank * 3 // len(wanted), target[1][:3]), []).append(target)
    rng = random.Random(seed)
    queues = [strata[k] for k in sorted(strata)]
    for queue in queues:
        rng.shuffle(queue)
    out: list[prices.Target] = []
    while len(out) < min(n, len(wanted)):
        out += [q.pop() for q in queues if q][: n - len(out)]
    return out


def _series(path: Path) -> list[dict] | None:
    if not path.exists():
        return None
    cached = json.loads(path.read_text())
    return cached["rows"] if cached["status"] == "ok" else None


def _split_adjusted(rows: dict[str, dict], days: list[str]) -> tuple[list, set]:
    """(closes adjusted for splits within `days`, split dates)."""
    adjusted, later, splits = [], 1.0, set()
    for d in reversed(days):
        adjusted.append(rows[d]["close"] / later)
        factor = rows[d].get("splitFactor") or 1.0
        if factor != 1.0:
            splits.add(d)
            later *= factor
    return adjusted[::-1], splits


def _share(a: list[float], b: list[float]) -> float:
    close = sum(
        abs(x - y) <= config.CROSSCHECK_PRICE_TOLERANCE * abs(y) for x, y in zip(a, b)
    )
    return close / len(a)


def _return_share(
    a: list[float], b: list[float], window: int, tolerance: float
) -> float | None:
    """Share of rolling windows whose total returns agree; None if the series are too short."""
    gaps = [
        abs((a[i + window] / a[i]) / (b[i + window] / b[i]) - 1)
        for i in range(len(a) - window)
    ]
    return sum(g <= tolerance for g in gaps) / len(gaps) if gaps else None


def compare(yahoo_rows: list[dict], tiingo_rows: list[dict]) -> dict:
    y, t = (
        {
            r["date"][:10]: r
            for r in rows
            if r.get("close") is not None and r.get("adjClose") is not None
        }
        for rows in (yahoo_rows, tiingo_rows)
    )
    result = {
        "days": 0,
        "raw_share": 0.0,
        "adjusted_share": 0.0,
        "adj_share": 0.0,
        "return_shares": {},
        "missing_yahoo": 1.0,
        "missing_tiingo": 1.0,
        "split_mismatches": [],
        "ok": False,
    }
    if not y or not t:
        return result
    first, last = max(min(y), min(t)), min(max(y), max(t))
    y_days, t_days = ({d for d in rows if first <= d <= last} for rows in (y, t))
    days = sorted(y_days & t_days)
    result["days"] = len(days)
    if len(days) < config.CROSSCHECK_MIN_DAYS:
        return result
    y_split, y_splits = _split_adjusted(y, days)
    t_split, t_splits = _split_adjusted(t, days)
    y_adj, t_adj = ([rows[d]["adjClose"] for d in days] for rows in (y, t))
    returns = {
        str(w): _return_share(y_adj, t_adj, w, tol)
        for w, tol in config.CROSSCHECK_RETURNS.items()
    }
    result.update(
        raw_share=_share([y[d]["close"] for d in days], [t[d]["close"] for d in days]),
        adjusted_share=_share(y_split, t_split),
        adj_share=_share(y_adj, t_adj),
        return_shares={w: s for w, s in returns.items() if s is not None},
        missing_yahoo=len(t_days - y_days) / len(t_days),
        missing_tiingo=len(y_days - t_days) / len(y_days),
        split_mismatches=sorted(y_splits ^ t_splits),
    )
    shares = [
        result["raw_share"],
        result["adjusted_share"],
        result["adj_share"],
        *result["return_shares"].values(),
    ]
    result["ok"] = (
        min(shares) >= config.CROSSCHECK_SERIES_MIN_SHARE
        and max(result["missing_yahoo"], result["missing_tiingo"])
        <= config.CROSSCHECK_MAX_MISSING
        and not result["split_mismatches"]
    )
    return result


def run(data_dir: Path, targets: list[prices.Target]) -> dict:
    """Compare the cached series of each target; `passed` is the overall verdict."""
    results, missing = {}, []
    for symbol, start, *_ in targets:
        yahoo_rows = _series(yahoo_path(data_dir, symbol, start))
        tiingo_rows = _series(prices.tiingo_path(data_dir, symbol, start))
        if yahoo_rows is None or tiingo_rows is None:
            missing.append(symbol)
            continue
        results[symbol] = compare(yahoo_rows, tiingo_rows)
    bad = sorted(s for s, r in results.items() if not r["ok"])
    passed = (
        bool(results)
        and len(results) >= len(targets) * config.CROSSCHECK_MIN_COMPARED
        and len(bad) <= len(results) * config.CROSSCHECK_MAX_BAD_SERIES
    )
    return {
        "checked": dt.date.today().isoformat(),
        "sampled": len(targets),
        "results": results,
        "missing": missing,
        "disagree": bad,
        "passed": passed,
    }


def summarize(report: dict) -> str:
    results = report["results"]
    days = sum(r["days"] for r in results.values())
    lines = [
        f"Sampled {report['sampled']}, compared {len(results)}, "
        f"not comparable {len(report['missing'])}"
    ]
    if days:
        for key, label in (
            ("raw_share", "close"),
            ("adjusted_share", "split-adjusted close"),
        ):
            share = sum(r[key] * r["days"] for r in results.values()) / days
            lines.append(f"Days within 0.5% ({label}): {share:.2%} of {days}")
    for symbol in report["disagree"]:
        r = results[symbol]
        lines.append(
            f"  DISAGREE {symbol}: close {r['raw_share']:.1%}, split-adjusted "
            f"{r['adjusted_share']:.1%}, dividend-adjusted {r['adj_share']:.1%}, returns "
            f"{r['return_shares']}, missing days Yahoo {r['missing_yahoo']:.1%} / Tiingo "
            f"{r['missing_tiingo']:.1%}, split date mismatches {r['split_mismatches'][:5]}"
        )
    if report["missing"]:
        lines.append(f"Not comparable: {' '.join(report['missing'])}")
    lines.append("PASSED" if report["passed"] else "FAILED: over the pre-set tolerance")
    return "\n".join(lines)
