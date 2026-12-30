"""
8a_yoast_review.py - the one list of SEO titles and descriptions to check (output/08_yoast.csv). Writes to neither site.

    python 8a_yoast_review.py        # read the old pages again and rebuild the list

Columns: old_title / old_description are the old page's; title / description are what 8c_yoast_write.py will write, and
are yours to edit (a blank title is fine: Yoast then builds one from the page name). Your edits are kept on every re-run
(review_file.py). Descriptions: the old one if it fits config.META_DESCRIPTION_MAX, else the draft from 8b.
"""
import csv
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor

import requests
from bs4 import BeautifulSoup

import config
import review_file
import wp_paths

OLD = config.SITE_URL.rstrip("/")
NAME, KEY, EDITABLE = "08_yoast", "address", ("title", "description")
CACHE = os.path.join(config.DATA_DIR, "08_yoast_old.json")          # what the old pages said
DRAFTS = os.path.join(config.DATA_DIR, "08_yoast_drafts.json")      # what 8b drafted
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


def load(path, default):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def crawl():
    pages = {p.rstrip("/").lower(): i for p, i in wp_paths.index().items()}
    posts = {f"/community/blog/{i['slug']}": i for i in wp_paths.all_items("posts")}
    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(read, kept()))
    out = []
    for old, new, found, error in results:
        title, description, heading = found or ("", "", "")
        item = pages.get(new.rstrip("/").lower()) or posts.get(new.rstrip("/").lower())
        new_heading = item["title"]["raw"] if item and not wp_paths.is_stub(item) else heading
        by_hand = bool(title) and norm(DEFAULT_SUFFIX.sub("", title)) != norm(heading)
        same = norm(new_heading) == norm(heading)
        notes = []
        if error:
            notes.append("could not read the old page: " + error)
        if by_hand and not same:
            notes.append("hand-written title, but the page title changed")
        if PHONE.search(title + " " + description):
            notes.append("phone number")
        if re.search(r"community fee", title + " " + description, re.I):
            notes.append("community fee")
        out.append({"address": new, "built": bool(item) and not wp_paths.is_stub(item), "old_title": title,
                    "title": title if by_hand and same else "", "old_description": description, "notes": notes})
    with open(CACHE, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1, ensure_ascii=False)
    return out


def write_list():
    """Old values + drafts + your edits -> the CSV. Returns its rows."""
    drafts, limit = load(DRAFTS, {}), config.META_DESCRIPTION_MAX
    rows = []
    for r in load(CACHE, []):
        old = MONEY.sub("price information", r["old_description"])
        draft, notes = drafts.get(r["address"]), list(r["notes"])
        if old and len(old) <= limit:
            description, source = old, "old page"
        elif draft and not draft["check"]:
            description, source = draft["text"], draft["source"]
        else:
            description, source = "", "old one too long, not yet rewritten" if old else "not yet drafted"
            if draft:
                notes.append(f"draft rejected ({draft['check']}): {draft['text']}")
        rows.append({"address": r["address"], "built": "yes" if r["built"] else "not yet", "title": r["title"],
                     "description": description, "from": source, "old_title": r["old_title"],
                     "old_description": r["old_description"], "notes": "; ".join(notes)})
    return review_file.save(NAME, rows, KEY, EDITABLE)


def main():
    crawl()
    rows = write_list()
    count = lambda test: sum(1 for r in rows if test(r))
    print(f"{len(rows)} kept pages and posts -> {review_file.path_of(NAME)}")
    print(f"  with a title: {count(lambda r: r['title'])}; with a description: {count(lambda r: r['description'])}")
    print(f"  built but no description yet: {count(lambda r: r['built'] == 'yes' and not r['description'])}")


if __name__ == "__main__":
    main()
