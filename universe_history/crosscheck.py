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


def _split_adjusted(rows: dict[str, dict], days: list[str]) -> tuple[list, list, set]:
    """(as-traded closes, closes adjusted for splits within `days`, split dates)."""
    raw = [rows[d]["close"] for d in days]
    adjusted, later, splits = [], 1.0, set()
    for d in reversed(days):
        adjusted.append(rows[d]["close"] / later)
        factor = rows[d].get("splitFactor") or 1.0
        if factor != 1.0:
            splits.add(d)
            later *= factor
    return raw, adjusted[::-1], splits


def _share(a: list[float], b: list[float]) -> float:
    close = sum(
        abs(x - y) <= config.CROSSCHECK_PRICE_TOLERANCE * abs(y) for x, y in zip(a, b)
    )
    return close / len(a)


def compare(yahoo_rows: list[dict], tiingo_rows: list[dict]) -> dict:
    y = {r["date"][:10]: r for r in yahoo_rows}
    t = {r["date"][:10]: r for r in tiingo_rows if r.get("close") is not None}
    days = sorted(set(y) & set(t))
    if len(days) < config.CROSSCHECK_MIN_DAYS:
        return {
            "days": len(days),
            "raw_share": 0.0,
            "adjusted_share": 0.0,
            "split_mismatches": [],
            "ok": False,
        }
    y_raw, y_adj, y_splits = _split_adjusted(y, days)
    t_raw, t_adj, t_splits = _split_adjusted(t, days)
    result = {
        "days": len(days),
        "raw_share": _share(y_raw, t_raw),
        "adjusted_share": _share(y_adj, t_adj),
        "split_mismatches": sorted(y_splits ^ t_splits),
    }
    result["ok"] = (
        min(result["raw_share"], result["adjusted_share"])
        >= config.CROSSCHECK_SERIES_MIN_SHARE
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
            f"  DISAGREE {symbol}: close {r['raw_share']:.1%}, adjusted {r['adjusted_share']:.1%}, "
            f"split date mismatches {r['split_mismatches'][:5]}, days {r['days']}"
        )
    if report["missing"]:
        lines.append(f"Not comparable: {' '.join(report['missing'])}")
    lines.append("PASSED" if report["passed"] else "FAILED: over the pre-set tolerance")
    return "\n".join(lines)
