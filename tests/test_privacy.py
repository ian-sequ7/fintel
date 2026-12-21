"""Privacy guard for a public repo: no personal strings or stray emails in tracked files."""

import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# Placeholders only: example.* domains, plus the dummy address already in services/alerts.py.
ALLOWED_DOMAINS = {"example.com", "example.org", "example.net"}
ALLOWED_ADDRESSES = {"user@gmail.com"}


def _tracked_texts():
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    for rel in filter(None, out.decode().split("\0")):
        p = ROOT / rel
        if not p.is_file():
            continue
        data = p.read_bytes()
        if b"\0" in data[:8192]:
            continue  # binary
        yield rel, data.decode("utf-8", errors="ignore")


def test_no_non_placeholder_emails_in_tracked_files():
    bad = []
    for rel, text in _tracked_texts():
        for m in EMAIL.findall(text):
            low = m.lower()
            if low in ALLOWED_ADDRESSES or low.rsplit("@", 1)[1] in ALLOWED_DOMAINS:
                continue
            if re.search(r"\.(png|jpe?g|gif|svg|webp|css|js)$", low):  # e.g. image@2x.png
                continue
            bad.append(f"{rel}: {m}")
    assert not bad, "non-placeholder email addresses in tracked files:\n" + "\n".join(bad)


def test_denylist_strings_absent_from_tracked_files():
    path = os.environ.get("FINTEL_PRIVACY_DENYLIST", "").strip()
    if not path:
        pytest.skip("FINTEL_PRIVACY_DENYLIST not set")
    terms = [t.strip().lower() for t in Path(path).expanduser().read_text().splitlines() if t.strip()]
    hits = []
    for rel, text in _tracked_texts():
        low = text.lower()
        # report the denylist line number, never the string itself
        hits += [f"{rel} (denylist line {i})" for i, t in enumerate(terms, 1) if t in low]
    assert not hits, "denylisted strings found in tracked files:\n" + "\n".join(hits)
