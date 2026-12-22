"""
CUSIP -> ticker via OpenFIGI (keyless) with an on-disk cache and an exact name-match fallback.

- Keyless tier (verified 2026-12-21): 10 jobs per request, 25 requests per 60 s.
  The `ratelimit-*` response headers are honored; 429 waits for the reset.
- Cache: data/cusip_tickers.json ({cusip: ticker | null}), committed (public data).
  A null means OpenFIGI answered "no match"; transport failures are never cached.
- Fallback: exact normalized-name match of the 13F `nameOfIssuer` against SEC
  company_tickers.json. Ambiguous names stay unresolved. Never guessed.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from adapters import sec_facts

URL = "https://api.openfigi.com/v3/mapping"
CACHE_PATH = Path(__file__).resolve().parent.parent / "data" / "cusip_tickers.json"
BATCH_SIZE = 10  # keyless limit on jobs per request
MAX_WAIT_S = 70.0  # never sleep longer than one rate-limit window
_CUSIP_RE = re.compile(r"^[0-9A-Z]{9}$")
_TYPE_RANK = {"Common Stock": 0, "ADR": 1, "GDR": 1, "REIT": 2, "ETP": 3}

# post(jobs) -> (parsed JSON list, response headers). Injected in tests.
PostFn = Callable[[list[dict]], tuple[list[dict], dict[str, str]]]


class FigiError(Exception):
    """OpenFIGI request failure (never contains secrets)."""


@dataclass
class ResolveResult:
    mapping: dict[str, str | None] = field(default_factory=dict)
    api_calls: int = 0
    name_matches: int = 0
    errors: list[str] = field(default_factory=list)


def _post(jobs: list[dict]) -> tuple[list[dict], dict[str, str]]:
    req = urllib.request.Request(
        URL,
        data=json.dumps(jobs).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "fintel-smart-money"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            headers = {k.lower(): v for k, v in r.headers.items()}
            return json.loads(r.read().decode()), headers
    except urllib.error.HTTPError as e:
        headers = {k.lower(): v for k, v in e.headers.items()}
        if e.code == 429:
            raise _RateLimited(_wait_seconds(headers, default=60.0)) from None
        raise FigiError(f"OpenFIGI HTTP {e.code}") from None
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        raise FigiError(f"OpenFIGI request failed: {type(e).__name__}") from None


class _RateLimited(Exception):
    def __init__(self, wait: float) -> None:
        super().__init__(f"rate limited, wait {wait:.0f}s")
        self.wait = wait


def _wait_seconds(headers: dict[str, str], default: float) -> float:
    for key in ("retry-after", "ratelimit-reset"):
        try:
            return min(float(headers[key]) + 1.0, MAX_WAIT_S)
        except (KeyError, ValueError):
            continue
    return default


def pick_ticker(data: list[dict]) -> str | None:
    """Best US-listed equity ticker from one job's `data` list (common stock first)."""
    best: tuple[int, str] | None = None
    for item in data:
        if item.get("exchCode") != "US" or item.get("marketSector") != "Equity":
            continue
        # Yahoo-style share-class separator (BRK/B -> BRK-B), as the rest of the repo uses
        ticker = (item.get("ticker") or "").strip().upper().replace("/", "-").replace(".", "-")
        if not ticker:
            continue
        rank = _TYPE_RANK.get(item.get("securityType") or "", 5)
        if best is None or rank < best[0]:
            best = (rank, ticker)
    return best[1] if best else None


def parse_mapping_response(cusips: list[str], response: list[dict]) -> dict[str, str | None]:
    """Zip a mapping response onto the CUSIPs of the request (same order, same length)."""
    if len(response) != len(cusips):
        raise FigiError(f"OpenFIGI returned {len(response)} results for {len(cusips)} jobs")
    return {c: pick_ticker(r.get("data") or []) for c, r in zip(cusips, response, strict=True)}


_STRIP_TOKENS = {
    "INC", "INCORPORATED", "CORP", "CORPORATION", "CO", "COMPANY", "LTD", "LIMITED",
}  # fmt: skip
_CLASS_RE = re.compile(r"\b(?:CLASS|CL)\s+[A-C]\b")


def normalize_name(name: str) -> str:
    s = _CLASS_RE.sub(" ", name.upper().replace("&", " AND "))
    s = re.sub(r"[^A-Z0-9 ]", " ", s)
    return " ".join(t for t in s.split() if t not in _STRIP_TOKENS)


def build_name_index(company_tickers: dict) -> dict[str, str | None]:
    """normalized name -> ticker; None when two tickers share the name (ambiguous)."""
    index: dict[str, str | None] = {}
    for row in company_tickers.values():
        key = normalize_name(row.get("title", ""))
        ticker = row.get("ticker", "").upper()
        if not key or not ticker:
            continue
        if key in index and index[key] != ticker:
            index[key] = None
        else:
            index.setdefault(key, ticker)
    return index


def load_cache(path: Path = CACHE_PATH) -> dict[str, str | None]:
    if not path.exists():
        return {}
    return json.loads(path.read_text())


def save_cache(cache: dict[str, str | None], path: Path = CACHE_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(sorted(cache.items())), indent=0) + "\n")


def _map_batches(
    todo: list[str], post: PostFn, result: ResolveResult, sleep: Callable[[float], None]
) -> dict[str, str | None]:
    found: dict[str, str | None] = {}
    for i in range(0, len(todo), BATCH_SIZE):
        batch = todo[i : i + BATCH_SIZE]
        jobs = [{"idType": "ID_CUSIP", "idValue": c, "exchCode": "US"} for c in batch]
        for attempt in range(3):
            try:
                result.api_calls += 1
                response, headers = post(jobs)
                found.update(parse_mapping_response(batch, response))
                if headers.get("ratelimit-remaining") == "0":
                    sleep(_wait_seconds(headers, default=60.0))
                break
            except _RateLimited as e:
                if attempt == 2:
                    result.errors.append("OpenFIGI rate limit persisted; remaining CUSIPs use name match")
                    return found
                sleep(e.wait)
            except FigiError as e:
                result.errors.append(str(e))
                return found
    return found


def resolve(
    cusip_names: dict[str, str],
    *,
    cache_path: Path = CACHE_PATH,
    post: PostFn = _post,
    name_index: dict[str, str | None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> ResolveResult:
    """Map CUSIP -> ticker (or None). `cusip_names` is {cusip: nameOfIssuer}."""
    result = ResolveResult()
    cache = load_cache(cache_path)
    todo = sorted(c for c in cusip_names if c not in cache and _CUSIP_RE.match(c))
    if todo:
        found = _map_batches(todo, post, result, sleep)
        cache.update(found)
        if found:
            save_cache(cache, cache_path)

    misses = [c for c in cusip_names if cache.get(c) is None]
    index = name_index
    if misses and index is None:
        try:
            index = build_name_index(sec_facts._cached("company_tickers.json", sec_facts.TICKERS_URL, 24 * 7))
        except sec_facts.SecError as e:
            result.errors.append(f"name fallback unavailable: {e}")
            index = {}
    for c, name in cusip_names.items():
        ticker = cache.get(c)
        if ticker is None and index:
            ticker = index.get(normalize_name(name))
            if ticker:
                result.name_matches += 1
        result.mapping[c] = ticker
    return result
