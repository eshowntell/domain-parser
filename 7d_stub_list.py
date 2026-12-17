#!/usr/bin/env python3
"""
7d_stub_list.py - the stub pages and the stubbed parents (output/07_stub_pages.csv)

Reads the dashboard's navigation export (ftj_navigation_map.csv) plus the remap, and lists:
  stub page         a 'page needed' entry with no PDF behind it, or a placeholder in config.STUB_MESSAGES
                    ("coming soon" pages): somebody has to write it, or it ships with a short message
  stubbed parent    a folder in a new path that is neither a kept page nor a 'page needed' entry; the page
                    pipeline creates an empty draft page for it so the child pages have a parent
                    (a visitor opening it sees nothing useful: give it a real page or a redirect)
Usage: python 7d_stub_list.py
"""
import csv
import os

import config


def parent(p):
    parts = [x for x in p.split("/") if x]
    return "/" + "/".join(parts[:-1]) if len(parts) > 1 else ""


def main():
    nav = list(csv.DictReader(open(config.prep_file("ftj_navigation_map.csv"), encoding="utf-8-sig", newline="")))
    final, stubs = {}, []
    for r in nav:
        kind = (r.get("kind") or "").strip()
        if kind == "kept":
            final[(r.get("new_path") or r.get("old_path") or "").rstrip("/") or "/"] = r.get("title", "")
        elif kind == "page needed":
            p = (r.get("old_path") or "").rstrip("/")
            final[p] = r.get("title", "")
            if not (r.get("source_pdf") or "").strip() or p in config.STUB_MESSAGES:
                stubs.append((p, r.get("title", ""), config.STUB_MESSAGES.get(p, "")))
    for p in config.STUB_MESSAGES:                     # a placeholder not yet in the export
        if p not in final:
            final[p] = "(placeholder)"
            stubs.append((p, "(placeholder)", config.STUB_MESSAGES[p]))
    kids = {}
    for p in final:
        par = parent(p)
        while par:
            kids.setdefault(par, set()).add(p)
            par = parent(par)
    parents = sorted(p for p in kids if p not in final and p != "/")
    out = os.path.join(config.OUTPUT_DIR if hasattr(config, "OUTPUT_DIR") else "output", "07_stub_pages.csv")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["kind", "path", "title", "message / pages below it"])
        for p, t, m in sorted(stubs):
            w.writerow(["stub page" + (" (coming soon)" if m else " (to be written)"), p, t, m])
        for p in parents:
            sub = sorted(kids[p])
            w.writerow(["stubbed parent", p, "", f"{len(sub)} page(s) below it, e.g. " + ", ".join(sub[:3])])
    print(f"{len(stubs)} stub pages, {len(parents)} stubbed parents -> {out}")
    for p, t, m in sorted(stubs):
        print(f"  stub    {p:55} {t[:40]}" + ("   [coming soon]" if m else ""))
    for p in parents:
        print(f"  parent  {p:55} {len(kids[p])} below")


if __name__ == "__main__":
    main()
