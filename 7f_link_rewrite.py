"""
7f_link_rewrite.py - point the links in built pages and posts at the planned addresses on the new site.

    python 7f_link_rewrite.py                       # dry run: what would change, what cannot be resolved
    python 7f_link_rewrite.py --apply --id 1128     # patch one page or post
    python 7f_link_rewrite.py --apply               # patch everything built

Only addresses change (href values, the same value in a block's "url" attribute, and image sources); no words, no
rebuild, no AI. Images and linked PDFs the media library lacks are copied over first.
STUB pages are left alone. Links are written site-relative ("/contact/request-info/") so they survive the domain swap.

The mappings are still changing, so every run reads the current exports, and data/07_link_ledger.json remembers the
old address behind each link written. Change a mapping, run again, and the link follows.

Outputs: output/07_link_rewrite.csv (one row per internal link), data/07_link_backup/<id>.html (content before the
first patch of that item).
"""
import argparse
import collections
import csv
import glob
import html
import importlib
import json
import os
import re
import subprocess
import sys
from urllib.parse import urljoin, urlsplit

import requests

import config
import link_tools
import wp_paths
from rewrite_utils import swap_alpha_images

WP = config.NEW_SITE_URL.rstrip("/") + "/wp-json/wp/v2"
AUTH = (config.NEW_WP_USERNAME, config.NEW_WP_APP_PASSWORD)
LEDGER = os.path.join(config.DATA_DIR, "07_link_ledger.json")
BACKUP = os.path.join(config.DATA_DIR, "07_link_backup")
REPORT = os.path.join(config.OUTPUT_DIR, "07_link_rewrite.csv")


def host_of(u):
    return urlsplit(u).netloc.lower().removeprefix("www.")


OLD_HOSTS = {host_of(u) for u in (config.SITE_URL, getattr(config, "OLD_SITE_PUBLIC_URL", ""),
                                  "https://franketobeyjones.com") if u}
NEW_HOST = host_of(config.NEW_SITE_URL)


def key(path):
    return (path or "").rstrip("/").lower() or "/"


def load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_maps():
    """(pages: {old path: planned path}, files: {old or planned path of a file: its new address})."""
    pages, files = {}, {}
    # later sources win: blog list, remap, navigation map, pages built from PDFs
    blog_list = os.path.join(config.OUTPUT_DIR, "07_blog_list.csv")
    if os.path.exists(blog_list):
        with open(blog_list, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                new = next((v for k, v in r.items() if "new" in k.lower() and "path" in k.lower()), "")
                old = next((v for k, v in r.items() if "old" in k.lower() or k.lower() == "url"), "")
                if old and new:
                    pages[key(urlsplit(old).path)] = wp_paths.clean(new)
    for r in config.read_remap(config.prep_file("ftj_remap_map.csv")):
        new = r["new_path"].strip()
        if r["old_url"].lower().startswith("http") and new:     # "dismissed" rows with a target count too
            pages[key(urlsplit(r["old_url"]).path)] = wp_paths.clean(new)
    for path, r in wp_paths.plan().items():
        pages[key(r["old_path"])] = "/" if path == "/home" else path
    for f in glob.glob(os.path.join(config.DATA_DIR, "06d_pdf_pages", "*.json")):
        d = load_json(f, {})
        if d.get("source_pdf_url") and d.get("target_path"):
            pages[key(urlsplit(d["source_pdf_url"]).path)] = wp_paths.clean(d["target_path"])
    for old, rec in load_json(os.path.join(config.DATA_DIR, "06d_pdf_files.json"), {}).items():
        files[key(urlsplit(old).path)] = files[key(rec["target_path"])] = urlsplit(rec["media_url"]).path
    for old, rec in load_json(config.MEDIA_MAP_FILE, {}).items():
        files.setdefault(key(urlsplit(old).path), urlsplit(rec["url"]).path)
    # old addresses no export knows about (broken or odd links), with the target a person chose
    for old, new in load_json(os.path.join(config.BASE_DIR, "review_fixes.json"), {}).get("link_aliases", {}).items():
        pages[key(old)] = wp_paths.clean(new)
    return pages, files


def drop_dismissed_posts(pages):
    """A dismissed blog post with no chosen target goes to the blog home, as in 7c_redirects.py."""
    def rows(name):
        p = config.prep_file(name)
        if not os.path.exists(p):
            return []
        with open(p, encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))
    kept = {key(urlsplit(r["URL"]).path) for r in rows("ftj_keeper_list.csv") if r.get("URL")}
    kept |= {key(urlsplit(r["URL"]).path) for r in rows("ftj_decisions.csv") if (r.get("Decision") or "").lower() == "keep"}
    index = wp_paths.clean(getattr(config, "REDIRECT_BLOG_INDEX", "") or "/community/blog")
    review = wp_paths.review_targets()                 # your choices win
    gone = set()
    for p in load_json(os.path.join(config.DATA_DIR, "02_content.json"), []):
        k = key(urlsplit(p["url"]).path)
        if "?" not in p["url"] and k not in kept and (p.get("type") == "post" or k.startswith("/blog/")):
            gone.add(k)
            if k in review:
                pages[k] = review[k]
            elif pages.get(k) in (None, "/community" + k):     # none chosen
                pages[k] = index
    # the old site also answers at short addresses that redirect to the post
    for alias, to in load_json(os.path.join(config.DATA_DIR, "03_redirect_cache.json"), {}).items():
        if key(to) in gone:
            pages.setdefault(key(alias), pages[key(to)])


def carry_pdf(href, files):
    """A PDF a built page links to that no earlier step brought over: copy it to the media library (never twice), and
    record it with the download-only PDFs so the redirect list covers its old address. True when it is now there."""
    path = urlsplit(urljoin(config.SITE_URL.rstrip("/") + "/", href)).path
    r = requests.get(config.SITE_URL.rstrip("/") + path, timeout=120)
    if not r.ok or not r.content.startswith(b"%PDF"):
        print(f"  could not fetch {path} (HTTP {r.status_code}); link left as it is")
        return False
    pdf = importlib.import_module("6d_pdf_pages")
    name = path.rsplit("/", 1)[-1]
    os.makedirs(os.path.join(config.DATA_DIR, "06d_pdfs"), exist_ok=True)
    local = os.path.join(config.DATA_DIR, "06d_pdfs", name)
    with open(local, "wb") as f:
        f.write(r.content)
    item = pdf.upload_file(local, os.path.splitext(name)[0].replace("-", " "), filename=name.lower())
    if not item:
        return False
    record = os.path.join(config.DATA_DIR, "06d_pdf_files.json")
    all_files = load_json(record, {})
    all_files[config.SITE_URL.rstrip("/") + path] = {"target_path": path, "media_url": item["url"], "media_id": item["id"]}
    with open(record, "w", encoding="utf-8") as f:
        json.dump(all_files, f, indent=2, ensure_ascii=False)
    files[key(path)] = urlsplit(item["url"]).path
    print(f"  copied to the media library: {name}")
    return True


def is_document(href):
    """A PDF on the old site that is staying (not marked Drop)."""
    u = urlsplit(urljoin(config.SITE_URL.rstrip("/") + "/", href))
    return (u.netloc.lower().removeprefix("www.") in OLD_HOSTS and u.path.lower().endswith(".pdf")
            and not link_tools.is_dropped_pdf(u.geturl()))


def carry_images(contents):
    """Images that built content still loads from the old site and the media library does not have: fetch and upload
    them with 6b_media_topup.py, which records them in the media map and never uploads the same file twice."""
    have = load_json(config.MEDIA_MAP_FILE, {})
    missing = sorted({u for c in contents for u in swap_alpha_images(c, have)[2]})
    if not missing:
        return
    listing = os.path.join(config.DATA_DIR, "07_alpha_images.txt")
    with open(listing, "w", encoding="utf-8") as f:
        f.write("\n".join(missing) + "\n")
    print(f"  {len(missing)} image(s) to bring into the media library")
    subprocess.run([sys.executable, os.path.join(config.BASE_DIR, "6b_media_topup.py"),
                    "--post", "--alpha-urls", listing], check=True)


def resolve(href, pages, files, planned):
    """(new href or None, status). status: page | file | ok (already right) | unresolved | skip (not an old-site link)."""
    h = href.strip()
    if not h or h.startswith("#") or h.lower().startswith(("mailto:", "tel:", "javascript:", "data:")):
        return None, "skip"
    u = urlsplit(urljoin(config.SITE_URL.rstrip("/") + "/", h))
    host = u.netloc.lower().removeprefix("www.")
    if host not in OLD_HOSTS and host != NEW_HOST:
        return None, "skip"
    k = key(u.path)
    if host == NEW_HOST and k.startswith(("/wp-content", "/wp-admin")):
        return None, "skip"
    tail = (f"?{u.query}" if u.query else "") + (f"#{u.fragment}" if u.fragment else "")
    if k in files:
        new = files[k] + tail
        return new, "file" if new != h else "ok"
    target = pages.get(k) or (k if k in planned else None)
    if target is None or target.endswith(".pdf"):
        return None, "unresolved"
    new = target.rstrip("/") + "/" + tail
    return new, "page" if new != h else "ok"


def swap(content, old, new):
    """Replace one address wherever it is a whole href or "url" value."""
    for o, n in ((old, new), (html.escape(old, quote=False), html.escape(new, quote=False))):
        content = content.replace(f'href="{o}"', f'href="{n}"')
        content = content.replace(f'"url":"{o}"', f'"url":"{n}"').replace(f'"href":"{o}"', f'"href":"{n}"')
    return content


def written_out(content, pages, files, planned):
    """Old-site addresses shown as words (not links): write the planned address on the live domain instead."""
    found = []

    def one(m):
        url = m.group(0).rstrip(".,;:!?)")
        new, _ = resolve(url, pages, files, planned)
        if new is None:
            return m.group(0)
        found.append(url)
        return config.SCHEMA_BASE_URL.rstrip("/") + new + m.group(0)[len(url):]

    # not after a quote or "=": those are attribute values, handled as links and images
    pattern = r"""(?<![="'])""" + re.escape(config.SITE_URL.rstrip("/")) + r"""[^\s<>"'\\]*"""
    return re.sub(pattern, one, content), len(found)


def main():
    ap = argparse.ArgumentParser(description="Point built content at the planned addresses")
    ap.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    ap.add_argument("--id", type=int, action="append", help="only this page/post ID (repeatable)")
    a = ap.parse_args()

    pages, files = load_maps()
    drop_dismissed_posts(pages)
    planned = {key("/" if p == "/home" else p) for p in wp_paths.plan()}
    on_site = {key("/" if p == "/home" else p): wp_paths.is_stub(v) for p, v in wp_paths.index().items()}
    posts = wp_paths.all_items("posts")
    on_site.update({f"/community/blog/{p['slug']}": wp_paths.is_stub(p) for p in posts})   # drafts have no permalink yet
    ledger = load_json(LEDGER, {})
    items = [("pages", p) for p in wp_paths.index().values()] + [("posts", p) for p in posts]

    if a.apply:
        carry_images([p["content"]["raw"] for _, p in items
                      if not wp_paths.is_stub(p) and (not a.id or p["id"] in a.id)])
        pages, files = load_maps()                  # the new uploads count for links to images too
        drop_dismissed_posts(pages)
    media = load_json(config.MEDIA_MAP_FILE, {})

    rows, changed, links_changed, images_changed, images_left = [], 0, 0, 0, set()
    for kind, item in sorted(items, key=lambda x: x[1]["id"]):
        pid = item["id"]
        if (a.id and pid not in a.id) or wp_paths.is_stub(item):
            continue
        content = item["content"]["raw"]
        known = ledger.get(str(pid), {})            # {address we wrote: old address it came from}
        swaps = {}
        for href in dict.fromkeys(html.unescape(x) for x in re.findall(r'href="([^"]*)"', content)):
            source = known.get(href, href)
            new, status = resolve(source, pages, files, planned)
            if status == "skip":
                continue
            if new is None and is_document(source):
                if a.apply and carry_pdf(source, files):
                    new, status = resolve(source, pages, files, planned)
                else:
                    status = "to copy"
            if new is None:
                arrives = ""
            else:
                if new != href:
                    swaps[href] = (new, source)
                path = key(urlsplit(new).path)
                arrives = ("media" if path.startswith("/wp-content") else
                           "missing" if path not in on_site else "stub" if on_site[path] else "built")
                status = "change" if new != href else "ok"
            rows.append([kind[:-1], pid, item["title"]["raw"], source, new or "", status, arrives])
        out = content
        for old, (new, _) in swaps.items():
            out = swap(out, old, new)
        out, pictures, unresolved = swap_alpha_images(out, media)
        images_left.update(unresolved)
        out, words = written_out(out, pages, files, planned)
        if words:
            print(f"  {kind[:-1]} {pid}: {words} written-out address(es)")
        if not swaps and not pictures and not words:
            continue
        changed += 1
        links_changed += len(swaps)
        images_changed += len(pictures)
        if not a.apply:
            continue
        os.makedirs(BACKUP, exist_ok=True)
        backup = os.path.join(BACKUP, f"{pid}.html")
        if not os.path.exists(backup):
            with open(backup, "w", encoding="utf-8", newline="") as f:
                f.write(content)
        r = requests.post(f"{WP}/{kind}/{pid}", json={"content": out}, auth=AUTH, timeout=90)
        r.raise_for_status()
        entry = ledger.setdefault(str(pid), {})
        for old, (new, source) in swaps.items():
            entry.pop(old, None)
            entry[new] = source
        with open(LEDGER, "w", encoding="utf-8") as f:          # saved per item, so a stopped run loses nothing
            json.dump(ledger, f, indent=1)
        print(f"  {kind[:-1]} {pid}: {len(swaps)} link(s), {len(pictures)} image(s) repointed")

    os.makedirs(config.OUTPUT_DIR, exist_ok=True)
    with open(REPORT, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["type", "id", "title", "old_link", "new_link", "status", "arrives_at"])
        w.writerows(rows)
    verb = "rewritten" if a.apply else "would change (dry run)"
    print(f"{links_changed} link(s) and {images_changed} image(s) on {changed} item(s) {verb}; "
          f"{len(rows)} internal links seen -> {REPORT}")
    if images_left:
        print(f"  {len(images_left)} image(s) still on the old site" + ("" if a.apply else " (--apply would copy them)")
              + ": " + ", ".join(sorted(u.rsplit("/", 1)[-1] for u in images_left)[:8]))
    print("  where they arrive:", dict(collections.Counter(r[6] for r in rows if r[6])))
    bad = collections.Counter(r[3] for r in rows if r[5] == "unresolved")
    copy = sorted({r[3] for r in rows if r[5] == "to copy"})
    if copy:
        print(f"  {len(copy)} PDF(s) --apply would copy to the media library: " + ", ".join(x.rsplit("/", 1)[-1] for x in copy))
    print(f"  {len(bad)} old address(es) with no mapping, left as they are:")
    for link, n in bad.most_common():
        print(f"    {n:3d}  {link}")


if __name__ == "__main__":
    main()
