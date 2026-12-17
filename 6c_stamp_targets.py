"""
6c_stamp_targets.py - turn the dashboard's remap export into a target-path lookup.

ADDITIVE: reads ftj_remap_map.csv, writes data/06c_target_paths.json, and (only with
--stamp-decisions) adds a `target_path` field to records in data/06c_decisions_pages.json.
It changes nothing else, and no other script reads its output yet.

Why: the dashboard's "New path" box holds, for a kept page, where it will be BUILT
(the new slug + parents), and for a dismissed page, where its old URL should REDIRECT.
The later steps currently derive both from the old URL's last segment. This file is the
one place they can read the intended path from.

Input:   ftj_remap_map.csv      (dashboard: Remap Helper -> Export full remap CSV)
Output:  data/06c_target_paths.json
         {"build":    {old_url: "/new/path"},     kept pages: publish here
          "redirect": {old_url: "/new/path"},     dismissed / undecided: redirect here
          "pdf":      {pdf_url: "/new/path"}}     page built from a PDF

Checks reported (nothing blocks):
  - two pages that would be built at the same path
  - a build path whose parent is not itself a build target / kept page / existing decision
  - a redirect whose target is not a page we will build

Usage:
  python 6c_stamp_targets.py                       # write lookup + report
  python 6c_stamp_targets.py --stamp-decisions     # also stamp 06c_decisions_pages.json (backs it up first)
  python 6c_stamp_targets.py --remap path\\to\\ftj_remap_map.csv
"""
import argparse, csv, json, os, re, shutil, datetime
from urllib.parse import urlsplit

import config

LOOKUP = os.path.join(config.DATA_DIR, "06c_target_paths.json")
DECISIONS = os.path.join(config.DATA_DIR, "06c_decisions_pages.json")


def norm_url(u):
    p = urlsplit((u or "").strip())
    return p.netloc.lower() + ((p.path or "/").rstrip("/") or "/").lower()


def norm_path(p):
    p = (p or "").strip().lower()
    if not p:
        return ""
    if not p.startswith("/"):
        p = "/" + p
    p = re.sub(r"/{2,}", "/", p)                 # '/a//b' -> '/a/b'
    p = re.sub(r"\.pdf$", "", p)                 # a built page never ends in .pdf
    return p.rstrip("/") or "/"


def path_of(u):
    return ((urlsplit(u).path or "/").rstrip("/") or "/").lower()


def parent_of(p):
    parts = [x for x in p.split("/") if x]
    return "/" + "/".join(parts[:-1]) if len(parts) > 1 else ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--remap", default=config.prep_file("ftj_remap_map.csv"))
    ap.add_argument("--stamp-decisions", action="store_true")
    a = ap.parse_args()

    if not os.path.exists(a.remap):
        print(f"Not found: {a.remap}\nExport 'full remap CSV' from the dashboard's Remap Helper first.")
        return
    rows = config.read_remap(a.remap)

    build, redirect, pdf = {}, {}, {}
    for r in rows:
        old, new, status = (r.get("old_url") or "").strip(), norm_path(r.get("new_path")), (r.get("status") or "").lower()
        if not old or not new:
            continue
        if status == "pdf source":
            pdf[old] = new
        elif status == "kept":
            if new != path_of(old):                      # unchanged path = nothing to say
                build[old] = new
        else:                                            # dismissed / undecided
            redirect[old] = new

    # decisions file (if it exists yet)
    records, container = [], None
    if os.path.exists(DECISIONS):
        data = json.load(open(DECISIONS, encoding="utf-8"))
        container = data
        records = data.get("pages", data) if isinstance(data, dict) else data
    decided_paths = {path_of(r["url"]) for r in records if r.get("url")}

    # ---- checks ----
    issues = []
    by_target = {}
    for old, new in build.items():
        by_target.setdefault(new, []).append(old)
    for new, olds in by_target.items():
        if len(olds) > 1:
            issues.append(f"two pages would be built at {new}: " + ", ".join(olds))
    nav_paths = set()                                  # the dashboard's navigation export: every kept page's final path + the 'page needed' entries
    navf = config.prep_file("ftj_navigation_map.csv")
    if os.path.exists(navf):
        import csv as _csv
        for nr in _csv.DictReader(open(navf, encoding="utf-8-sig", newline="")):
            k = (nr.get("kind") or "").strip()
            pth = (nr.get("new_path") or nr.get("old_path") or "") if k == "kept" else (nr.get("old_path") or "") if k == "page needed" else ""
            if pth:
                nav_paths.add(norm_path(pth))
    known = set(build.values()) | decided_paths | nav_paths
    known |= {path_of(u) for u in build}               # a moved page's old path no longer exists, but harmless here
    for new in sorted(set(build.values())):
        par = parent_of(new)
        if par and par not in known and par not in set(pdf.values()):
            issues.append(f"{new}: parent {par} is not a kept page or build target (needs a 'page needed' entry or will be a stub)")
    for old, new in redirect.items():
        if new not in set(build.values()) and new not in decided_paths and new not in nav_paths:
            issues.append(f"redirect {old} -> {new}: target is not a page we will build")

    os.makedirs(config.DATA_DIR, exist_ok=True)
    with open(LOOKUP, "w", encoding="utf-8") as f:
        json.dump({"build": build, "redirect": redirect, "pdf": pdf}, f, indent=1)
    print(f"Wrote {LOOKUP}")
    print(f"  {len(build)} pages to build at a new path, {len(redirect)} redirects, {len(pdf)} PDF sources")
    for i in issues:
        print("  CHECK:", i)
    if not issues:
        print("  No checks raised.")

    if a.stamp_decisions:
        if not records:
            print(f"  --stamp-decisions: {DECISIONS} not found or empty; nothing stamped.")
            return
        bak = DECISIONS + ".bak-" + datetime.date.today().isoformat()
        if not os.path.exists(bak):
            shutil.copy(DECISIONS, bak)
        by_norm = {norm_url(o): p for o, p in build.items()}
        n = 0
        for rec in records:
            tp = by_norm.get(norm_url(rec.get("url", "")))
            if tp:
                rec["target_path"] = tp
                n += 1
            else:
                rec.pop("target_path", None)
        with open(DECISIONS, "w", encoding="utf-8") as f:
            json.dump(container, f, indent=1, ensure_ascii=False)
        print(f"  Stamped target_path on {n} of {len(records)} decision records (backup: {os.path.basename(bak)})")
        unmatched = len(build) - n
        if unmatched:
            print(f"  {unmatched} build remaps matched no decision record (page not in decisions file).")


if __name__ == "__main__":
    main()
