#!/usr/bin/env python3
"""
7a_link_inventory.py - every hyperlink on every page (content area), one list per page URL.

READ-ONLY. Fetches each page from the live/old site (config.SITE_URL copy), strips the theme chrome the same way the
rewrite's text scrape does, and records each <a href> in order: text, href, absolute href, kind (page / file /
external / mail / tel / anchor), and the image inside it, if any.

Output:
  data/07_link_inventory.json   {page_url: [{text, href, abs, kind, img_src}, ...]}
  output/07_link_inventory.csv  one row per link (page, order, kind, text, href)
  output/07_link_summary.csv    one row per page: counts by kind

The remap step reads this with the keeper + remap lists: has links? -> need remapping? -> remap -> place.

Usage:
  python 7a_link_inventory.py                 # all pages in data/02_content.json
  python 7a_link_inventory.py --url /path     # one page
  python 7a_link_inventory.py --limit 20
"""
import argparse, csv, json, os, sys
from urllib.parse import urlparse

from bs4 import BeautifulSoup
from tqdm import tqdm

sys.path.insert(0, os.path.dirname(__file__))
import config
import link_tools
from rewrite_utils import fetch_page_html, _CHROME_SELECTORS
from utils import setup_logging

log = setup_logging("7a_link_inventory")
OUT_JSON = os.path.join(config.DATA_DIR, "07_link_inventory.json")


def scan(url: str):
    html = fetch_page_html(url)
    if not html:
        return None
    soup = BeautifulSoup(html, "lxml")
    for sel in _CHROME_SELECTORS:
        for el in soup.select(sel):
            el.decompose()
    return link_tools.page_links(soup, url)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url"); ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    with open(os.path.join(config.DATA_DIR, "02_content.json"), encoding="utf-8") as f:
        pages = [p["url"] for p in json.load(f) if p.get("url")]
    if args.url:
        t = args.url.rstrip("/")
        pages = [u for u in pages if urlparse(u).path.rstrip("/") == t]
    if args.limit:
        pages = pages[:args.limit]
    inv = {}
    if os.path.exists(OUT_JSON) and (args.url or args.limit):
        inv = json.load(open(OUT_JSON, encoding="utf-8"))
    failed = []
    for u in tqdm(pages, desc="Scanning", unit="pg"):
        links = scan(u)
        if links is None:
            failed.append(u)
            continue
        inv[u] = links
    os.makedirs(config.DATA_DIR, exist_ok=True)
    json.dump(inv, open(OUT_JSON, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    os.makedirs("output", exist_ok=True)
    kinds = ["page", "file", "external", "mail", "tel", "anchor", "other"]
    with open("output/07_link_inventory.csv", "w", encoding="utf-8", newline="") as f, \
         open("output/07_link_summary.csv", "w", encoding="utf-8", newline="") as g:
        w = csv.writer(f); s = csv.writer(g)
        w.writerow(["page", "order", "kind", "text", "href", "abs"])
        s.writerow(["page", "total"] + kinds)
        for u, links in inv.items():
            for i, l in enumerate(links, 1):
                w.writerow([u, i, l["kind"], l["text"], l["href"], l["abs"]])
            s.writerow([u, len(links)] + [sum(1 for l in links if l["kind"] == k) for k in kinds])
    tot = {k: sum(1 for ls in inv.values() for l in ls if l["kind"] == k) for k in kinds}
    log.info(f"{len(inv)} pages, {sum(tot.values())} links: {tot}; {len(failed)} fetch failures")
    for u in failed[:20]:
        log.warning(f"  failed: {u}")


if __name__ == "__main__":
    main()
