"""
Planned addresses on the new site, and the WordPress pages/posts that sit at them.

The navigation map export (ftj_navigation_map.csv) says where every page lives. 7e_stubs.py creates a "STUB: ..."
draft at each address; the pipeline stages call save_page() so they fill that draft in place instead of creating a
second page. A page whose title does not start with STUB has real content (maybe hand edits) and is only
overwritten when the caller asks for it.
"""
import csv
import os
from urllib.parse import urlsplit

import requests

import config

STUB = "STUB"
_AUTH = (config.NEW_WP_USERNAME, config.NEW_WP_APP_PASSWORD)
_WP = config.NEW_SITE_URL.rstrip("/") + "/wp-json/wp/v2"
_index = None          # {path: page}
_plan = None


def clean(p: str) -> str:
    return "/" + "/".join(x for x in (p or "").split("/") if x).lower()


def plan() -> dict:
    """{planned path: {title, old_path, kind, order}} from the navigation map; download-only PDFs left out."""
    global _plan
    if _plan is None:
        _plan = {}
        f = config.prep_file("ftj_navigation_map.csv")
        if os.path.exists(f):
            with open(f, encoding="utf-8-sig", newline="") as h:
                for r in csv.DictReader(h):
                    path = clean(r.get("new_path") or r.get("old_path"))
                    if path.endswith(".pdf"):
                        continue
                    _plan["/home" if path == "/" else path] = {
                        "title": (r.get("title") or "").strip(), "old_path": clean(r.get("old_path")),
                        "kind": r.get("kind", ""), "order": int(r.get("order") or 0)}
    return _plan


def planned_for(url_or_path: str, target_path: str = "") -> str:
    """Where the page built from this old address lives on the new site."""
    if target_path:
        return clean(target_path)
    old = clean(urlsplit(url_or_path or "").path)
    for path, r in plan().items():
        if r["old_path"] == old:
            return path
    return old


def review_targets() -> dict:
    """{old path of a dismissed blog post: where it goes}, from your marked-up copy of the review list
    (output/07_dismissed_blog_review_marked.csv). your_choice wins over suggestion; "target" only counts for
    "existing". A "combine" post goes to the blog home until its combined article exists."""
    f = os.path.join(config.OUTPUT_DIR, "07_dismissed_blog_review_marked.csv")
    if not os.path.exists(f):
        return {}
    try:
        with open(f, encoding="utf-8-sig", newline="") as h:
            rows = list(csv.DictReader(h))
    except UnicodeDecodeError:                                   # saved from Excel as plain CSV
        with open(f, encoding="cp1252", newline="") as h:
            rows = list(csv.DictReader(h))
    home = clean(getattr(config, "REDIRECT_BLOG_INDEX", "") or "/community/blog")
    there = set(plan()) | {home}
    blog_list = os.path.join(config.OUTPUT_DIR, "07_blog_list.csv")
    if os.path.exists(blog_list):
        with open(blog_list, encoding="utf-8-sig", newline="") as h:
            there |= {clean(r["new_path"]) for r in csv.DictReader(h) if r.get("new_path")}
    out, bad = {}, {}
    for r in rows:
        choice = (r.get("your_choice") or r.get("suggestion") or "").strip().lower()
        if choice not in ("home", "existing", "combine"):
            bad.setdefault(f"unknown choice '{choice}'", []).append(r["old_url"])
        target = home
        if choice == "existing":
            wanted = clean(urlsplit((r.get("target") or "").strip()).path)
            if wanted in there and wanted != "/":
                target = wanted
            else:
                bad.setdefault(f"target '{wanted}' is not on the new site", []).append(r["old_url"])
        out[clean(urlsplit(r["old_url"]).path)] = target
    for why, urls in bad.items():
        print(f"  REVIEW LIST: {why} -> blog home for {len(urls)} post(s), e.g. {urls[0]}")
    return out


def all_items(kind: str = "pages") -> list:
    out, page = [], 1
    while True:
        r = requests.get(f"{_WP}/{kind}", auth=_AUTH, timeout=90,
                         params={"status": "any", "per_page": 100, "page": page, "context": "edit"})
        if not r.ok:
            if page == 1:
                r.raise_for_status()
            break
        out += r.json()
        if page >= int(r.headers.get("X-WP-TotalPages", 1)):
            break
        page += 1
    return out


def index(refresh: bool = False) -> dict:
    """{path: page}, the path built from each page's slug and its parents' slugs."""
    global _index
    if _index is None or refresh:
        pages = {p["id"]: p for p in all_items("pages")}

        def path_of(p):
            parts, seen = [], set()
            while p and p["id"] not in seen:
                seen.add(p["id"])
                parts.append(p["slug"])
                p = pages.get(p["parent"])
            return clean("/".join(reversed(parts)))

        _index = {}
        for p in sorted(pages.values(), key=lambda x: x["id"]):
            _index.setdefault(path_of(p), p)
    return _index


def find(path: str):
    return index().get(clean(path))


def is_stub(item: dict) -> bool:
    return (item.get("title", {}).get("raw") or "").startswith(STUB)


def _remember(path: str, item: dict):
    index()[clean(path)] = item


def ensure(path: str) -> int:
    """ID of the page at this path, creating STUB pages for it and any missing parents."""
    path = clean(path)
    if path == "/":
        return 0
    found = find(path)
    if found:
        return found["id"]
    parts = path.strip("/").split("/")
    parent = ensure("/".join(parts[:-1])) if len(parts) > 1 else 0
    info = plan().get(path, {})
    title = info.get("title") or parts[-1].replace("-", " ").title()
    payload = {"title": f"{STUB}: {title}", "slug": parts[-1], "parent": parent, "status": "draft",
               "menu_order": info.get("order", 0),
               "content": "<!-- wp:paragraph --><p>Stub: this page has not been built yet.</p><!-- /wp:paragraph -->"}
    r = requests.post(f"{_WP}/pages?context=edit", json=payload, auth=_AUTH, timeout=60)
    r.raise_for_status()
    _remember(path, r.json())
    return r.json()["id"]


def save_page(path: str, payload: dict, overwrite: bool = False) -> tuple:
    """
    Create or fill the page at a planned path. Returns (post_id, "created" | "filled" | "updated" | "kept").
    "kept" = a built page is already there and overwrite was not asked for; nothing is written.
    """
    path = clean(path)
    existing = find(path)
    if existing and not is_stub(existing) and not overwrite:
        return existing["id"], "kept"
    parts = path.strip("/").split("/")
    body = dict(payload, slug=parts[-1], parent=ensure("/".join(parts[:-1])) if len(parts) > 1 else 0)
    url = f"{_WP}/pages" + (f"/{existing['id']}" if existing else "")
    r = requests.post(url + "?context=edit", json=body, auth=_AUTH, timeout=90)
    r.raise_for_status()
    _remember(path, r.json())
    how = "created" if not existing else "filled" if is_stub(existing) else "updated"
    return r.json()["id"], how
