"""CR-14: importing one adapter module must not import every scraper."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_sec_facts_import_does_not_load_scrapers():
    code = (
        "import sys; import adapters.sec_facts; "
        "bad=[m for m in ('adapters.reddit','adapters.finviz','adapters.yahoo','adapters.congress','adapters.capitol_trades_scraper') if m in sys.modules]; "
        "print(','.join(bad))"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == ""


def test_lazy_names_still_import():
    from adapters import FredAdapter, PersistentCache, get_universe_provider

    assert FredAdapter and PersistentCache and callable(get_universe_provider)
