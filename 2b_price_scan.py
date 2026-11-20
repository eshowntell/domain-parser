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
  python 2b_price_scan.py --context 80    # characters of context either side (default 90)
  python 2b_price_scan.py --keepers       # also write output/02_price_keepers.csv for ftj_keeper_list.csv
  python 2b_price_scan.py --keepers my_keepers.csv
"""

import argparse
import csv
import json
import os
import re
import sys
from collections import Counter
from collections import defaultdict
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
OUT_MENTIONS_CSV = os.path.join(config.OUTPUT_DIR, "02_price_mentions.csv")
OUT_KEEPERS_CSV  = os.path.join(config.OUTPUT_DIR, "02_price_keepers.csv")
OUT_EXTENDED_JSON = os.path.join(config.DATA_DIR, "02_extended_caps.json")      # pages needing bigger limits
OUT_EXTENDED_CSV  = os.path.join(config.OUTPUT_DIR, "02_extended_cap_pages.csv")
OUT_EXTENDED_KEEPERS_JSON = os.path.join(config.DATA_DIR, "02_extended_caps_keepers.json")   # keeper pages only
OUT_EXTENDED_KEEPERS_CSV  = os.path.join(config.OUTPUT_DIR, "02_extended_cap_keepers.csv")
EXTENDED_NOTE = ("LOOKUP ONLY. Consult this by URL for a page that is ALREADY in the pipeline (on the keeper list). "
                 "Never iterate it to decide what to process: being listed here does not put a page into the pipeline.")
MERGED_FILE      = os.path.join(config.DATA_DIR, "03_merged.json")   # GA4 traffic (3_ga4_merge.py)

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

# ── Tagging: what is this amount for? ────────────────────────────────────────
# Keyword rules, checked in a window around each match. The closest keywords win
# (score falls off with distance); ties go to the earlier rule. Heuristic only —
# the tag is a sorting aid for review, not a verdict. Tune the word lists as needed.
TAG_RULES = [
    ("rent",          r"monthly|\brent(?:al)?s?\b|per month|a month|each month|/\s?mo\b|per person per month|month-to-month"),
    ("community_fee", r"community fee|entrance fee|one[- ]time|buy-?in|deposit|move-?in|second person|non-?refundable"),
    ("care_level",    r"level[- ]of[- ]care|care level|care charge|levels? of care|care fee|care rate"),
    ("event_class",   r"\bevents?\b|\bclass(?:es)?\b|registration|register|ticket|admission|\btours?\b|field trip|lecture|"
                      r"dinner|lunch|brunch|concert|seminar|workshop|rsvp|tuition|\btrip\b|performance|"
                      r"cost (?:for|of) the|to attend|\bjoin us\b"),
    ("donation",      r"donat|\bgifts?\b|\bgala\b|sponsor|scholarship|\bfunds?\b|fundrais|campaign|pledge|raised|"
                      r"\braise\b|\bgrants?\b|foundation|auction|\bmatch|philanthrop|endow|bequest|contribut|in memory|"
                      r"tribute|\bgiving\b|\bbids?\b"),
    ("perk_benefit",  r"credit|allowance|discount|savings|\bsave\b|coupon|\bfree\b|waive|included|complimentary"),
    ("other_cost",    r"\bfees?\b|\bcosts?\b|\bprices?\b|pricing|\bcharges?\b|\brates?\b|\bpay\b|payment"),
]
_TAG_RES = [(name, re.compile(rx, re.I)) for name, rx in TAG_RULES]
LIVING_COST_TAGS = {"rent", "community_fee", "care_level"}
TAG_BEFORE, TAG_AFTER = 80, 60   # chars of context scored either side of a match


def classify(text: str, s: int, e: int) -> tuple[str, list[str]]:
    """Return (primary_tag, all_tags_in_window) for the match at text[s:e]."""
    lo, hi = max(0, s - TAG_BEFORE), min(len(text), e + TAG_AFTER)
    window = text[lo:hi]
    ms, me = s - lo, e - lo
    scores: dict[str, float] = {}
    for name, rx in _TAG_RES:
        for m in rx.finditer(window):
            gap = 0 if (m.end() >= ms and m.start() <= me) else min(abs(m.end() - ms), abs(m.start() - me))
            scores[name] = scores.get(name, 0.0) + 1.0 / (1.0 + gap / 25.0)
    if not scores:
        return "unclassified", []
    order = [n for n, _ in _TAG_RES]
    primary = max(scores, key=lambda n: (round(scores[n], 6), -order.index(n)))
    return primary, [n for n in order if n in scores]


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
        tag, all_tags = classify(text, s, e)
        found.append({
            "kind": kind,
            "tag": tag,
            "all_tags": all_tags,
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
        "tags":           sorted({m["tag"] for m in matches}),
        "has_living_cost": any(m["tag"] in LIVING_COST_TAGS for m in matches),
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
        "mentions_by_tag":      dict(Counter(m["tag"] for r in results for m in r["matches"]).most_common()),
        "pages_by_tag":         dict(Counter(t for r in results for t in r["tags"]).most_common()),
        "pages_with_living_cost": n(lambda r: r["has_living_cost"]),
        "living_cost_by_type":  {t: sum(1 for r in results if (r["type"] or "unknown") == t and r["has_living_cost"])
                                 for t in by_type},
    }


def write_mentions_csv(results: list[dict]):
    """One row per mention, so every price can be traced to its URL and reviewed/filtered by tag."""
    cols = ["URL", "Title", "Page Type", "Tag", "Other Tags in Window", "Matched Text", "Match Kind",
            "Context", "Word Offset", "Past Excel Cutoff", "Past Rewrite Cutoff",
            "Reviewed Tag (edit me)", "Action (edit me)"]
    with open(OUT_MENTIONS_CSV, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in sorted(results, key=lambda r: r["url"]):
            for m in r["matches"]:
                w.writerow([
                    r["url"], r["title"], r["type"], m["tag"],
                    ", ".join(t for t in m["all_tags"] if t != m["tag"]),
                    m["text"], m["kind"], m["context"], m["offset_words"],
                    "YES" if m["past_excel_cutoff"] else "",
                    "YES" if m["past_rewrite_cutoff"] else "",
                    "", "",
                ])


def write_csv(results: list[dict]):
    cols = ["URL", "Title", "Type", "Status", "Words", "Chars", "Length Flags",
            "$ Mentions", "Loose Mentions", "Price-talk Words", "Tags", "Living-cost?",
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
                ", ".join(r["tags"]), "YES" if r["has_living_cost"] else "",
                "YES" if r["price_after_excel_cutoff"] else "",
                "YES" if r["price_after_rewrite_cutoff"] else "",
                " | ".join(amounts[:15]), snippets,
            ])


def write_extended_caps(pages: list[dict], results: list[dict], keeper_urls: set | None = None) -> dict:
    """List the pages that need a bigger limit than the defaults, so the rewrite steps can
    consult it (NOT consumed by anything yet - see PIPELINE.md Part 6).

    A page is listed if it is over the rewrite input cap (3,000 words), over the practical
    output limit (~2,000 words), or has a price mention past the input cutoff.
    The keeper list decides what is in the pipeline; this list only says how big a limit a page needs
    IF it is there. It is lookup-only (see EXTENDED_NOTE): consumers must never use it to add pages.
    With keeper_urls given, a keeper-only copy is also written and every row is marked keeper/not.
    Suggested values are estimates, not settings:
      est_output_tokens ~ words x 2.0   (about 1.35 tokens/word plain text, plus Gutenberg markup)
      strategy: single_call_raise_cap  (<= 8,000 est. tokens - fits an 8K-output provider)
                chunk_or_manual        (> 8,000 - split by heading, or migrate by hand)
    """
    import hashlib
    text_by_url = {p.get("url", ""): (p.get("body_text") or "") for p in pages}
    rows = []
    for r in results:
        reasons = []
        if r["word_count"] > REWRITE_WORD_LIMIT:
            reasons.append("over_3000_word_input_cap")
        if r["word_count"] > OUTPUT_RISK_WORDS:
            reasons.append("over_2000_word_output_risk")
        if r["price_after_rewrite_cutoff"]:
            reasons.append("price_past_input_cutoff")
        if not reasons:
            continue
        est_tokens = int(r["word_count"] * 2.0)
        rows.append({
            "url": r["url"], "title": r["title"], "type": r["type"],
            "words": r["word_count"], "chars": r["char_count"],
            "reasons": reasons,
            "has_price": r["has_price"],
            "price_mentions_past_cutoff": sum(1 for m in r["matches"] if m["past_rewrite_cutoff"]),
            "suggested_max_input_words": ((r["word_count"] + 499) // 500) * 500,
            "est_output_tokens": est_tokens,
            "suggested_max_tokens": ((est_tokens + 999) // 1000) * 1000 + 500,
            "strategy": "single_call_raise_cap" if est_tokens <= 8000 else "chunk_or_manual",
            "text_hash": hashlib.md5(text_by_url.get(r["url"], "").encode("utf-8")).hexdigest()[:10],
        })
    by_hash = defaultdict(list)
    for x in rows:
        by_hash[x["text_hash"]].append(x["url"])
    for x in rows:
        same = [u for u in by_hash[x["text_hash"]] if u != x["url"]]
        x["identical_text_as"] = same
    rows.sort(key=lambda x: -x["words"])
    for x in rows:
        x["keeper"] = (x["url"].rstrip("/") in keeper_urls) if keeper_urls is not None else None

    def _write(json_path, csv_path, subset, scope):
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump({"_note": EXTENDED_NOTE, "scope": scope, "pages": {x["url"]: x for x in subset}},
                      f, indent=2, ensure_ascii=False)
        with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["URL", "Title", "Type", "Keeper?", "Words", "Chars", "Reasons", "Has Price",
                        "Price Mentions Past Cutoff", "Suggested Max Input Words", "Est Output Tokens",
                        "Suggested Max Tokens", "Strategy", "Identical Text As"])
            for x in subset:
                k = "" if x["keeper"] is None else ("YES" if x["keeper"] else "NO")
                w.writerow([x["url"], x["title"], x["type"], k, x["words"], x["chars"], ", ".join(x["reasons"]),
                            "YES" if x["has_price"] else "", x["price_mentions_past_cutoff"] or "",
                            x["suggested_max_input_words"], x["est_output_tokens"], x["suggested_max_tokens"],
                            x["strategy"], " | ".join(x["identical_text_as"])])

    _write(OUT_EXTENDED_JSON, OUT_EXTENDED_CSV, rows, "all_pages")
    keeper_rows = [x for x in rows if x["keeper"]] if keeper_urls is not None else None
    if keeper_rows is not None:
        _write(OUT_EXTENDED_KEEPERS_JSON, OUT_EXTENDED_KEEPERS_CSV, keeper_rows, "keepers_only")
    return {"pages_listed": len(rows),
            "keeper_pages_listed": (len(keeper_rows) if keeper_rows is not None else None),
            "single_call_raise_cap": sum(1 for x in rows if x["strategy"] == "single_call_raise_cap"),
            "chunk_or_manual": sum(1 for x in rows if x["strategy"] == "chunk_or_manual"),
            "price_past_cutoff": [x["url"] for x in rows if "price_past_input_cutoff" in x["reasons"]]}


def load_keeper_urls(path: str) -> set[str]:
    """URLs from column A of a keeper CSV (ftj_keeper_list.csv). Tries UTF-8, then cp1252."""
    rows = []
    for enc in ("utf-8-sig", "cp1252"):
        try:
            with open(path, encoding=enc, newline="") as f:
                rows = list(csv.reader(f))
            break
        except UnicodeDecodeError:
            continue
    return {r[0].strip().rstrip("/") for r in rows[1:] if r and r[0].strip().startswith("http")}


def _ga_start_date():
    """GA4 export start (from data/03_ga_meta.json, written by 3_ga4_merge.py); falls back to 2022-07-01."""
    try:
        with open(os.path.join(config.DATA_DIR, "03_ga_meta.json"), encoding="utf-8") as f:
            return datetime.strptime(json.load(f)["ga_start"], "%m/%d/%y")
    except Exception:
        return datetime(2022, 7, 1)


def write_keeper_outputs(results: list[dict], keeper_urls: set[str]) -> dict:
    """Price check + traffic comparison restricted to the keeper list.
    Traffic/dates come from data/03_merged.json when present (run 3_ga4_merge.py first)."""
    traffic = {}
    if os.path.exists(MERGED_FILE):
        with open(MERGED_FILE, encoding="utf-8") as f:
            traffic = {p.get("url", "").rstrip("/"): p for p in json.load(f)}
    else:
        log.warning("  data/03_merged.json not found - keeper CSV will have no traffic columns "
                    "(run 3_ga4_merge.py).")

    by_url = {r["url"].rstrip("/"): r for r in results}
    kept = [by_url[u] for u in keeper_urls if u in by_url]
    missing = sorted(u for u in keeper_urls if u not in by_url)
    today, ga_start = datetime.now(), _ga_start_date()

    def views(r):   return int((traffic.get(r["url"].rstrip("/"), {}).get("pageviews_lifetime") or 0))
    def created(r): return traffic.get(r["url"].rstrip("/"), {}).get("date_created", "")

    def views_per_year(r):
        try:
            eff = max(datetime.fromisoformat(created(r)[:10]), ga_start)
        except ValueError:
            eff = ga_start
        return round(views(r) / max((today - eff).days / 365.25, 0.25), 1)

    rows = []
    for r in kept:
        for m in r["matches"]:
            rows.append([
                r["url"], r["title"], r["type"], created(r), views(r), views_per_year(r),
                "YES" if r["has_living_cost"] else "", m["tag"], m["text"], m["kind"], m["context"],
                ", ".join(t for t in m["all_tags"] if t != m["tag"]),
                "YES" if m["past_excel_cutoff"] else "", "YES" if m["past_rewrite_cutoff"] else "",
                "", "",
            ])
    rows.sort(key=lambda x: (-x[4], x[0]))
    cols = ["URL", "Title", "Page Type", "Date Created", "Pageviews (Lifetime)", "Views/Year",
            "Living-cost page?", "Tag", "Matched Text", "Match Kind", "Context", "Other Tags Nearby",
            "Past 32K Cutoff", "Past 3K-Word Cutoff", "Reviewed Tag (edit me)", "Action (edit me)"]
    with open(OUT_KEEPERS_CSV, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        w.writerows(rows)

    with_price = [r for r in kept if r["has_price"]]
    return {
        "keepers_listed":         len(keeper_urls),
        "keepers_found_in_scan":  len(kept),
        "keepers_not_in_scan":    missing[:20],
        "keepers_with_price":     len(with_price),
        "keepers_with_living_cost": sum(1 for r in kept if r["has_living_cost"]),
        "keeper_price_mentions":  len(rows),
        "keepers_by_type":        dict(Counter(r["type"] or "unknown" for r in with_price)),
        "keepers_no_traffic_with_price": sum(1 for r in with_price if views(r) == 0),
        "keepers_length_flags": {
            "excel_truncated":   sum(1 for r in kept if "excel_truncated" in r["length_flags"]),
            "rewrite_input_cap": sum(1 for r in kept if "rewrite_input_cap" in r["length_flags"]),
            "output_cap_risk":   sum(1 for r in kept if "output_cap_risk" in r["length_flags"]),
        },
        "keepers_price_past_cutoff": sum(1 for r in kept if r["price_after_excel_cutoff"]
                                         or r["price_after_rewrite_cutoff"]),
        "traffic_loaded":         bool(traffic),
    }


def main():
    ap = argparse.ArgumentParser(description="Scan extracted page text for price mentions.")
    ap.add_argument("--in", dest="infile", default=IN_FILE, help="content JSON (default data/02_content.json)")
    ap.add_argument("--context", type=int, default=90, help="chars of context either side of each match")
    ap.add_argument("--keepers", nargs="?", const=config.PHASE2_KEEPER_CSV, default=None, metavar="CSV",
                    help="Also write a keeper-only price/traffic worklist (output/02_price_keepers.csv) "
                         "for the URLs in this keeper CSV (default: ftj_keeper_list.csv). The full scan "
                         "still covers every page - it is what you use to choose keepers.")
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

    keeper_urls = None
    keeper_summary = None
    if args.keepers:
        if not os.path.exists(args.keepers):
            log.error(f"Keeper CSV not found: {args.keepers}  (export it from the audit dashboard first)")
            sys.exit(1)
        keeper_urls = load_keeper_urls(args.keepers)
        keeper_summary = write_keeper_outputs(results, keeper_urls)
        summary["keepers"] = keeper_summary
    summary["extended_caps"] = write_extended_caps(pages, results, keeper_urls)

    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump({"summary": summary, "pages": results}, f, indent=2, ensure_ascii=False)
    write_csv(results)
    write_mentions_csv(results)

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
    log.info("Mentions by tag (heuristic):")
    for t, c in s["mentions_by_tag"].items():
        log.info(f"  {t:<14} {c:>5} mentions  |  {s['pages_by_tag'].get(t, 0)} pages")
    log.info(f"Pages with a living-cost tag (rent / community_fee / care_level): "
             f"{s['pages_with_living_cost']}  {s['living_cost_by_type']}")
    e = summary["extended_caps"]
    log.info(f"Extended-cap list: {e['pages_listed']} pages "
             f"({e['single_call_raise_cap']} fit one call with a raised cap, {e['chunk_or_manual']} need chunking/manual)")
    log.info(f"  price past the 3,000-word cutoff on: {e['price_past_cutoff']}")
    if e["keeper_pages_listed"] is not None:
        log.info(f"  of those, on the keeper list: {e['keeper_pages_listed']} "
                 f"(keeper-only copy: {OUT_EXTENDED_KEEPERS_CSV}). Non-keepers are never re-added; the list is lookup-only.")
    else:
        log.info("  (no keeper list given: run with --keepers to mark which of these are in the pipeline)")
    if keeper_summary:
        k = keeper_summary
        log.info(f"\nKEEPERS ({args.keepers}):")
        log.info(f"  Listed {k['keepers_listed']}, found in scan {k['keepers_found_in_scan']}"
                 + (f"  | NOT in scan: {k['keepers_not_in_scan']}" if k["keepers_not_in_scan"] else ""))
        log.info(f"  With price mentions:   {k['keepers_with_price']}  {k['keepers_by_type']}")
        log.info(f"  With living-cost $:    {k['keepers_with_living_cost']}")
        log.info(f"  Price mentions total:  {k['keeper_price_mentions']}")
        log.info(f"  Price-bearing keepers with 0 views: {k['keepers_no_traffic_with_price']}")
        log.info(f"  Length flags among keepers: {k['keepers_length_flags']}"
                 f"  | price past a cutoff: {k['keepers_price_past_cutoff']}")
        log.info(f"Saved -> {OUT_KEEPERS_CSV}")
    log.info(f"\nSaved -> {OUT_JSON}")
    log.info(f"Saved -> {OUT_CSV}")
    log.info(f"Saved -> {OUT_MENTIONS_CSV}")


if __name__ == "__main__":
    main()
