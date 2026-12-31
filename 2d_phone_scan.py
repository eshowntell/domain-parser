#!/usr/bin/env python3
"""
2d_phone_scan.py  —  Find every phone number in the extracted page text, with the
10 words either side, so old numbers can be cleaned up / swapped for new ones.

Reads the FULL text from data/02_content.json (never the Excel/CSV, which cut at
32,000 chars). Read-only: does not touch the site or any other file.

"Not in the header or footer": 2_extract.py already removes theme header/footer/nav
(REST `content.rendered` never contains them; the scrape path strips them), so
body_text is page content only. As a check, the scan reports how many pages each
number appears on; a number on a large share of pages is probably theme-level and
is marked "Sitewide?" in the summary.

What counts as a number:
  ten_digit      (253) 752-6621 | 253-752-6621 | 253.752.6621 | 253 752 6621 | +1 253 752 6621
                 (area code and exchange must start 2-9, which cuts false positives)
  no_area_code   752-6621  (7 digits only; review these by hand)
  tel_link       a number found in a <a href="tel:..."> link in the body. If the link's visible
                 text already shows the number, the normal text mention is flagged "Is tel: Link";
                 if the text does NOT show it ("Call us today"), it is added as its own
                 mention (kind tel_link_hidden) with the link text. Needs `tel_links` in
                 02_content.json: new extractions have it; for an existing file run
                 `python 2_extract.py --tel-only` (re-fetches pages, resumable).
Not caught: bare 10-digit runs (2537526621), vanity numbers, callto:/sms: links.

Known vs unknown: with a known-numbers sheet (config.KNOWN_PHONE_NUMBERS_FILE / --known; columns
"tracked number", "default/rule", "dni pool", "name") every number is labelled
  Known: tracked        a call-tracking number from the sheet (campaign name + where it forwards)
  Known: main/default   a number the tracked numbers forward to
  UNKNOWN               not in the sheet -> goes on the call list (output/02_phone_unknown_numbers.csv)

Outputs:
  data/02_phone_scan.json            full detail (per page + per distinct number)
  output/02_phone_unknown_numbers.csv  CALL LIST: each unknown number, how many pages, the URLs, sample
                                     context, blank "Who/What is this" + "Action" columns
  output/02_phone_mentions.csv       one row per mention: URL, number, ±10-word context
  output/02_phone_numbers.csv        one row per distinct number, with a blank
                                     "New number (edit me)" column — the old->new key
                                     for the (planned) replacement step in the rewrite phase
  output/02_phone_keepers.csv        (with --keepers) mentions on keeper pages only

USAGE
  python 2d_phone_scan.py                 # scan data/02_content.json
  python 2d_phone_scan.py --words 10      # words of context each side (default 10)
  python 2d_phone_scan.py --keepers       # also write the keeper-only list (ftj_keeper_list.csv)
  python 2d_phone_scan.py --keepers my_keepers.csv
"""

import argparse
import csv
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime

sys.path.insert(0, os.path.dirname(__file__))
import config
from utils import setup_logging

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

log = setup_logging("2d_phone_scan")

IN_FILE       = os.path.join(config.DATA_DIR, "02_content.json")
MERGED_FILE   = os.path.join(config.DATA_DIR, "03_merged.json")
OUT_JSON      = os.path.join(config.DATA_DIR, "02_phone_scan.json")
OUT_MENTIONS  = os.path.join(config.OUTPUT_DIR, "02_phone_mentions.csv")
OUT_NUMBERS   = os.path.join(config.OUTPUT_DIR, "02_phone_numbers.csv")
OUT_KEEPERS   = os.path.join(config.OUTPUT_DIR, "02_phone_keepers.csv")
OUT_UNKNOWN   = os.path.join(config.OUTPUT_DIR, "02_phone_unknown_numbers.csv")

SITEWIDE_SHARE = 0.30   # a number on >= this share of scanned pages is flagged "Sitewide?"

_SEP = r"[\s.\-– ]"
# 10-digit NANP: optional +1/1, area code (parens optional), exchange, line
TEN_DIGIT = re.compile(
    r"(?<![\d$.,\-/])(?:\+?1" + _SEP + r"?)?"
    r"(?:\(\s?[2-9]\d{2}\s?\)|[2-9]\d{2})" + _SEP + r"{0,2}"
    r"[2-9]\d{2}" + _SEP + r"?\d{4}(?!\d)"
)
# 7-digit local number (no area code)
SEVEN_DIGIT = re.compile(r"(?<![\d$.,\-/])[2-9]\d{2}[\-.]\d{4}(?![\d\-])")


def normalize(raw: str) -> str:
    d = re.sub(r"\D", "", raw)
    if len(d) >= 10:
        d = d[-10:]
        return f"{d[:3]}-{d[3:6]}-{d[6:]}"
    return f"{d[:3]}-{d[3:]}"


def find_numbers(text: str, n_words: int) -> list[dict]:
    spans = []
    out = []

    def add(kind: str, m: re.Match):
        s, e = m.start(), m.end()
        before = text[:s].split()[-n_words:]
        after = text[e:].split()[:n_words]
        raw = re.sub(r"\s+", " ", m.group(0)).strip()
        out.append({
            "kind": kind,
            "raw": raw,
            "normalized": normalize(raw),
            "context": " ".join(before + [f"[[{raw}]]"] + after),
            "offset_words": text.count(" ", 0, s) + 1,
            "tel_link": False,
            "link_text": "",
        })
        spans.append((s, e))

    for m in TEN_DIGIT.finditer(text):
        add("ten_digit", m)
    for m in SEVEN_DIGIT.finditer(text):
        if not any(m.start() < e and m.end() > s for s, e in spans):
            add("no_area_code", m)
    out.sort(key=lambda x: x["offset_words"])
    return out


def apply_tel_links(matches: list[dict], tel_links: list[dict], n_words: int) -> None:
    """Fold tel: links into the text matches (flag) or add them as their own mention (hidden)."""
    for t in tel_links:
        digits = re.sub(r"\D", "", t.get("number", ""))
        if len(digits) < 7:
            continue
        core = digits[-10:]
        norm = normalize(t["number"])
        if core in re.sub(r"\D", "", t.get("text", "")):
            hit = next((m for m in matches if m["normalized"] == norm and not m["tel_link"]), None)
            if hit:
                hit["tel_link"] = True
                continue
        before = (t.get("before") or "").split()[-n_words:]
        after = (t.get("after") or "").split()[:n_words]
        label = f"tel:{t['number']}" + (f' "{t["text"]}"' if t.get("text") else "")
        matches.append({
            "kind": "tel_link_hidden", "raw": t["number"], "normalized": norm,
            "context": " ".join(before + [f"[[{label}]]"] + after),
            "offset_words": None, "tel_link": True, "link_text": t.get("text", ""),
        })


def scan_page(page: dict, n_words: int) -> dict:
    text = page.get("body_text", "") or ""
    matches = find_numbers(text, n_words)
    tel_links = page.get("tel_links")            # None = tel data was never extracted for this page
    if tel_links:
        apply_tel_links(matches, tel_links, n_words)
    matches.sort(key=lambda m: (m["offset_words"] is None, m["offset_words"] or 0))
    counts = Counter(m["normalized"] for m in matches)
    for m in matches:
        m["times_on_page"] = counts[m["normalized"]]
    return {
        "url": page.get("url", ""),
        "title": page.get("title", ""),
        "type": page.get("type", ""),
        "status": page.get("status", ""),
        "word_count": len(text.split()),
        "phone_count": len(matches),
        "tel_data": tel_links is not None,
        "tel_link_count": len(tel_links) if tel_links else 0,
        "distinct_numbers": sorted(counts),
        "matches": matches,
    }


def _fmt10(raw) -> str:
    d = re.sub(r"\D", "", str(raw or ""))
    d = d[-10:] if len(d) >= 10 else d
    return f"{d[:3]}-{d[3:6]}-{d[6:]}" if len(d) == 10 else ""


def load_known(path: str):
    """Read the known-numbers sheet (.xlsx or .csv). Returns (tracked, defaults):
       tracked  = {normalized number: {"name", "forwards_to", "pool"}}
       defaults = {normalized number the tracked numbers forward to}"""
    rows = []
    if path.lower().endswith((".xlsx", ".xlsm")):
        import openpyxl
        ws = openpyxl.load_workbook(path, read_only=True, data_only=True).active
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
    else:
        for enc in ("utf-8-sig", "cp1252"):
            try:
                with open(path, encoding=enc, newline="") as f:
                    rows = [list(r) for r in csv.reader(f)]
                break
            except UnicodeDecodeError:
                continue
    if not rows:
        return {}, set()
    header = [str(c or "").strip().lower() for c in rows[0]]

    def col(*names):
        for i, h in enumerate(header):
            if any(n in h for n in names):
                return i
        return None

    c_t, c_d, c_p, c_n = col("tracked"), col("default", "rule"), col("dni", "pool"), col("name")
    tracked, defaults = {}, set()
    for r in rows[1:]:
        get = lambda i: (r[i] if i is not None and i < len(r) else None)
        t, d = _fmt10(get(c_t)), _fmt10(get(c_d))
        if d:
            defaults.add(d)
        if t:
            tracked[t] = {"name": str(get(c_n) or "").strip(), "forwards_to": d,
                          "pool": str(get(c_p) or "").strip()}
    return tracked, defaults


def known_info(norm: str, known) -> dict:
    """Label one normalized number. known=None means no sheet was supplied."""
    if known is None:
        return {"status": "Not checked", "name": "", "forwards_to": ""}
    tracked, defaults = known
    if norm in tracked:
        t = tracked[norm]
        name = t["name"] + (f" [DNI pool: {t['pool']}]" if t["pool"] else "")
        return {"status": "Known: tracked", "name": name, "forwards_to": t["forwards_to"]}
    if norm in defaults:
        return {"status": "Known: main/default", "name": "number the tracked numbers forward to", "forwards_to": ""}
    return {"status": "UNKNOWN", "name": "", "forwards_to": ""}


def apply_known(results: list[dict], known) -> None:
    for r in results:
        for m in r["matches"]:
            k = known_info(m["normalized"], known)
            m["known_status"], m["known_name"], m["forwards_to"] = k["status"], k["name"], k["forwards_to"]
        r["unknown_numbers"] = sorted({m["normalized"] for m in r["matches"] if m["known_status"] == "UNKNOWN"})


def build_numbers(results: list[dict], known=None, traffic=None) -> list[dict]:
    mentions, pages, first = Counter(), defaultdict(set), {}
    kinds = defaultdict(set)
    tels = Counter()
    contexts = defaultdict(list)
    traffic = traffic or {}
    views = lambda u: int((traffic.get(u.rstrip("/"), {}).get("pageviews_lifetime") or 0))
    for r in results:
        for m in r["matches"]:
            k = m["normalized"]
            mentions[k] += 1
            tels[k] += 1 if m.get("tel_link") else 0
            pages[k].add(r["url"])
            kinds[k].add(m["kind"])
            first.setdefault(k, (r["url"], m["context"]))
            if len(contexts[k]) < 3 and all(c[0] != r["url"] for c in contexts[k]):
                contexts[k].append((r["url"], m["context"]))
    total_pages = max(len(results), 1)
    rows = []
    for k, n in mentions.most_common():
        share = len(pages[k]) / total_pages
        urls = sorted(pages[k], key=lambda u: (-views(u), u))
        info = known_info(k, known)
        rows.append({
            "number": k, "mentions": n, "pages": len(pages[k]),
            "status": info["status"], "known_as": info["name"], "forwards_to": info["forwards_to"],
            "urls": urls, "total_views": sum(views(u) for u in urls),
            "contexts": [c[1] for c in contexts[k]],
            "share_of_pages": round(share, 3),
            "sitewide": share >= SITEWIDE_SHARE,
            "kinds": sorted(kinds[k]), "tel_links": tels[k],
            "example_url": first[k][0], "example_context": first[k][1],
        })
    return rows


def load_keeper_urls(path: str) -> set[str]:
    rows = []
    for enc in ("utf-8-sig", "cp1252"):
        try:
            with open(path, encoding=enc, newline="") as f:
                rows = list(csv.reader(f))
            break
        except UnicodeDecodeError:
            continue
    return {r[0].strip().rstrip("/") for r in rows[1:] if r and r[0].strip().startswith("http")}


def write_mentions(results, path, traffic=None):
    cols = ["URL", "Title", "Page Type", "Number (as written)", "Normalized", "Known?", "Known As", "Kind",
            "Is tel: Link", "Link Text (tel: links)", "Context (10 words either side)",
            "Times This Number Is On Page", "Word Offset"]
    if traffic is not None:
        cols.insert(3, "Pageviews (Lifetime)")
    cols.append("Replace With (edit me)")
    n = 0
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in sorted(results, key=lambda r: r["url"]):
            for m in r["matches"]:
                row = [r["url"], r["title"], r["type"], m["raw"], m["normalized"],
                       m.get("known_status", ""), m.get("known_name", ""), m["kind"],
                       "YES" if m.get("tel_link") else "", m.get("link_text", ""),
                       m["context"], m["times_on_page"],
                       "" if m["offset_words"] is None else m["offset_words"], ""]
                if traffic is not None:
                    row.insert(3, int(traffic.get(r["url"].rstrip("/"), {}).get("pageviews_lifetime") or 0))
                w.writerow(row)
                n += 1
    return n


def load_notes():
    """phone_notes.json: what a person has said about a number, so a re-scan does not lose it."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "phone_notes.json")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_numbers(rows):
    notes = load_notes()
    with open(OUT_NUMBERS, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Number", "Known?", "Known As / Campaign", "Forwards To", "Mentions", "Pages",
                    "Share of Pages", "Sitewide?", "Kinds", "tel: Links",
                    "Example URL", "Example Context", "New Number (edit me)", "Note (edit me)"])
        for r in rows:
            w.writerow([r["number"], r["status"], r["known_as"], r["forwards_to"], r["mentions"], r["pages"],
                        f"{r['share_of_pages']:.1%}", "YES" if r["sitewide"] else "", ", ".join(r["kinds"]),
                        r["tel_links"] or "", r["example_url"], r["example_context"],
                        notes.get(r["number"], {}).get("new", ""), notes.get(r["number"], {}).get("note", "")])


def write_unknown(rows):
    """The call list: numbers not in the known-numbers sheet, busiest first."""
    unknown = sorted((r for r in rows if r["status"] == "UNKNOWN"),
                     key=lambda r: (-r["pages"], -r["mentions"], r["number"]))
    with open(OUT_UNKNOWN, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Number", "Mentions", "Pages", "Total Views of Those Pages", "Kinds",
                    "Pages (URLs, most-viewed first, up to 20)", "Sample Context (up to 3)",
                    "Who / What Is This (edit me)", "Action (edit me)"])
        for r in unknown:
            w.writerow([r["number"], r["mentions"], r["pages"], r["total_views"], ", ".join(r["kinds"]),
                        "\n".join(r["urls"][:20]) + (f"\n… +{len(r['urls']) - 20} more" if len(r["urls"]) > 20 else ""),
                        "\n".join(r["contexts"]), "", ""])
    return len(unknown)


def main():
    ap = argparse.ArgumentParser(description="Scan extracted page text for phone numbers.")
    ap.add_argument("--in", dest="infile", default=IN_FILE, help="content JSON (default data/02_content.json)")
    ap.add_argument("--words", type=int, default=10, help="words of context either side (default 10)")
    ap.add_argument("--keepers", nargs="?", const=config.PHASE2_KEEPER_CSV, default=None, metavar="CSV",
                    help="Also write output/02_phone_keepers.csv for the URLs in this keeper CSV "
                         "(default ftj_keeper_list.csv)")
    ap.add_argument("--known", default=getattr(config, "KNOWN_PHONE_NUMBERS_FILE", ""), metavar="FILE",
                    help="Known-numbers sheet (.xlsx/.csv). Default: KNOWN_PHONE_NUMBERS_FILE in .env")
    args = ap.parse_args()

    log.info("=" * 65)
    log.info("STEP 2d — Phone number scan")
    log.info("=" * 65)
    if not os.path.exists(args.infile):
        log.error(f"{args.infile} not found. Run 2_extract.py first.")
        sys.exit(1)
    with open(args.infile, encoding="utf-8") as f:
        pages = json.load(f)
    log.info(f"Loaded {len(pages)} pages from {args.infile}")

    results = [scan_page(p, args.words) for p in pages]

    known = None
    if args.known and os.path.exists(args.known):
        known = load_known(args.known)
        log.info(f"Known-numbers sheet: {len(known[0])} tracked numbers, {len(known[1])} forward-to numbers ({args.known})")
    else:
        log.warning("No known-numbers sheet (set KNOWN_PHONE_NUMBERS_FILE in .env or pass --known) — "
                    "numbers will not be labelled known/unknown.")
    apply_known(results, known)

    traffic = {}
    if os.path.exists(MERGED_FILE):
        with open(MERGED_FILE, encoding="utf-8") as f:
            traffic = {p.get("url", "").rstrip("/"): p for p in json.load(f)}
    numbers = build_numbers(results, known, traffic)

    with_phone = [r for r in results if r["phone_count"]]
    summary = {
        "generated": datetime.now().isoformat(timespec="seconds"),
        "pages_scanned": len(results),
        "pages_with_phone": len(with_phone),
        "total_mentions": sum(r["phone_count"] for r in results),
        "distinct_numbers": len(numbers),
        "sitewide_numbers": [r["number"] for r in numbers if r["sitewide"]],
        "by_type": {t: sum(1 for r in with_phone if (r["type"] or "unknown") == t)
                    for t in sorted({r["type"] or "unknown" for r in results})},
        "no_area_code_mentions": sum(1 for r in results for m in r["matches"] if m["kind"] == "no_area_code"),
        "pages_with_tel_data": sum(1 for r in results if r["tel_data"]),
        "pages_with_tel_links": sum(1 for r in results if r["tel_link_count"]),
        "tel_link_mentions": sum(1 for r in results for m in r["matches"] if m.get("tel_link")),
        "tel_link_hidden_mentions": sum(1 for r in results for m in r["matches"] if m["kind"] == "tel_link_hidden"),
        "known_sheet_loaded": known is not None,
        "unknown_numbers": sum(1 for n in numbers if n["status"] == "UNKNOWN"),
        "unknown_mentions": sum(n["mentions"] for n in numbers if n["status"] == "UNKNOWN"),
        "pages_with_unknown_number": sum(1 for r in results if r["unknown_numbers"]),
        "known_tracked_numbers_found": sum(1 for n in numbers if n["status"] == "Known: tracked"),
    }

    keeper_info = None
    if args.keepers:
        if not os.path.exists(args.keepers):
            log.error(f"Keeper CSV not found: {args.keepers}  (export it from the audit dashboard first)")
            sys.exit(1)
        keepers = load_keeper_urls(args.keepers)
        kept = [r for r in results if r["url"].rstrip("/") in keepers]
        n = write_mentions(kept, OUT_KEEPERS, traffic=traffic)
        keeper_info = {"keepers_listed": len(keepers), "keepers_found": len(kept),
                       "keepers_with_phone": sum(1 for r in kept if r["phone_count"]), "mentions": n,
                       "distinct_numbers": len({m["normalized"] for r in kept for m in r["matches"]})}
        summary["keepers"] = keeper_info

    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump({"summary": summary, "numbers": numbers, "pages": results}, f, indent=2, ensure_ascii=False)
    write_mentions(results, OUT_MENTIONS)
    write_numbers(numbers)
    n_unknown = write_unknown(numbers) if known is not None else 0

    s = summary
    log.info("")
    log.info(f"Pages scanned: {s['pages_scanned']}  |  with a phone number: {s['pages_with_phone']}  {s['by_type']}")
    log.info(f"Mentions: {s['total_mentions']}  |  distinct numbers: {s['distinct_numbers']}  "
             f"|  no-area-code mentions: {s['no_area_code_mentions']}")
    if s["pages_with_tel_data"] == 0:
        log.warning("No tel: link data in 02_content.json — tel: links are NOT included. "
                    "Run `python 2_extract.py --tel-only` to backfill (re-fetches pages; resumable).")
    else:
        log.info(f"tel: links — data for {s['pages_with_tel_data']} of {s['pages_scanned']} pages | pages with a tel: link: "
                 f"{s['pages_with_tel_links']} | numbers shown as links: {s['tel_link_mentions']} "
                 f"(of which link text hides the number: {s['tel_link_hidden_mentions']})")
        if s["pages_with_tel_data"] < s["pages_scanned"]:
            log.warning(f"  tel: data is partial ({s['pages_with_tel_data']}/{s['pages_scanned']} pages) — "
                        f"re-run `python 2_extract.py --tel-only` to finish the backfill.")
    if s["sitewide_numbers"]:
        log.info(f"Sitewide? (>= {SITEWIDE_SHARE:.0%} of pages — likely theme-level): {s['sitewide_numbers']}")
    else:
        log.info(f"No number is on >= {SITEWIDE_SHARE:.0%} of pages (header/footer numbers are not leaking into body text).")
    if known is not None:
        log.info(f"Known vs unknown: {s['known_tracked_numbers_found']} tracked number(s) found in page text | "
                 f"{s['unknown_numbers']} UNKNOWN number(s), {s['unknown_mentions']} mentions on "
                 f"{s['pages_with_unknown_number']} pages  -> call list: {OUT_UNKNOWN}")
    for r in numbers[:12]:
        log.info(f"  {r['number']}  [{r['status']}]  x{r['mentions']} on {r['pages']} pages")
    if keeper_info:
        log.info(f"KEEPERS: {keeper_info}")
        log.info(f"Saved -> {OUT_KEEPERS}")
    log.info(f"Saved -> {OUT_JSON}")
    log.info(f"Saved -> {OUT_MENTIONS}")
    log.info(f"Saved -> {OUT_NUMBERS}")


if __name__ == "__main__":
    main()
