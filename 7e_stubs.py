"""
7e_stubs.py - a STUB draft at every planned address, and existing drafts moved to theirs.

    python 7e_stubs.py            # say what would happen
    python 7e_stubs.py --apply    # do it

Existing drafts are only moved (parent and slug), never rewritten. Pages come from the navigation map, blog posts
from output/07_blog_list.csv. Download-only PDFs get no page; the floor-plans parent page links to them.
"""
import argparse
import csv
import glob
import json
import os
import re

import requests

import config
import wp_paths

AUTH = (config.NEW_WP_USERNAME, config.NEW_WP_APP_PASSWORD)
WP = config.NEW_SITE_URL.rstrip("/") + "/wp-json/wp/v2"
FLOOR = "/living-options/floor-plans"


def post(url, body):
    r = requests.post(url, json=body, auth=AUTH, timeout=90)
    r.raise_for_status()
    return r.json()


def records():
    """{post_id: planned path} for the pages already built by the pipeline."""
    out = {1297: "/community/blog"}
    for f in glob.glob(os.path.join(config.DATA_DIR, "06_pages", "*.json")) + \
             glob.glob(os.path.join(config.DATA_DIR, "06d_pdf_pages", "*.json")):
        if f.endswith(".prev.json"):
            continue
        with open(f, encoding="utf-8") as h:
            d = json.load(h)
        if d.get("post_id"):
            out[int(d["post_id"])] = wp_paths.planned_for(d.get("url", ""), d.get("target_path", ""))
    return out


def move(apply):
    by_id = {p["id"]: (path, p) for path, p in wp_paths.index().items()}
    todo = sorted(((path, pid) for pid, path in records().items() if pid in by_id and by_id[pid][0] != path),
                  key=lambda x: x[0].count("/"))
    for path, pid in todo:
        print(f"  move {pid}: {by_id[pid][0]} -> {path}")
        if not apply:
            continue
        there = wp_paths.find(path)
        if there and there["id"] != pid:
            print(f"    SKIPPED: page {there['id']} is already at {path}")
            continue
        parts = path.strip("/").split("/")
        parent = wp_paths.ensure("/".join(parts[:-1])) if len(parts) > 1 else 0
        post(f"{WP}/pages/{pid}", {"parent": parent, "slug": parts[-1]})
        wp_paths.index(refresh=True)
    return len(todo)


def page_stubs(apply):
    plan = wp_paths.plan()
    made = 0
    for path in sorted(plan, key=lambda p: (p.count("/"), plan[p]["order"])):
        if path.startswith("/community/blog/") and plan[path]["old_path"].startswith("/blog/"):
            continue                                   # a blog post, not a page
        there = wp_paths.find(path)
        if there:
            text = re.sub(r"<!--.*?-->|<[^>]+>", " ", there["content"]["raw"]).strip()
            if len(text.split()) < 10 and not wp_paths.is_stub(there) and path != "/community/blog":
                print(f"  empty parent {there['id']} {path}: marked STUB")
                if apply:
                    post(f"{WP}/pages/{there['id']}", {"title": "STUB: " + (plan[path]["title"] or there["title"]["raw"])})
            if apply:
                post(f"{WP}/pages/{there['id']}", {"menu_order": plan[path]["order"]})
            continue
        made += 1
        if apply:
            wp_paths.ensure(path)
    return made


def post_stubs(apply):
    rw = __import__("6_rewrite")
    have = {p["slug"]: p for p in wp_paths.all_items("posts")}
    with open(os.path.join(config.OUTPUT_DIR, "07_blog_list.csv"), encoding="utf-8-sig", newline="") as h:
        rows = list(csv.DictReader(h))
    made = 0
    for r in rows:
        cat_col = next(k for k in r if k.lower().startswith("category"))
        path_col = next(k for k in r if "new" in k.lower() and "path" in k.lower())
        slug = r[path_col].strip().rstrip("/").split("/")[-1]
        if not slug or slug in have:
            continue
        made += 1
        if apply:
            body = {"title": "STUB: " + r.get("title", slug), "slug": slug, "status": "draft",
                    "content": "<!-- wp:paragraph --><p>Stub: this post has not been built yet.</p><!-- /wp:paragraph -->"}
            if r[cat_col].strip():
                body["categories"] = [rw.wp_category_id(r[cat_col].strip())]
            post(f"{WP}/posts", body)
    return made


def floor_parent(apply):
    """The floor-plans page: links to the download-only PDFs."""
    f = os.path.join(config.DATA_DIR, "06d_pdf_files.json")
    if not os.path.exists(f):
        return 0
    with open(f, encoding="utf-8") as h:
        files = [v for v in json.load(h).values() if v["target_path"].startswith(FLOOR + "/")]
    names = {p: r["title"] for p, r in wp_paths.plan().items()}
    nav = config.prep_file("ftj_navigation_map.csv")
    with open(nav, encoding="utf-8-sig", newline="") as h:
        names.update({r["old_path"]: r["title"] for r in csv.DictReader(h) if r["old_path"].startswith(FLOOR + "/")})
    items = "".join(
        f'<!-- wp:list-item --><li><a href="{v["media_url"]}">{names.get(v["target_path"], v["target_path"])} (PDF)</a></li>'
        f'<!-- /wp:list-item -->' for v in sorted(files, key=lambda v: v["target_path"]))
    if apply and files:
        content = f'<!-- wp:list --><ul class="wp-block-list">{items}</ul><!-- /wp:list -->'
        there = wp_paths.find(FLOOR)
        if not there or wp_paths.is_stub(there):
            wp_paths.save_page(FLOOR, {"title": "Floor Plans", "content": content, "status": "draft"})
    return len(files)


def main():
    ap = argparse.ArgumentParser(description="STUB pages at every planned address")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    print(f"moved drafts: {move(a.apply)}")
    print(f"floor-plan links on {FLOOR}: {floor_parent(a.apply)}")
    print(f"page stubs: {page_stubs(a.apply)}")
    print(f"blog post stubs: {post_stubs(a.apply)}")
    if not a.apply:
        print("Nothing changed. Run with --apply.")


if __name__ == "__main__":
    main()
