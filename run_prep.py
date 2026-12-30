"""
run_prep.py - before the full run: put the built pages and posts back to STUBs, in place.

Clone the site in Local first; the clone is the archive (hand work included).

    python run_prep.py                      # dry run: what would be reset
    python run_prep.py --apply --cloned     # reset   (--cloned = "I have made the clone")

Reset: draft pages at planned addresses and draft posts in output/07_blog_list.csv. Each keeps its ID, address and
place in the tree; its title, content, featured image and Yoast title/description are cleared. Published pages and
drafts outside the plan are listed and left alone.
The local records that would make a run skip reset items are moved aside. Media, mappings, price edits, the Yoast
list and your edits are kept. Everything changed or moved is saved in data/run_prep/<time>/.
"""
import argparse
import csv
import json
import os
import shutil
import time

import requests

import config
import wp_paths

AUTH = (config.NEW_WP_USERNAME, config.NEW_WP_APP_PASSWORD)
WP = config.NEW_SITE_URL.rstrip("/") + "/wp-json/wp/v2"
BLOG_INDEX = "/community/blog"                                     # the post listing: not built by the pipeline
RECORDS = ["06_rewrite", "06_pages", "06d_pdf_pages", "06c_consumed.json", "07_link_ledger.json", "07g_timeline.json",
           "08_yoast_written.json"]


def blog_slugs():
    with open(os.path.join(config.OUTPUT_DIR, "07_blog_list.csv"), encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    col = next(k for k in rows[0] if "new" in k.lower() and "path" in k.lower())
    return {r[col].strip().rstrip("/").split("/")[-1] for r in rows if r[col].strip()}


def sort_out():
    """(to reset, left alone): lists of (kind, address, item)."""
    plan = wp_paths.plan()
    reset, left = [], []
    for path, item in sorted(wp_paths.index().items()):
        if wp_paths.is_stub(item) or path == BLOG_INDEX:
            continue
        (reset if path in plan and item["status"] == "draft" else left).append(("pages", path, item))
    slugs = blog_slugs()
    for item in wp_paths.all_items("posts"):
        if wp_paths.is_stub(item):
            continue
        entry = ("posts", f"{BLOG_INDEX}/{item['slug']}", item)
        (reset if item["slug"] in slugs and item["status"] == "draft" else left).append(entry)
    return reset, left


def stub_body(kind, path, item):
    title = wp_paths.plan().get(path, {}).get("title") if kind == "pages" else ""
    return {"title": f"{wp_paths.STUB}: {title or item['title']['raw']}", "featured_media": 0,
            "content": f"<!-- wp:paragraph --><p>Stub: this {kind[:-1]} has not been built yet.</p><!-- /wp:paragraph -->",
            "meta": {"_yoast_wpseo_title": "", "_yoast_wpseo_metadesc": ""}}


def main():
    ap = argparse.ArgumentParser(description="Put built pages and posts back to STUBs")
    ap.add_argument("--apply", action="store_true", help="do it (default: dry run)")
    ap.add_argument("--cloned", action="store_true", help="confirm the site has been cloned in Local")
    a = ap.parse_args()
    reset, left = sort_out()
    for label, group in (("reset", reset), ("LEFT ALONE", left)):
        for kind, path, item in group:
            print(f"  {label}: {kind[:-1]} {item['id']} {path} ({item['status']})")
    records = [r for r in RECORDS if os.path.exists(os.path.join(config.DATA_DIR, r))]
    print(f"{len(reset)} to reset, {len(left)} left alone; records to move aside: {', '.join(records) or 'none'}")
    if not a.apply:
        print("Dry run, nothing changed. After cloning the site: --apply --cloned")
        return
    if not a.cloned:
        raise SystemExit("Clone the site in Local first, then add --cloned.")

    backup = os.path.join(config.DATA_DIR, "run_prep", time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(backup)
    for kind, path, item in reset:                                 # save everything before the first change
        r = requests.get(f"{WP}/{kind}/{item['id']}", params={"context": "edit"}, auth=AUTH, timeout=120)
        r.raise_for_status()
        with open(os.path.join(backup, f"{kind}-{item['id']}.json"), "w", encoding="utf-8") as f:
            json.dump(r.json(), f, ensure_ascii=False)
    for n, (kind, path, item) in enumerate(reset, 1):
        requests.post(f"{WP}/{kind}/{item['id']}", json=stub_body(kind, path, item), auth=AUTH,
                      timeout=120).raise_for_status()
        print(f"  [{n}/{len(reset)}] {path}")
    for r in records:
        shutil.move(os.path.join(config.DATA_DIR, r), os.path.join(backup, r))
    print(f"Done. Saved in {backup}. Next: python run.py content")


if __name__ == "__main__":
    main()
