"""
Attach the context-only growth flags to policy-screen rows (never a verdict input).

Uses the same SEC company facts the screen already cached. A failure for one ticker leaves its
flags UNKNOWN; it never raises.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from adapters import sec_facts
from domain.growth_flags import growth_flags

log = logging.getLogger(__name__)

MAX_CONSECUTIVE_FAILURES = 4


def attach_growth_flags(
    rows: list[dict],
    industries: dict[str, str | None],
    cfg: dict,
    fetch: Callable[[str], sec_facts.GrowthInputs] = sec_facts.get_growth_inputs,
) -> None:
    """Add row["growthFlags"] in place for every row whose ticker is in `industries`."""
    failures = 0
    for r in rows:
        ticker = r.get("ticker")
        if ticker not in industries:
            continue
        inputs = sec_facts.GrowthInputs("UNVERIFIED: SEC unavailable")
        if failures < MAX_CONSECUTIVE_FAILURES:  # SEC down: don't burn retries on every row
            try:
                inputs = fetch(ticker)
                failures = 0
            except Exception as e:
                failures += 1
                log.info("growth flags unavailable for %s: %s", ticker, e)
        r["growthFlags"] = growth_flags(inputs, industries[ticker], cfg["context_flags"])
