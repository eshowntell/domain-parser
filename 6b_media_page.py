#!/usr/bin/env python3
"""
6b_media_page.py  --  Media for ONE page, discovered from the page's own HTML.

Why: the keeper-list route (6b_media.py) works from the extract's image list, which misses gallery plugins
(e.g. the 44-photo NextGen gallery on the Lillian Pratt page, kept in the old multisite folder
wp-content/blogs.dir/315/files/...) and needs the keeper / image CSV exports. This reads the page itself.

What it does:
  1. Loads the page from SITE_URL (alpha) and lists its images: the content images (the featured image is
     skipped) and every gallery photo's full-size URL.
  2. Picks a batch (--gallery N photos spread evenly through the gallery, plus the page's content images).
  3. Downloads them to --download-dir (default ~/Downloads/ftj-media-test), mirroring the URL path. If the alpha
     mirror does not have a file it falls back to the live site.
  4. Saves each image's EXISTING alt text / gallery caption to config.MEDIA_OG_ALTS (the alt-text gate in
     phoso_bridge --reconcile uses it) and builds Map 1 (the original-URL manifest) for the download folder.

    python 6b_media_page.py --url /living-options/assisted-living/lillian-pratt-al --gallery 6
Then run Phoso on --download-dir with its output set to phoso_output_test, and:
    python phoso_bridge.py --reconcile --phoso-dir phoso_output_test
"""

import argparse
import importlib
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config
from utils import setup_logging

log = setup_logging("6b_media_page")
UA = {"User-Agent": "Mozilla/5.0 (compatible; ftj-migration/1.0)"}
LIVE = config.OLD_SITE_PUBLIC_URL.rstrip("/")
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif")


def clean(u: str) -> str:
    return (u or "").split("?")[0].strip()


def discover(page_url: str) -> tuple[list[dict], list[dict]]:
    """Returns (content_images, gallery_images): dicts {url, alt}."""
    html = None
    for attempt in range(6):                      # a 429 / 5xx page must not be read as "this page has no images"
        r = requests.get(page_url, timeout=30, headers=UA)
        if r.status_code == 200:
            html = r.text
            break
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(min(60, 5 * 2 ** attempt))
            continue
        r.raise_for_status()
    if html is None:
        raise RuntimeError(f"HTTP {r.status_code} after retries")
    soup = BeautifulSoup(html, "html.parser")
    art = soup.find("article") or soup.find("main") or soup
    content, gallery, seen = [], [], set()

    for a in art.select("a[data-src][data-image-name], a.nextgen_pro_lightbox"):
        u = clean(a.get("data-src"))
        if u and u not in seen and u.lower().endswith(IMG_EXT):
            seen.add(u)
            gallery.append({"url": u, "alt": (a.get("data-description") or a.get("data-title") or "").strip()})

    for img in art.find_all("img"):
        if img.find_parent(id="feat-img") or img.find_parent(class_="nextgen_pro_thumbnail_grid"):
            continue                                       # featured image / gallery thumbnails
        u = clean(img.get("src"))
        if u and u not in seen and u.lower().endswith(IMG_EXT):
            seen.add(u)
            content.append({"url": u, "alt": (img.get("alt") or "").strip()})
    return content, gallery


def local_path(base: Path, url: str) -> Path:
    return base / urlparse(url).path.lstrip("/")


def fetch(url: str, dest: Path) -> str:
    """Download from the alpha mirror, else the live site. Returns where it came from, or '' on failure."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    for label, u in (("alpha", url), ("live", LIVE + urlparse(url).path)):
        try:
            r = requests.get(u, timeout=60, headers=UA)
            if r.status_code == 200 and r.headers.get("content-type", "").startswith("image"):
                dest.write_bytes(r.content)
                return label
        except Exception as e:
            log.warning(f"    {label} download error: {e}")
    return ""


def main() -> None:
    ap = argparse.ArgumentParser(description="Download one page's media (incl. gallery) for the Phoso test")
    ap.add_argument("--url", required=True, help="page path or URL, e.g. /living-options/assisted-living/lillian-pratt-al")
    ap.add_argument("--gallery", type=int, default=6, help="how many gallery photos (spread evenly); 0 = none, -1 = all")
    ap.add_argument("--download-dir", default=str(Path.home() / "Downloads" / "ftj-media-test"))
    args = ap.parse_args()

    page = args.url if args.url.startswith("http") else config.SITE_URL.rstrip("/") + "/" + args.url.lstrip("/")
    base = Path(args.download_dir)
    content, gallery = discover(page)
    log.info(f"Page: {page}")
    log.info(f"  content images: {len(content)}   gallery photos: {len(gallery)}")

    if args.gallery < 0 or args.gallery >= len(gallery):
        picked = gallery
    elif args.gallery == 0:
        picked = []
    else:
        step = len(gallery) / args.gallery
        picked = [gallery[int(i * step)] for i in range(args.gallery)]
    batch = content + picked

    alts, got, failed = {}, 0, []
    for item in batch:
        dest = local_path(base, item["url"])
        src = "cached" if dest.exists() else fetch(item["url"], dest)
        if not src:
            failed.append(item["url"])
            log.warning(f"  FAILED: {item['url']}")
            continue
        got += 1
        og_url = config.SITE_URL.rstrip("/") + urlparse(item["url"]).path
        if item["alt"]:
            alts[og_url] = item["alt"]
        log.info(f"  {src:<6} {dest.name}   alt: {item['alt'][:60]!r}")

    os.makedirs(config.DATA_DIR, exist_ok=True)
    existing = {}
    if os.path.exists(config.MEDIA_OG_ALTS):
        with open(config.MEDIA_OG_ALTS, encoding="utf-8") as f:
            existing = json.load(f)
    existing.update(alts)
    with open(config.MEDIA_OG_ALTS, "w", encoding="utf-8") as f:
        json.dump(existing, f, indent=2, ensure_ascii=False)

    # page context (title + text) for each image, so the alt-text writer can use the right names
    title, text = "", ""
    with open(os.path.join(config.DATA_DIR, "02_content.json"), encoding="utf-8") as f:
        for pg in json.load(f):
            if pg["url"].rstrip("/") == page.rstrip("/"):
                title, text = pg.get("title", ""), " ".join(pg.get("body_text", "").split())[:1500]
                break
    ctx = {}
    if os.path.exists(config.MEDIA_PAGE_CONTEXT):
        with open(config.MEDIA_PAGE_CONTEXT, encoding="utf-8") as f:
            ctx = json.load(f)
    for item in batch:
        ctx[config.SITE_URL.rstrip("/") + urlparse(item["url"]).path] = {"title": title, "text": text, "page": page}
    with open(config.MEDIA_PAGE_CONTEXT, "w", encoding="utf-8") as f:
        json.dump(ctx, f, indent=2, ensure_ascii=False)

    bridge = importlib.import_module("phoso_bridge")
    bridge.cmd_og_manifest(str(base))
    log.info(f"\nDownloaded {got}/{len(batch)} to {base}   (existing alt text saved for {len(alts)} -> {config.MEDIA_OG_ALTS})")
    if failed:
        log.warning(f"  {len(failed)} failed")


if __name__ == "__main__":
    main()
