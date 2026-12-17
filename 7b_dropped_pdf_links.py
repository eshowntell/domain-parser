#!/usr/bin/env python3
"""
7b_dropped_pdf_links.py - which kept pages link to a PDF that is being dropped?

Read-only. Takes the PDFs marked Drop in ftj_pdf_decisions.csv and the pages marked keep
(ftj_keeper_list.csv, ftj_decisions.csv), and lists every link from a kept page's content to a dropped PDF.

The rewrite (6_rewrite_pages.py) already removes these links and keeps the link text
(config.LINK_STRIP_DROPPED_PDFS). This report is the checklist for that, and for pages that are
not rewritten (blogs, hand edits): paste the sentences into the dashboard's Text edits tab if the
words around the link also need changing ("download our brochure" with no brochure).

Writes output/07_dropped_pdf_links.csv  (page, link_text, pdf, remap_target_of_page)
Usage:  python 7b_dropped_pdf_links.py
"""
import csv, json, os, re
from urllib.parse import urlsplit, unquote

import config
import link_tools


def norm(u):
    p = urlsplit((u or "").strip())
    return (p.netloc.lower() + ((p.path or "/").rstrip("/") or "/")).lower()


def rows(name):
    p = config.prep_file(name)
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def main():
    keep = {norm(r["URL"]) for r in rows("ftj_keeper_list.csv") if r.get("URL")}
    keep |= {norm(r["URL"]) for r in rows("ftj_decisions.csv") if (r.get("Decision") or "").lower() == "keep"}
    new_path = {norm(r["old_url"]): r["new_path"] for r in config.read_remap(config.prep_file("ftj_remap_map.csv"))}
    pages = json.load(open(os.path.join(config.DATA_DIR, "02_content.json"), encoding="utf-8"))
    inv = {}
    ip = os.path.join(config.DATA_DIR, "07_link_inventory.json")
    if os.path.exists(ip):
        inv = {norm(k): v for k, v in json.load(open(ip, encoding="utf-8")).items()}

    out, seen = [], set()
    for p in pages:
        n = norm(p.get("url"))
        if n not in keep:
            continue
        for link in p.get("internal_links") or []:
            if not link_tools.is_dropped_pdf(link):
                continue
            text = next((l["text"] for l in inv.get(n, []) if l.get("abs", "").lower() == link.lower() and l.get("text")), "")
            key = (n, link)
            if key in seen:
                continue
            seen.add(key)
            out.append([p["url"], text, unquote(link.split("/")[-1]), new_path.get(n, "")])
    out.sort()
    os.makedirs(config.OUTPUT_DIR, exist_ok=True)
    dest = os.path.join(config.OUTPUT_DIR, "07_dropped_pdf_links.csv")
    with open(dest, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["page", "link_text", "dropped_pdf", "page_new_path"])
        w.writerows(out)
    pg = {r[0] for r in out}
    print(f"{len(out)} links to dropped PDFs on {len(pg)} kept pages -> {dest}")
    pdfs = {}
    for r in out:
        pdfs.setdefault(r[2], set()).add(r[0])
    for f, s in sorted(pdfs.items(), key=lambda x: -len(x[1]))[:10]:
        print(f"  {len(s):3d} pages  {f}")


if __name__ == "__main__":
    main()
