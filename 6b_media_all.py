#!/usr/bin/env python3
"""
6b_media_all.py  --  Media discovery + download for EVERY page (the all-pages version of 6b_media_page.py).

Reads data/02_content.json (the extract). For each page it fetches the page HTML (from --source, default the live site,
because alpha.local lives on another machine), finds content images AND gallery photos with 6b_media_page.discover(),
and downloads each unique image once into config.MEDIA_DOWNLOAD_DIR (on the project drive, mirroring the URL path).

Writes:
  data/06_media_discovery.json   {page_url: {title, images:[{url, alt, kind}]}}   (resumable cache of the HTML scan)
  data/06_media_og_alts.json     {og_url: existing alt/caption}      (merged)
  data/06_media_page_context.json{og_url: {title, text, page}}       (merged; first page an image appears on wins)
  data/06_media_download_failures.json
og_url is always config.SITE_URL + path, the same key space the rest of the pipeline uses.

    python 6b_media_all.py --discover            # scan pages only (no image downloads)
    python 6b_media_all.py --download            # download everything discovered
    python 6b_media_all.py --discover --download --types page --limit 10
"""
import argparse, importlib, json, os, sys, time
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config
from utils import setup_logging

log = setup_logging("6b_media_all")
mp = importlib.import_module("6b_media_page")
import requests

DISCOVERY = os.path.join(config.DATA_DIR, "06_media_discovery.json")
FAILS = os.path.join(config.DATA_DIR, "06_media_download_failures.json")
LIVE = config.OLD_SITE_PUBLIC_URL.rstrip("/")


def load(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)


def og_url(url):
    return config.SITE_URL.rstrip("/") + urlparse(url).path


def do_discover(pages, delay, rescan_empty=False):
    disc = load(DISCOVERY, {})
    # rescan_empty: redo pages cached with no images or an error (older scans could cache a rate-limit page as "no images")
    todo = [p for p in pages if p["url"] not in disc or (rescan_empty and (not disc[p["url"]].get("images") or disc[p["url"]].get("error")))]
    log.info(f"Discover: {len(pages)} pages, {len(pages) - len(todo)} cached, {len(todo)} to scan")
    for i, pg in enumerate(todo, 1):
        live = LIVE + urlparse(pg["url"]).path
        try:
            content, gallery = mp.discover(live)
            disc[pg["url"]] = {"title": pg.get("title", ""), "live": live,
                               "images": [dict(x, kind="content") for x in content] + [dict(x, kind="gallery") for x in gallery]}
        except Exception as e:
            disc[pg["url"]] = {"title": pg.get("title", ""), "live": live, "images": [], "error": str(e)[:200]}
            log.warning(f"  {live}: {e}")
        if i % 25 == 0:
            save(DISCOVERY, disc)
            log.info(f"  scanned {i}/{len(todo)}")
        time.sleep(delay)
    save(DISCOVERY, disc)
    uniq = {og_url(x["url"]) for d in disc.values() for x in d["images"]}
    log.info(f"Discovery done: {len(disc)} pages, {sum(len(d['images']) for d in disc.values())} image refs, {len(uniq)} unique images, "
             f"{sum(1 for d in disc.values() if d.get('error'))} page errors")


def do_download(pages_by_url, delay):
    disc = load(DISCOVERY, {})
    base = Path(config.MEDIA_DOWNLOAD_DIR)
    alts = load(config.MEDIA_OG_ALTS, {})
    ctx = load(config.MEDIA_PAGE_CONTEXT, {})
    fails, skipped, seen, got, cached = [], [], set(), 0, 0
    for page_url, d in disc.items():
        pg = pages_by_url.get(page_url, {})
        text = " ".join((pg.get("body_text") or "").split())[:1500]
        for x in d["images"]:
            og = og_url(x["url"])
            if x["alt"] and og not in alts:
                alts[og] = x["alt"]
            if og not in ctx:
                ctx[og] = {"title": d["title"], "text": text, "page": page_url}
            if og in seen:
                continue
            seen.add(og)
            path = urlparse(x["url"]).path
            if "/uploads/" not in path and "/blogs.dir/" not in path:     # theme/plugin assets are not media-library items
                skipped.append({"url": x["url"], "page": page_url, "reason": "not in uploads/blogs.dir"})
                continue
            dest = base / path.lstrip("/")
            if dest.exists():
                cached += 1
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                for attempt in range(6):
                    r = requests.get(LIVE + path, timeout=60, headers=mp.UA)
                    if r.status_code != 429:
                        break
                    wait = min(int(r.headers.get("Retry-After", 0) or 0) or 5 * (attempt + 1), 60)
                    log.info(f"  429 rate limited, waiting {wait}s")
                    time.sleep(wait)
                if r.status_code == 200 and r.headers.get("content-type", "").startswith("image"):
                    dest.write_bytes(r.content)
                    got += 1
                else:
                    fails.append({"url": x["url"], "page": page_url, "status": r.status_code})
            except Exception as e:
                fails.append({"url": x["url"], "page": page_url, "error": str(e)[:150]})
            time.sleep(delay)
        if len(seen) % 100 < len(d["images"]):
            log.info(f"  {len(seen)} unique images handled ({got} new, {cached} already on disk, {len(fails)} failed)")
    save(config.MEDIA_OG_ALTS, alts)
    save(config.MEDIA_PAGE_CONTEXT, ctx)
    save(FAILS, fails)
    save(os.path.join(config.DATA_DIR, "06_media_skipped.json"), skipped)
    log.info(f"Download done: {len(skipped)} theme/plugin assets skipped, {got} new, {cached} already on disk, {len(fails)} failed -> {base}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--discover", action="store_true")
    ap.add_argument("--rescan-empty", action="store_true", help="(discover) redo pages cached with 0 images or an error")
    ap.add_argument("--download", action="store_true")
    ap.add_argument("--types", nargs="*", default=["page", "post", "bold-timeline"])
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--delay", type=float, default=0.6)
    a = ap.parse_args()
    pages = [p for p in load(os.path.join(config.DATA_DIR, "02_content.json"), []) if p.get("type") in a.types and p.get("status") == "publish"]
    if a.limit:
        pages = pages[:a.limit]
    if a.discover:
        do_discover(pages, a.delay, a.rescan_empty)
    if a.download:
        do_download({p["url"]: p for p in pages}, a.delay)


if __name__ == "__main__":
    main()
