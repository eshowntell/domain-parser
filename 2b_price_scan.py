#!/usr/bin/env python3
"""
2b_price_scan.py  —  Find every mention of pricing in the extracted page text,
and flag pages long enough to be truncated by downstream steps.

Reads the FULL text from data/02_content.json (never the Excel/CSV, which cut
body text at 32,000 chars).  Read-only: does not touch the site or any other file.

What counts as a price mention (each match is tagged with a `kind`):
  dollar_amount   strict  — "$3,450", "$3,450/mo", "$2,000 - $3,500", "$1.2M"
  dollar_other    strict  — a "$" that is not followed by a number ("$$$", "starting at $")
  loose_number    loose   — a thousands-formatted number ("3,450") near a money word
                            (month, rent, fee, cost, deposit, ...), or "3450 per month"
  dollar_word     loose   — "dollars" / "bucks" ("costs thousands of dollars")

Length flags (per page; thresholds are the real limits found downstream):
  excel_truncated    chars > 32,000   — 5_report.py cuts the Excel "Page Content" cell here,
                                        and 6c_prep_* read that cell via CSV
  rewrite_input_cap  words > 3,000    — 6_rewrite_pages.py / 6_rewrite.py cut source here
  output_cap_risk    words > 2,000    — rewrite output limit (LLM_MAX_TOKENS=4096, Gutenberg
                                        markup is token-heavy) may cut the rewritten page short
Each match also records whether it sits past the Excel / rewrite-input cutoffs.

Outputs:
  data/02_price_scan.json   — full detail (summary + every page + every match); machine-readable
  output/02_price_scan.csv  — one row per page, for humans (opens cleanly in Excel)

USAGE
  python 2b_price_scan.py                 # scan data/02_content.json
  python 2b_price_scan.py --in other.json # scan a different content file
  python 2b_price_scan.py --context 80    # characters of context either side (default 70)
"""

import argparse
import csv
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime

sys.path.insert(0, os.path.dirname(__file__))
import config
from utils import setup_logging

try:                       # arrows / dashes in snippets must not crash a cp1252 console
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

log = setup_logging("2b_price_scan")

IN_FILE  = os.path.join(config.DATA_DIR, "02_content.json")
OUT_JSON = os.path.join(config.DATA_DIR, "02_price_scan.json")
OUT_CSV  = os.path.join(config.OUTPUT_DIR, "02_price_scan.csv")

# ── Length thresholds (see docstring) ────────────────────────────────────────
EXCEL_CHAR_LIMIT    = 32000
REWRITE_WORD_LIMIT  = 3000
OUTPUT_RISK_WORDS   = 2000

# ── Patterns ─────────────────────────────────────────────────────────────────
_NUM = r"\d[\d,]*(?:\.\d+)?"
# $3,450 | $ 3,450 | $1.2M | $3,450 - $4,000 | $3,450 to 4,000
DOLLAR_AMOUNT = re.compile(
    rf"\$\s?{_NUM}(?:\s?[kKmM]\b)?"
    rf"(?:\s?(?:-|–|—|to)\s?\$?\s?{_NUM}(?:\s?[kKmM]\b)?)?"
)
# any "$" (used to find the ones DOLLAR_AMOUNT did not cover)
ANY_DOLLAR = re.compile(r"\$+")   # a run like "$$$" counts once

MONEY_WORDS = (r"month|monthly|mo\b|rent|rental|fee|fees|cost|costs|price|prices|pricing|"
               r"rate|rates|deposit|charge|charges|starting|starts|per\s+day|per\s+year|"
               r"annual|annually|entrance|buy-?in|payment|afford|budget|care\s+level")
MONEY_WORD_RE = re.compile(MONEY_WORDS, re.I)

# thousands-formatted number: 3,450  12,000  1,200,000
THOUSANDS_NUM = re.compile(r"(?<![\d$,.])\d{1,3}(?:,\d{3})+(?:\.\d{2})?(?![\d,])")
# 3450 per month | 950/mo | 1200 a month | 75 per day
RATE_NUM = re.compile(
    r"(?<![\d$,.])\d{2,6}(?:\.\d{2})?\s?(?:/|per\s|a\s|each\s)\s?"
    r"(?:mo\b|month|day|year|yr\b|week|night)",
    re.I,
)
DOLLAR_WORD = re.compile(r"\b(?:dollars?|bucks)\b", re.I)

# Words that suggest pricing is *discussed* even with no number (count only, no snippets)
PRICE_TALK = re.compile(r"\b(?:pricing|prices?|fees?|costs?|rates?|affordab\w+|rent)\b", re.I)

LOOSE_WINDOW = 60   # chars either side searched for a money word


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def find_matches(text: str, ctx: int) -> list[dict]:
    """Return every price-like match in `text`, de-duplicated by span."""
    found: list[dict] = []
    covered: list[tuple[int, int]] = []   # spans already claimed by a stronger kind

    def overlaps(a: int, b: int) -> bool:
        return any(a < e and b > s for s, e in covered)

    def add(kind: str, m: re.Match):
        s, e = m.start(), m.end()
        found.append({
            "kind": kind,
            "text": _clean(m.group(0)),
            "context": _clean(text[max(0, s - ctx): e + ctx]),
            "offset_chars": s,
            "offset_words": text.count(" ", 0, s) + 1,
        })
        covered.append((s, e))

    # 1. strict dollar amounts
    for m in DOLLAR_AMOUNT.finditer(text):
        add("dollar_amount", m)

    # 2. stray "$" not part of an amount
    for m in ANY_DOLLAR.finditer(text):
        if not overlaps(m.start(), m.end()):
            add("dollar_other", m)

    # 3. loose numbers near money words
    for m in THOUSANDS_NUM.finditer(text):
        if overlaps(m.start(), m.end()):
            continue
        window = text[max(0, m.start() - LOOSE_WINDOW): m.end() + LOOSE_WINDOW]
        if MONEY_WORD_RE.search(window):
            add("loose_number", m)
    for m in RATE_NUM.finditer(text):
        if not overlaps(m.start(), m.end()):
            add("loose_number", m)

    # 4. "dollars" / "bucks"
    for m in DOLLAR_WORD.finditer(text):
        if not overlaps(m.start(), m.end()):
            add("dollar_word", m)

    found.sort(key=lambda x: x["offset_chars"])
    return found


def scan_page(page: dict, ctx: int) -> dict:
    text = page.get("body_text", "") or ""
    chars = len(text)
    words = len(text.split())
    matches = find_matches(text, ctx)

    for m in matches:
        m["past_excel_cutoff"]   = m["offset_chars"] > EXCEL_CHAR_LIMIT
        m["past_rewrite_cutoff"] = m["offset_words"] > REWRITE_WORD_LIMIT

    flags = []
    if chars > EXCEL_CHAR_LIMIT:
        flags.append("excel_truncated")
    if words > REWRITE_WORD_LIMIT:
        flags.append("rewrite_input_cap")
    if words > OUTPUT_RISK_WORDS:
        flags.append("output_cap_risk")

    kinds = Counter(m["kind"] for m in matches)
    strict = kinds["dollar_amount"] + kinds["dollar_other"]
    loose  = kinds["loose_number"] + kinds["dollar_word"]

    return {
        "url":            page.get("url", ""),
        "title":          page.get("title", ""),
        "type":           page.get("type", ""),
        "status":         page.get("status", ""),
        "error":          page.get("error", ""),
        "word_count":     words,
        "char_count":     chars,
        "length_flags":   flags,
        "strict_count":   strict,
        "loose_count":    loose,
        "has_dollar_sign": strict > 0,
        "has_price":      (strict + loose) > 0,
        "price_talk_count": len(PRICE_TALK.findall(text)),
        "price_after_excel_cutoff":   any(m["past_excel_cutoff"] for m in matches),
        "price_after_rewrite_cutoff": any(m["past_rewrite_cutoff"] for m in matches),
        "matches":        matches,
    }


def build_summary(results: list[dict]) -> dict:
    def n(pred):
        return sum(1 for r in results if pred(r))

    amounts = Counter()
    for r in results:
        for m in r["matches"]:
            if m["kind"] == "dollar_amount":
                amounts[m["text"]] += 1

    by_type = {}
    for t in sorted({r["type"] or "unknown" for r in results}):
        rs = [r for r in results if (r["type"] or "unknown") == t]
        by_type[t] = {
            "pages":          len(rs),
            "with_dollar":    sum(1 for r in rs if r["has_dollar_sign"]),
            "with_any_price": sum(1 for r in rs if r["has_price"]),
        }

    return {
        "generated":            datetime.now().isoformat(timespec="seconds"),
        "pages_scanned":        len(results),
        "pages_no_text":        n(lambda r: r["word_count"] == 0),
        "pages_with_dollar_sign":   n(lambda r: r["has_dollar_sign"]),
        "pages_loose_only":         n(lambda r: r["has_price"] and not r["has_dollar_sign"]),
        "pages_with_any_price":     n(lambda r: r["has_price"]),
        "total_matches":        sum(len(r["matches"]) for r in results),
        "matches_by_kind":      dict(Counter(m["kind"] for r in results for m in r["matches"])),
        "by_type":              by_type,
        "length": {
            "excel_truncated (>32,000 chars)":   n(lambda r: "excel_truncated" in r["length_flags"]),
            "rewrite_input_cap (>3,000 words)":  n(lambda r: "rewrite_input_cap" in r["length_flags"]),
            "output_cap_risk (>2,000 words)":    n(lambda r: "output_cap_risk" in r["length_flags"]),
            "price_past_excel_cutoff":           n(lambda r: r["price_after_excel_cutoff"]),
            "price_past_rewrite_cutoff":         n(lambda r: r["price_after_rewrite_cutoff"]),
        },
        "distinct_dollar_amounts": len(amounts),
        "top_dollar_amounts":   amounts.most_common(40),
    }


def write_csv(results: list[dict]):
    cols = ["URL", "Title", "Type", "Status", "Words", "Chars", "Length Flags",
            "$ Mentions", "Loose Mentions", "Price-talk Words",
            "Price Past Excel Cutoff", "Price Past Rewrite Cutoff",
            "Amounts Found", "Snippets (first 8)"]
    ordered = sorted(results, key=lambda r: (-(r["strict_count"] + r["loose_count"]), r["url"]))
    with open(OUT_CSV, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in ordered:
            amounts = list(dict.fromkeys(m["text"] for m in r["matches"]))
            snippets = " || ".join(f"[{m['kind']}] …{m['context']}…" for m in r["matches"][:8])
            w.writerow([
                r["url"], r["title"], r["type"], r["status"], r["word_count"], r["char_count"],
                ", ".join(r["length_flags"]),
                r["strict_count"], r["loose_count"], r["price_talk_count"],
                "YES" if r["price_after_excel_cutoff"] else "",
                "YES" if r["price_after_rewrite_cutoff"] else "",
                " | ".join(amounts[:15]), snippets,
            ])


def main():
    ap = argparse.ArgumentParser(description="Scan extracted page text for price mentions.")
    ap.add_argument("--in", dest="infile", default=IN_FILE, help="content JSON (default data/02_content.json)")
    ap.add_argument("--context", type=int, default=70, help="chars of context either side of each match")
    args = ap.parse_args()

    log.info("=" * 65)
    log.info("STEP 2b — Price scan")
    log.info("=" * 65)

    if not os.path.exists(args.infile):
        log.error(f"{args.infile} not found. Run 2_extract.py first.")
        sys.exit(1)
    with open(args.infile, encoding="utf-8") as f:
        pages = json.load(f)
    log.info(f"Loaded {len(pages)} pages from {args.infile}")

    results = [scan_page(p, args.context) for p in pages]
    summary = build_summary(results)

    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump({"summary": summary, "pages": results}, f, indent=2, ensure_ascii=False)
    write_csv(results)

    s = summary
    log.info("")
    log.info(f"Pages scanned:               {s['pages_scanned']}  ({s['pages_no_text']} with no text)")
    log.info(f"Pages with a '$':            {s['pages_with_dollar_sign']}")
    log.info(f"Pages with loose match only: {s['pages_loose_only']}  (review these by hand)")
    log.info(f"Pages with any price signal: {s['pages_with_any_price']}")
    log.info(f"Matches by kind:             {s['matches_by_kind']}")
    for t, v in s["by_type"].items():
        log.info(f"  {t:<10} {v['pages']:>5} pages  |  {v['with_dollar']} with $  |  {v['with_any_price']} any price")
    log.info("Length flags:")
    for k, v in s["length"].items():
        log.info(f"  {k:<40} {v}")
    log.info(f"Distinct $ amounts: {s['distinct_dollar_amounts']}")
    for amt, c in s["top_dollar_amounts"][:15]:
        log.info(f"  {amt:<30} x{c}")
    log.info(f"\nSaved -> {OUT_JSON}")
    log.info(f"Saved -> {OUT_CSV}")


if __name__ == "__main__":
    main()
