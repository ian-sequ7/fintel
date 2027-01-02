"""
sha256 of the data a run read, written next to its results (docs/preregistration.md).

A directory is pinned by the sha256 of its manifest: one "<sha256>  <file name>" line per file,
sorted by name.
"""

from __future__ import annotations

import hashlib
import json
import platform
from pathlib import Path

import numpy as np
import pandas as pd

from universe_history import config as universe_config

ROOT = Path(__file__).resolve().parent.parent
PRICE_FILES = ("adj.csv", "close.csv", "splits.csv")


def sha256(path: Path) -> str | None:
    """None when the file is absent."""
    if not path.is_file():
        return None
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def manifest_sha256(directory: Path, pattern: str = "*.json") -> str | None:
    """None when the directory holds no matching file."""
    files = sorted(directory.glob(pattern))
    if not files:
        return None
    lines = "".join(f"{sha256(p)}  {p.name}\n" for p in files)
    return hashlib.sha256(lines.encode()).hexdigest()


def inputs(
    facts_dir: Path,
    price_dir: Path = ROOT / "data" / "local" / "backtest",
    universe_dir: Path = universe_config.DATA_DIR,
) -> dict[str, str | None]:
    return {
        "config/universe.json": sha256(ROOT / "config" / "universe.json"),
        **{f"prices/{name}": sha256(price_dir / name) for name in PRICE_FILES},
        "companyfacts manifest": manifest_sha256(facts_dir),
        "universe_history/universe.json": sha256(universe_dir / "universe.json"),
        "universe_history/supported_tickers.zip": sha256(universe_dir / "supported_tickers.zip"),
        "universe_history price cache manifest": manifest_sha256(universe_dir / "prices"),
        "universe_history/company_tickers.json": sha256(universe_dir / "company_tickers.json"),
        "universe_history/cover_hints.json": sha256(universe_dir / "cover_hints.json"),
        "universe_history submissions (SIC) manifest": manifest_sha256(universe_dir / "submissions"),
    }


def write(out: Path, facts_dir: Path, **dirs: Path) -> None:
    versions = {"python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__}
    text = json.dumps({"inputs": inputs(facts_dir, **dirs), "versions": versions}, indent=2)
    (out / "input_manifest.json").write_text(text + "\n")
