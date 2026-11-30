#!/usr/bin/env python3
"""
2e_ai_errors.py  —  Read the "AI answer accuracy" report (error-prone-urls.html) and keep the
parts that help decide which pages to keep, fix, or cut.

The HTML is an experiment: 7 questions about Franke Tobey Jones put to four AI assistants (3 runs
each, with web search), graded against a 142-fact answer key. Two of its tables matter here:

  "Pages behind the errors"            one row per page the AIs read when they got something wrong:
                                       how many answers cited it, how many statements from it were
                                       wrong, the error rate, which models, which key facts it contradicts
  "Facts where the pages need attention"  one row per key fact: which pages show the WRONG value,
                                       which show the RIGHT value, and what to do about it
                                       (this is the corrections key for the pricing step)

Why it matters for keepers:
  * A page the AIs cite a lot is worth keeping (or, if it is being cut, needs a REAL redirect target,
    not the blog home) - AI tools keep sending people to it.
  * A page with wrong statements traced to it is a fix-first page.

Read-only. Reads config.AI_ERRORS_HTML (set in .env) or --html. Writes:
  data/02_ai_errors.json              pages + facts (read by 5_report.py)
  output/02_ai_errors_pages.csv       one row per page
  output/02_ai_error_facts.csv        one row per key fact (corrections key)

USAGE
  python 2e_ai_errors.py
  python 2e_ai_errors.py --html "C:/path/error-prone-urls.html"
"""

import argparse
import csv
import json
import os
import re
import sys
from datetime import datetime
from urllib.parse import urlparse

from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(__file__))
import config
from utils import setup_logging

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

log = setup_logging("2e_ai_errors")

OUT_JSON  = os.path.join(config.DATA_DIR, "02_ai_errors.json")
OUT_PAGES = os.path.join(config.OUTPUT_DIR, "02_ai_errors_pages.csv")
OUT_FACTS = os.path.join(config.OUTPUT_DIR, "02_ai_error_facts.csv")

OWN_HOSTS = ("franketobeyjones.com", "www.franketobeyjones.com")


def _num(s, default=0) -> int:
    m = re.search(r"\d+", s or "")
    return int(m.group(0)) if m else default


def _table_after(soup, heading_text: str):
    for h in soup.find_all(["h2", "h3", "h4"]):
        if heading_text.lower() in h.get_text(" ", strip=True).lower():
            t = h.find_next("table")
            if t is not None:
                return t
    return None


def parse_pages(soup) -> list[dict]:
    t = _table_after(soup, "Pages behind the errors")
    if t is None:
        log.error("Could not find the 'Pages behind the errors' table.")
        return []
    pages = []
    for tr in t.find_all("tr", class_="pgrow"):
        tds = tr.find_all("td")
        if len(tds) < 6:
            continue
        url = tr.get("data-url") or (tds[0].find("a") or {}).get("href", "")
        u = urlparse(url)
        meta = tds[0].find("div", class_="mut")
        meta_txt = meta.get_text(" ", strip=True) if meta else ""
        cited = _num(re.search(r"cited by\s+(\d+)", meta_txt).group(1)) if re.search(r"cited by\s+(\d+)", meta_txt) else 0
        qs = re.findall(r"Q\d+", meta_txt)
        shows_txt = tds[4].get_text(" ", strip=True)
        shows = shows_txt.split("The key says")[0].strip() or shows_txt[:60]
        key_facts = [re.sub(r"\s+Q\d+\s*$", "", x).strip(" •")
                     for x in shows_txt.split("The key says:")[-1].split("•") if x.strip()] if "The key says" in shows_txt else []
        pages.append({
            "url": url, "host": u.netloc.lower(), "path": u.path.rstrip("/").lower() or "/",
            "own_site": u.netloc.lower() in OWN_HOSTS,
            "cited_by_answers": cited, "questions": sorted(set(qs)),
            "wrong": _num(tds[1].get_text()), "outside_key": _num(tds[2].get_text()),
            "models": tds[3].get_text(" ", strip=True),
            "n_models": _num(tr.get("data-nmodels")),
            "error_rate_pct": _num(tr.get("data-rate"), _num(tds[5].get_text())),
            "status": tr.get("data-status", ""), "shows": shows, "key_facts_contradicted": key_facts[:12],
        })
    return pages


def parse_facts(soup) -> list[dict]:
    t = _table_after(soup, "Facts where the pages need attention")
    if t is None:
        log.error("Could not find the 'Facts where the pages need attention' table.")
        return []
    facts = []
    for tr in t.find_all("tr")[1:]:
        tds = tr.find_all("td")
        if len(tds) < 5:
            continue
        txt = tds[0].get_text(" ", strip=True)
        imp = re.search(r"\b(high-stakes|normal|minor)\b", txt)
        fact = txt[:imp.start()].strip() if imp else txt
        wrong_urls = [a.get("href") for a in tds[2].find_all("a") if a.get("href")]
        right_urls = [a.get("href") for a in tds[3].find_all("a") if a.get("href")]
        facts.append({
            "fact": fact, "importance": imp.group(1) if imp else "",
            "models": txt[imp.end():].strip() if imp else "",
            "wrong": _num(tds[1].get_text()),
            "pages_wrong": wrong_urls, "pages_right": right_urls,
            "right_value_nowhere": "none of the cited pages" in tds[3].get_text(" ", strip=True).lower(),
            "what_to_do": tds[4].get_text(" ", strip=True),
        })
    return facts


def main():
    ap = argparse.ArgumentParser(description="Parse the AI-answer accuracy report for keeper decisions.")
    ap.add_argument("--html", default=getattr(config, "AI_ERRORS_HTML", ""), help="error-prone-urls.html (default: AI_ERRORS_HTML in .env)")
    args = ap.parse_args()

    log.info("=" * 65)
    log.info("STEP 2e — AI answer accuracy (pages behind errors)")
    log.info("=" * 65)
    if not args.html or not os.path.exists(args.html):
        log.warning("No AI errors HTML (set AI_ERRORS_HTML in .env or pass --html) - skipped.")
        return
    html = open(args.html, encoding="utf-8", errors="replace").read()
    soup = BeautifulSoup(html, "lxml")
    gen = re.search(r"Generated\s+([\d\-: ]+UTC)", soup.get_text(" ", strip=True))

    pages, facts = parse_pages(soup), parse_facts(soup)
    own = [p for p in pages if p["own_site"]]
    for f in facts:
        f["own_pages_wrong"] = [u for u in f["pages_wrong"] if urlparse(u).netloc.lower() in OWN_HOSTS]

    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump({"generated_by_source": gen.group(1) if gen else "", "source": os.path.basename(args.html),
                   "parsed": datetime.now().isoformat(timespec="seconds"), "pages": pages, "facts": facts},
                  f, indent=2, ensure_ascii=False)
    with open(OUT_PAGES, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["URL", "Own Site?", "Cited By (answers)", "Questions", "Wrong Statements", "Outside Key",
                    "Error Rate %", "Models", "What The Page Shows", "Key Facts It Contradicts"])
        for p in sorted(pages, key=lambda p: (-p["wrong"], -p["cited_by_answers"])):
            w.writerow([p["url"], "YES" if p["own_site"] else "", p["cited_by_answers"], ", ".join(p["questions"]),
                        p["wrong"], p["outside_key"], p["error_rate_pct"], p["models"], p["shows"],
                        "\n".join(p["key_facts_contradicted"])])
    with open(OUT_FACTS, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Key Fact (the answer key's value)", "Importance", "Wrong Statements", "Models",
                    "Pages Showing A Wrong Value", "Pages Showing The Right Value", "Right Value On Any Cited Page?",
                    "What To Do", "Corrected Value / Decision (edit me)"])
        for x in facts:
            w.writerow([x["fact"], x["importance"], x["wrong"], x["models"], "\n".join(x["pages_wrong"]),
                        "\n".join(x["pages_right"]), "NO" if x["right_value_nowhere"] else "yes",
                        x["what_to_do"], ""])

    log.info(f"Source: {args.html}  ({gen.group(1) if gen else 'date unknown'})")
    log.info(f"Pages behind errors: {len(pages)} ({len(own)} on franketobeyjones.com; "
             f"{len(pages) - len(own)} third-party or www2)")
    log.info(f"  own-site: {sum(p['wrong'] for p in own)} wrong statements traced to them; "
             f"cited by {sum(p['cited_by_answers'] for p in own)} AI answers in total")
    for p in sorted(own, key=lambda p: -p["cited_by_answers"])[:6]:
        log.info(f"  cited by {p['cited_by_answers']:>3} answers | {p['wrong']:>2} wrong | {p['error_rate_pct']:>3}% | {p['path']}")
    hs = [x for x in facts if x["importance"] == "high-stakes"]
    log.info(f"Facts needing attention: {len(facts)} ({len(hs)} high-stakes); "
             f"{sum(1 for x in facts if x['right_value_nowhere'])} have the right value on no cited page")
    log.info(f"Saved -> {OUT_JSON}")
    log.info(f"Saved -> {OUT_PAGES}")
    log.info(f"Saved -> {OUT_FACTS}")


if __name__ == "__main__":
    main()
