"""Filing HTML -> text -> the sections worth reading, trimmed to a token budget."""

from __future__ import annotations

import re
import warnings
from dataclasses import dataclass, replace

from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

_BLOCK_TAGS = ["p", "div", "tr", "table", "li", "ul", "ol", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6"]
_HIDDEN = re.compile(r"display\s*:\s*none", re.I)
_PART = re.compile(r"^part\s+(iv|iii|ii|i)\b", re.I)
# Heading lines only: "Item 7." / "ITEM 1A - Risk Factors", not "Item 1A of this report ...".
_ITEM = re.compile(r"^(?i:item)\s+(\d{1,2}[A-Ca-c]?)\b\s*(?=$|[.:(\u2013\u2014|-]|[A-Z])")
_NOTE = re.compile(r"^(?:(?i:note)\s+(\d{1,2})\b|(\d{1,2})\.(?=\s))\s*[.:\u2013\u2014|-]?\s*([A-Z][^\n]{2,100})$")
_NOTE_KEYWORDS = re.compile(
    r"segment|acquisi|business combination|divest|discontinued|restructur|impairment|goodwill|"
    r"contingenc|litigation|commitment|special|severance|exit",
    re.I,
)
_MAX_HEADING_CHARS = 150
_MIN_PARAGRAPH_CHARS = 40
# Deliberately low chars-per-token so the pre-call estimate errs high.
CHARS_PER_TOKEN = 3

_FINANCIALS = "financial_statements_notes"


@dataclass(frozen=True)
class Block:
    id: str
    title: str
    text: str
    source: str = "current"  # "current" or "prior": which filing the quotes must come from
    truncated: bool = False
    # The whole contiguous section `text` was taken from; quotes are widened inside it.
    section_text: str = ""


def html_to_text(html: str) -> str:
    """Visible text, one block element per line. Inline tags add no spaces (iXBRL splits words)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", XMLParsedAsHTMLWarning)
        soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "ix:header", "head"]):
        tag.decompose()
    for tag in soup.find_all(style=_HIDDEN):
        tag.decompose()
    for tag in soup.find_all(_BLOCK_TAGS):
        tag.insert_before("\n")
        tag.append("\n")
    for tag in soup.find_all(["td", "th"]):
        tag.append(" ")
    text = soup.get_text("").replace("\u200b", "")
    lines = (" ".join(line.split()) for line in text.split("\n"))
    return "\n".join(line for line in lines if line)


def split_items(text: str, form: str) -> dict[str, str]:
    """Map item key ("I-2", "II-1A" for a 10-Q; "7", "1A" for a 10-K) to its text.

    Consecutive headings with the same key (running page headers) form one run; the longest run
    per key wins, which skips the table of contents.
    """
    lines = text.split("\n")
    part = ""
    marks: list[tuple[int, str]] = []
    for i, line in enumerate(lines):
        if len(line) > _MAX_HEADING_CHARS:
            continue
        if m := _PART.match(line):
            part = m.group(1).upper()
        if m := _ITEM.match(_PART.sub("", line).lstrip(" .,:\u2013\u2014|-")):
            item = m.group(1).upper()
            key = f"{part}-{item}" if form == "10-Q" else item
            if not marks or marks[-1][1] != key:
                marks.append((i, key))
    items: dict[str, str] = {}
    for n, (start, key) in enumerate(marks):
        end = marks[n + 1][0] if n + 1 < len(marks) else len(lines)
        body = "\n".join(lines[start:end])
        if len(body) > len(items.get(key, "")):
            items[key] = body
    return items


def select_notes(section: str) -> str:
    """Only the notes on segments, acquisitions and charges; the whole section if none match."""
    keep: list[str] = []
    wanted = False
    for line in section.split("\n"):
        if len(line) <= _MAX_HEADING_CHARS and (m := _NOTE.match(line)):
            wanted = bool(_NOTE_KEYWORDS.search(m.group(3)))
        if wanted:
            keep.append(line)
    return "\n".join(keep) or section


def _paragraph_diff(current: str, prior: str) -> tuple[str, str]:
    """(paragraphs only in current, paragraphs only in prior), in filing order."""

    def paragraphs(text: str) -> list[str]:
        return [p for p in text.split("\n") if len(p) >= _MIN_PARAGRAPH_CHARS]

    cur, old = paragraphs(current), paragraphs(prior)
    old_set, cur_set = set(old), set(cur)
    return (
        "\n".join(p for p in cur if p not in old_set),
        "\n".join(p for p in old if p not in cur_set),
    )


def build_blocks(text: str, form: str, prior_text: str | None, prior_form: str | None) -> list[Block]:
    """The sections to send. Missing sections are omitted (the caller reports them)."""
    items = split_items(text, form)
    if form == "10-Q":
        mdna, financials, risk = items.get("I-2"), items.get("I-1"), items.get("II-1A")
    else:
        mdna, financials, risk = items.get("7"), items.get("8"), items.get("1A")
        # Some filers leave Item 8 as a pointer and put the statements under Item 15.
        if len(items.get("15", "")) > len(financials or ""):
            financials = items.get("15")
    blocks = []
    if mdna:
        blocks.append(Block("mdna", "Management's discussion and analysis", mdna, section_text=mdna))
    if financials:
        title = "Notes to the financial statements (selected)"
        blocks.append(Block(_FINANCIALS, title, select_notes(financials), section_text=financials))
    if risk and prior_text:
        prior_items = split_items(prior_text, prior_form or form)
        prior_risk = prior_items.get("II-1A" if (prior_form or form) == "10-Q" else "1A")
        if prior_risk:
            added, removed = _paragraph_diff(risk, prior_risk)
            if added:
                title = "Risk-factor paragraphs new or reworded in this filing"
                blocks.append(Block("risk_factors_added", title, added, section_text=risk))
            if removed:
                title = "Risk-factor paragraphs in the prior filing only"
                blocks.append(Block("risk_factors_removed", title, removed, "prior", section_text=prior_risk))
    return blocks


def estimate_tokens(chars: int) -> int:
    return -(-chars // CHARS_PER_TOKEN)


def fit_budget(blocks: list[Block], max_tokens: int) -> list[Block]:
    """Trim the largest blocks to fit; blocks under an equal share stay whole."""
    remaining = max_tokens * CHARS_PER_TOKEN
    limits: dict[str, int] = {}
    order = sorted(blocks, key=lambda b: len(b.text))
    for n, block in enumerate(order):
        limits[block.id] = min(len(block.text), remaining // (len(order) - n))
        remaining -= limits[block.id]
    return [
        b if len(b.text) <= limits[b.id] else replace(b, text=b.text[: limits[b.id]], truncated=True)
        for b in blocks
    ]
