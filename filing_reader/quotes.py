"""Match a model quote to filing text on token boundaries and widen it to whole sentences.

Widening, never narrowing: a quote cut from "We do not expect X." comes back with the negation.
When the boundary is unclear (abbreviation, page break) the sentence is made longer, not shorter.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass

_MAX_SENTENCE_CHARS = 2000
_HEADING_MAX_CHARS = 150
_STRAIGHT_QUOTES = str.maketrans("\u2018\u2019\u201c\u201d", "''\"\"")
# Running page furniture that can sit in the middle of a sentence split across pages.
_PAGE_FURNITURE = re.compile(r"\d{1,3}|table of contents|part [ivx]+|item \d{1,2}[a-c]?\.?", re.I)
_ENDS_SENTENCE = re.compile(r"[.!?][\"')\]]*$")
_INLINE_END = re.compile(r"[.!?][\"')\]]*(?= [\"'(\[\u2022]?[A-Z0-9])")
# Any capitalized token of up to four letters (Intl, Dept, Mfg, Bros, Ave, Inc, U.S) may be an
# abbreviation; treating it as one only ever lengthens a sentence.
_ABBREVIATION = re.compile(r"\b(?:[A-Z][A-Za-z]{0,3}|[a-z]|vs|etc|approx|Assoc|Messrs|Indus|Intern|Assn|Corp|Ltd|Natl)$")
_MINOR_WORDS = {"a", "an", "and", "at", "by", "for", "from", "in", "of", "on", "or", "our", "the", "to", "with"}


def normalize(text: str) -> str:
    """Only whitespace and curly quote marks are forgiven; words and figures must match."""
    return " ".join(text.translate(_STRAIGHT_QUOTES).split())


def _is_stop(line: str, i: int) -> bool:
    """Whether the punctuation at line[i] ends a sentence rather than an abbreviation."""
    return not (line[i] == "." and _ABBREVIATION.search(line, 0, i))


def _is_heading(line: str) -> bool:
    words = re.findall(r"[A-Za-z][A-Za-z']*", line)
    return len(line) <= _HEADING_MAX_CHARS and all(w[0].isupper() or w in _MINOR_WORDS for w in words)


@dataclass(frozen=True)
class Document:
    text: str
    starts: list[int]  # offsets where a sentence begins, ascending

    @classmethod
    def parse(cls, raw: str) -> Document:
        lines = [normalize(line) for line in raw.split("\n")]
        lines = [line for line in lines if line and not _PAGE_FURNITURE.fullmatch(line)]
        starts, offset = [0], 0
        for n, line in enumerate(lines):
            for m in _INLINE_END.finditer(line):
                if _is_stop(line, m.start()):
                    starts.append(offset + m.end() + 1)
            offset += len(line) + 1
            following = lines[n + 1] if n + 1 < len(lines) else ""
            end = _ENDS_SENTENCE.search(line)
            if following and not following[0].islower() and (_is_stop(line, end.start()) if end else _is_heading(line)):
                starts.append(offset)
        return cls(" ".join(lines), starts)

    def find(self, fragment: str):
        """(start, end) of every occurrence that does not cut a word or a number."""
        text, at = self.text, self.text.find(fragment)
        while at >= 0:
            end = at + len(fragment)
            if not (_cuts_token(text, at) or _cuts_token(text, end)):
                yield at, end
            at = text.find(fragment, at + 1)

    def sentences_around(self, start: int, end: int) -> str | None:
        """The whole sentence(s) covering the span, or None if either side is incomplete."""
        first = self.starts[bisect.bisect_right(self.starts, start) - 1]
        after = bisect.bisect_left(self.starts, end)
        last = self.starts[after] - 1 if after < len(self.starts) else len(self.text)
        sentence = self.text[first:last].strip()
        complete = (
            sentence
            and not sentence[0].islower()
            and _ENDS_SENTENCE.search(sentence)
            and len(sentence) <= _MAX_SENTENCE_CHARS
        )
        return sentence if complete else None


def _cuts_token(text: str, i: int) -> bool:
    """True if a span edge at offset i falls inside a word or a number such as 1.2 or 1,000."""
    if i <= 0 or i >= len(text):
        return False
    left, right = text[i - 1], text[i]
    if (left.isalnum() or left == "_") and (right.isalnum() or right == "_"):
        return True
    if left in ".," and right.isdigit():
        return i >= 2 and text[i - 2].isdigit()
    if left.isdigit() and right in ".,":
        return text[i + 1 : i + 2].isdigit()
    return False


def contains(text: str, fragment: str) -> bool:
    return any(Document(text, [0]).find(fragment))
