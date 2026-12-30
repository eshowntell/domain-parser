"""
8a_yoast_review.py - list the old SEO titles and descriptions of every kept page and post, with what would be carried
over under the 2026-12-23 rules. Read-only: nothing is written to either site.

    python 8a_yoast_review.py        # -> output/08_yoast_review.csv

Rules: copy the description, with price amounts replaced by "price information"; flag phone numbers and the dropped
community fee; copy an SEO title only if it was written by hand and the page title is unchanged.
"""
import csv
import os
import re
from concurrent.futures import ThreadPoolExecutor

import requests
from bs4 import BeautifulSoup

import config
import wp_paths

OLD = config.SITE_URL.rstrip("/")
REPORT = os.path.join(config.OUTPUT_DIR, "08_yoast_review.csv")
MONEY = re.compile(r"\$\s?\d[\d,]*(\.\d+)?(\s?(million|billion)\b|[kKmM]\b)?")
PHONE = re.compile(r"\(?\b\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b")
DEFAULT_SUFFIX = re.compile(r"\s*[-|–]\s*Franke Tobey Jones.*$", re.I)


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def rows_of(name):
    with open(config.prep_file(name), encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def kept():
    """(old path, new path) for every kept page and post."""
    out = {r["old_path"]: r["new_path"] or r["old_path"] for r in rows_of("ftj_navigation_map.csv")
           if r.get("kind") == "kept" and r.get("old_path")}
    for r in config.read_remap(config.prep_file("ftj_remap_map.csv")):
        if r["status"] == "kept" and r["old_path"].startswith("/blog/"):
            out[r["old_path"]] = r["new_path"] or "/community" + r["old_path"]
    return sorted(out.items(), key=lambda x: x[1])


def read(pair):
    old, new = pair
    try:
        r = requests.get(OLD + old.rstrip("/") + "/", timeout=120)
        r.raise_for_status()
    except requests.RequestException as e:
        return old, new, None, str(e)[:80]
    soup = BeautifulSoup(r.text, "lxml")
    meta = soup.find("meta", attrs={"name": "description"})
    h1 = soup.select_one("#main h1")
    return old, new, (soup.title.get_text().strip() if soup.title else "",
                      (meta.get("content") or "").strip() if meta else "",
                      h1.get_text(" ", strip=True) if h1 else ""), ""


def main():
    pages = {p.rstrip("/").lower(): i for p, i in wp_paths.index().items()}
    posts = {f"/community/blog/{i['slug']}": i for i in wp_paths.all_items("posts")}
    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(read, kept()))
    out = []
    for old, new, found, error in results:
        if found is None:
            out.append([old, new, "", "", "", "", "could not read the old page: " + error])
            continue
        title, description, heading = found
        item = pages.get(new.rstrip("/").lower()) or posts.get(new.rstrip("/").lower())
        new_heading = item["title"]["raw"] if item and not wp_paths.is_stub(item) else heading
        by_hand = bool(title) and norm(DEFAULT_SUFFIX.sub("", title)) != norm(heading)
        same = norm(new_heading) == norm(heading)
        carry_title = title if by_hand and same else ""
        carry_description = MONEY.sub("price information", description)
        notes = []
        if not description:
            notes.append("no description on the old page")
        if by_hand and not same:
            notes.append("hand-written title, but the page title changed")
        if MONEY.search(title + " " + description):
            notes.append("price amount")
        if PHONE.search(title + " " + description):
            notes.append("phone number")
        if re.search(r"community fee", title + " " + description, re.I):
            notes.append("community fee")
        out.append([old, new, title, carry_title, description, carry_description, "; ".join(notes)])
    with open(REPORT, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["old_path", "new_path", "old_title", "carry_title", "old_description", "carry_description", "notes"])
        w.writerows(out)
    count = lambda test: sum(1 for r in out if test(r))
    print(f"{len(out)} kept pages and posts -> {REPORT}")
    print(f"  descriptions to carry: {count(lambda r: r[5])}; titles to carry: {count(lambda r: r[3])}")
    for note in ("no description", "title changed", "price amount", "phone number", "community fee", "could not read"):
        print(f"  {note}: {count(lambda r: note in r[6])}")


if __name__ == "__main__":
    main()
