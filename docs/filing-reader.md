# Filing reader

Local-only tool that reads a company's latest 10-Q or 10-K with the Claude API and lists quoted
facts: acquisitions behind growth, one-off charges, segment changes, guidance and capex remarks,
and risk-factor changes against the prior filing.

It is context for reading. It never affects verdict, reason or rank, and no screen, rank, site
or CI code imports it.

## Setup

- `pip install -r requirements-local.txt` (the data refresh job does not need the SDK)
- `FINTEL_SEC_CONTACT` ("Name email@example.com"), required by SEC, in the environment or `.env`
- `FINTEL_ANTHROPIC_KEY` or `ANTHROPIC_API_KEY` for real runs (`--key-env NAME` to use another)

## Use

    .venv/bin/python scripts/filing_reader.py MSFT --dry-run   # no API call, no key needed
    .venv/bin/python scripts/filing_reader.py MSFT

Options: `--form 10-K|10-Q`, `--model` (or `FINTEL_FILING_MODEL`), `--max-cost` (USD, default
0.25, positive), `--max-input-tokens` (default 80000), `--force` (re-read a filing already on disk).

## What happens

1. Finds the latest 10-Q/10-K and the previous one of the same form, and caches both documents.
2. Keeps MD&A, the notes on segments, acquisitions and charges, and the risk-factor paragraphs
   that differ between the two filings. Sections over the budget are cut and reported.
3. Counts tokens, then refuses the call if the worst case (full output allowance) exceeds
   `--max-cost`.
4. Drops every item whose quote is not found verbatim in the named section of the filing (only
   whitespace and curly quote marks are ignored), cuts a word or number, or is not part of a
   complete sentence. A kept quote is widened to the whole sentence(s) within its own section,
   so a negation is not cut off; a quote found in differing sentences there is dropped. Figures
   not in that sentence are removed.

A newer 10-K/A or 10-Q/A is not read; it is reported as a warning and recorded in the output.

Output: `data/local/filing_reader/{TICKER}/{accession}.json` and `.md` (gitignored; do not commit).

## Cost

Default model `claude-haiku-5-5` ($0.10 / $0.50 per million input / output tokens): about
$0.01 per filing, under $0.02 worst case. Other priced models: `claude-sonnet-5-6` (about 20x)
and `claude-opus-5-6` (about 40x). Prices are in `filing_reader/reader.py`; check them when
changing models.

`--max-cost` is bounded by an estimate, not a hard guarantee: the call is made once, with no
automatic retry, and is refused if `counted input tokens x input price x 1.25 (cache write) +
16000 x output price` is higher. The token count is SDK-reported before the call, and billed
tokens (and with them the price step at 100K) can differ slightly.

## Limits

- The filing sentence is the verified fact. The model's claim and item type are unchecked and can be
  wrong even under a true sentence.
- Figures that appear only in tables, or sentences split in unusual ways, are dropped.
- Sentence splitting is a heuristic. Short capitalized abbreviations (up to 4 letters) and a fixed list of longer ones (Assoc., Messrs., Indus., Intern.) do not end a sentence. Other long abbreviations can still split a sentence early.
- Sections are found by their "Item" headings. A filing that does not use them shows a
  "section(s) not found" warning.
- Risk-factor comparison is by paragraph, so a reworded paragraph appears as both added and removed.
- A refusal or truncated reply produces no output file; the error shows the stop reason.
