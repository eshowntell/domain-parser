"""
7_link_scan.py - find links that must change because pages moved or were dropped.

READ-ONLY: edits nothing on any site and rewrites no content. It builds the list
that the rewrite step will later apply automatically (and that the dev gets).

Inputs (project root, exported from the dashboard; override with flags):
  ftj_keeper_list.csv   Keep pages (column URL)                    --keepers
  ftj_decisions.csv     Keep / Dismiss per page (URL, Decision)    --decisions
  ftj_remap_map.csv     old_url -> new_path for any page           --remap
  data/02_content.json  each page's internal_links
  data/02_menus.json    menu items (URLs)

Rule for every link on a KEPT page (and every menu item):
  - old URL is in the remap list        -> auto-update to the new path   (action: update)
  - dismissed, no remap target          -> needs a decision / dev rework  (action: dead)
  - anything else                       -> skipped (fine, or not in the inventory)
A remap on a kept page (its adjusted slug) wins over a dismissed mark.

Outputs:
  output/07_link_updates.csv   every link to update: page, old target, new target
  output/07_link_dead.csv      links to dismissed pages with no target
  output/07_link_by_page.csv   one row per page that needs edits (the dev's list)
  data/07_link_fixes.json      {page_url: [{old, new}]} for the rewrite step

Usage:
  python 7_link_scan.py
  python 7_link_scan.py --remap path\\to\\ftj_remap_map.csv
"""
import argparse, csv, json, os, ast
from urllib.parse import urlsplit

import config


def norm(u):
    """host + path, lowercase, no scheme / fragment / trailing slash (query kept)."""
    u = (u or "").strip()
    if not u:
        return ""
    p = urlsplit(u)
    host = p.netloc.lower()
    path = (p.path or "/").rstrip("/") or "/"
    return host + path.lower() + (("?" + p.query) if p.query else "")


def norm_path_only(u):
    p = urlsplit((u or "").strip())
    return ((p.path or "/").rstrip("/") or "/").lower()


def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def as_list(v):
    if isinstance(v, list):
        return v
    try:
        x = ast.literal_eval(v) if isinstance(v, str) and v.strip() else []
        return x if isinstance(x, list) else []
    except Exception:
        return []


def main():
    ap = argparse.ArgumentParser()
    root = config.BASE_DIR
    ap.add_argument("--keepers", default=config.prep_file("ftj_keeper_list.csv"))
    ap.add_argument("--decisions", default=config.prep_file("ftj_decisions.csv"))
    ap.add_argument("--remap", default=config.prep_file("ftj_remap_map.csv"))
    a = ap.parse_args()

    remap_rows = config.read_remap(a.remap)
    if not remap_rows:
        print(f"No remap rows found in {a.remap}. Export 'full remap CSV' from the Remap Helper first.")
    keepers = {norm(r["URL"]): r["URL"] for r in read_csv(a.keepers) if r.get("URL")}
    decisions = read_csv(a.decisions)
    dismissed = {norm(r["URL"]) for r in decisions if (r.get("Decision") or "").lower().startswith("dis")}
    kept = set(keepers) | {norm(r["URL"]) for r in decisions if (r.get("Decision") or "").lower() == "keep"}
    if not kept:
        print("No keepers found (ftj_keeper_list.csv / ftj_decisions.csv). Nothing to scan.")
        return

    # old target -> new path (host-relative so it works on any host)
    remap = {}
    for r in remap_rows:
        old, new = r.get("old_url", ""), (r.get("new_path") or "").strip()
        if old and new:
            if not old.lower().startswith("http"):      # PDF source given as a path
                old = config.SITE_URL.rstrip("/") + "/" + old.lstrip("/")
            remap[norm(old)] = new
    dead_targets = dismissed - set(remap)       # dismissed pages that have no redirect target
    dead_targets -= kept

    pages = {norm(p["url"]): p for p in json.load(open(config.DATA_DIR + "/02_content.json", encoding="utf-8"))}
    menus = json.load(open(config.DATA_DIR + "/02_menus.json", encoding="utf-8")) if os.path.exists(config.DATA_DIR + "/02_menus.json") else []

    updates, dead, fixes = [], [], {}

    def check(page_url, where, link, text=""):
        n = norm(link)
        if n in remap:
            if remap[n].rstrip("/").lower() == norm_path_only(link):   # maps to itself
                return
            updates.append([page_url, where, text, link, remap[n]])
            fixes.setdefault(page_url, []).append({"old": link, "new": remap[n]})
        elif n in dead_targets:
            dead.append([page_url, where, text, link])

    for n in sorted(kept):
        p = pages.get(n)
        if not p:
            continue
        for link in as_list(p.get("internal_links")):
            check(p["url"], "page body", link)
    for m in menus:
        check("(menu) " + m.get("menu_name", ""), "menu", m.get("url", ""), m.get("label", ""))

    os.makedirs(config.OUTPUT_DIR, exist_ok=True)

    def w(name, header, rows):
        with open(os.path.join(config.OUTPUT_DIR, name), "w", encoding="utf-8-sig", newline="") as f:
            cw = csv.writer(f)
            cw.writerow(header)
            cw.writerows(rows)

    w("07_link_updates.csv", ["page", "where", "link_text", "old_target", "new_target"], updates)
    w("07_link_dead.csv", ["page", "where", "link_text", "dismissed_target"], dead)
    by_page = {}
    for pg, _, _, old, new in updates:
        by_page.setdefault(pg, {"update": 0, "dead": 0})["update"] += 1
    for pg, _, _, _ in dead:
        by_page.setdefault(pg, {"update": 0, "dead": 0})["dead"] += 1
    w("07_link_by_page.csv", ["page", "links_to_update", "dead_links"],
      [[pg, v["update"], v["dead"]] for pg, v in sorted(by_page.items())])
    with open(config.DATA_DIR + "/07_link_fixes.json", "w", encoding="utf-8") as f:
        json.dump(fixes, f, indent=1)

    print(f"Scanned {len([n for n in kept if n in pages])} kept pages + {len(menus)} menu items")
    print(f"  {len(updates)} links to update on {len(fixes)} pages  -> output/07_link_updates.csv")
    print(f"  {len(dead)} links to dismissed pages with no target -> output/07_link_dead.csv")
    print(f"  dev list by page -> output/07_link_by_page.csv")


if __name__ == "__main__":
    main()
