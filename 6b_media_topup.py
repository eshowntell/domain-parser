#!/usr/bin/env python3
"""
6b_media_topup.py - download and upload only the images that KEPT pages use and the media library does not have yet.

Why: 6b_media_all.py discovered 1,431 images but the first download covered about 1,000 of them, and the rename/upload chain
(phoso_bridge --reconcile --direct) rebuilds its whole map, which wipes the upload IDs. This script touches only the gap, so
nothing already uploaded is renamed or re-uploaded.

For each missing image (page decision Keep in ftj_decisions.csv, not a theme asset, not a -WxH resized copy):
  1. download it from the live site into config.MEDIA_DOWNLOAD_DIR (same folder layout as 6b_media_all.py)
  2. upload it to the new site's media library (dry-run unless --post)
  3. add it to data/06_media_map.json (og_url -> {url, id}) and to the rename map, with alt_source "pending"
Alt text: the live site's alt when it is a real phrase, otherwise "<page title> photo". These rows are flagged alt_source
"pending" so the caption step (media_alt_qwen.py) can describe them later.

    python 6b_media_topup.py            # dry run: list what would be fetched
    python 6b_media_topup.py --post     # download + upload
"""
import argparse, csv, hashlib, importlib, json, mimetypes, os, re, sys, time
from pathlib import Path
from urllib.parse import urlsplit, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config
import requests
from utils import setup_logging

log = setup_logging("6b_media_topup")
mp = importlib.import_module("6b_media_page")
pb = importlib.import_module("phoso_bridge")

LIVE = config.OLD_SITE_PUBLIC_URL.rstrip("/")
DISCOVERY = os.path.join(config.DATA_DIR, "06_media_discovery.json")


def load(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def norm(u):
    return re.sub(r"^https?://(www\.)?(franketobeyjones\.com|alpha\.local)", "", u.split("?")[0]).lower()


def og_url(url):
    return config.SITE_URL.rstrip("/") + urlparse(url).path


def real_alt(alt):
    a = (alt or "").strip()
    return bool(a) and len(a.split()) >= 2 and not re.search(r"\d{3,}|_|\.jpe?g|\.png|pic\d", a, re.I)


def find_missing():
    disc = load(DISCOVERY, {})
    rename = load(config.MEDIA_RENAME_MAP, [])
    mmap = load(config.MEDIA_MAP_FILE, {})
    have = {norm(r.get("og_url", "")) for r in rename} | {norm(k) for k in mmap}
    keep = set()
    with open(config.prep_file("ftj_decisions.csv"), encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if (r.get("Decision") or "").strip().lower() == "keep":
                keep.add((urlsplit(r["URL"]).path.rstrip("/") or "/").lower())
    out = {}
    for page, d in disc.items():
        if (urlsplit(page).path.rstrip("/") or "/").lower() not in keep:
            continue
        for im in d.get("images", []):
            path = urlparse(im["url"]).path
            k = norm(im["url"])
            if k in have or k in out:
                continue
            if "/uploads/" not in path and "/blogs.dir/" not in path:
                continue                                           # theme / plugin asset
            if re.search(r"-\d+x\d+\.\w+$", k):
                continue                                           # a resized copy: the original is what we want
            out[k] = {"og": og_url(im["url"]), "path": path, "alt": im.get("alt", ""), "page": page,
                      "title": d.get("title", ""), "kind": im.get("kind", "content")}
    return list(out.values())


def download(item, base):
    dest = base / item["path"].lstrip("/")
    if dest.exists():
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(6):
        r = requests.get(item.get("host", LIVE) + item["path"], timeout=60, headers=mp.UA)
        if r.status_code != 429:
            break
        time.sleep(min(int(r.headers.get("Retry-After", 0) or 0) or 5 * (attempt + 1), 60))
    if r.status_code == 200 and r.headers.get("content-type", "").startswith("image"):
        dest.write_bytes(r.content)
        return dest
    raise RuntimeError(f"HTTP {r.status_code}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--post", action="store_true", help="download and upload (default: dry run)")
    ap.add_argument("--delay", type=float, default=0.6)
    ap.add_argument("--alpha-urls", default="", help="a text file of image URLs still on alpha.local (heroes the live-site scan did not see): fetched from alpha instead")
    args = ap.parse_args()

    if args.alpha_urls:
        items, seen = [], set()
        mm = load(config.MEDIA_MAP_FILE, {})
        for line in open(args.alpha_urls, encoding="utf-8"):
            u = line.strip().split("?")[0]
            if not u:
                continue
            path = urlparse(u).path
            orig = re.sub(r"-\d+x\d+(\.\w+)$", r"\1", path)       # the original, not a resized copy
            og = config.SITE_URL.rstrip("/") + orig
            if og in mm or og in seen:
                continue
            seen.add(og)
            items.append({"og": og, "path": orig, "alt": "", "page": "", "title": "", "kind": "hero",
                          "host": "http://alpha.local", "fallback_path": path})
    else:
        items = find_missing()
    log.info(f"{len(items)} images used by kept pages are not in the media library")
    by_page = {}
    for it in items:
        by_page[it["page"]] = by_page.get(it["page"], 0) + 1
    for p, n in sorted(by_page.items(), key=lambda x: -x[1])[:12]:
        log.info(f"  {n:3d}  {p}")
    if not args.post:
        for it in items[:10]:
            log.info(f"  would fetch {it['path']}")
        log.info("Dry run. Re-run with --post to download and upload.")
        return

    base = Path(config.MEDIA_DOWNLOAD_DIR)
    rename = load(config.MEDIA_RENAME_MAP, [])
    mmap = load(config.MEDIA_MAP_FILE, {})
    alts_db = load(config.MEDIA_OG_ALTS, {})
    used = {r.get("new_name", "").lower() for r in rename}
    auth = (config.NEW_WP_USERNAME, config.NEW_WP_APP_PASSWORD)
    endpoint = f"{config.NEW_SITE_URL.rstrip('/')}/wp-json/wp/v2/media"
    min_px = getattr(config, "MEDIA_MIN_PX", 0)
    digest = lambda p: hashlib.sha1(Path(p).read_bytes()).hexdigest()
    same = {}                                                     # file content -> the upload that already has it
    for r in rename:
        local = os.path.expanduser(r.get("final_local_path") or "")
        if r.get("wp_url") and os.path.isfile(local):
            same[digest(local)] = {"url": r["wp_url"], "id": r.get("wp_id")}
    got = small = failed = reused = 0
    for it in items:
        try:
            try:
                path = download(it, base)
            except Exception:
                if it.get("fallback_path") and it["fallback_path"] != it["path"]:
                    it["path"] = it["fallback_path"]
                    path = download(it, base)
                else:
                    raise
        except Exception as e:
            log.warning(f"  download failed {it['path']}: {e}")
            failed += 1
            continue
        if digest(path) in same:
            mmap[it["og"]] = same[digest(path)]
            reused += 1
            continue
        try:
            from PIL import Image
            with Image.open(path) as im:
                w, h = im.size
            if min_px and max(w, h) < min_px and path.name not in getattr(config, "MEDIA_KEEP_SMALL", []):
                log.info(f"  too small ({w}x{h}), left out: {path.name}")
                small += 1
                continue
        except Exception:
            pass
        stem = re.sub(r"[^a-z0-9]+", "-", path.stem.lower()).strip("-") or "image"
        name, n = stem + path.suffix.lower(), 2
        while name.lower() in used:
            name, n = f"{stem}-{n}{path.suffix.lower()}", n + 1
        used.add(name.lower())
        page_name = re.sub(r"\s*[|–-].*$", "", it["title"]).strip() or "Franke Tobey Jones"
        alt = it["alt"].strip() if real_alt(it["alt"]) else f"{page_name} photo"
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        try:
            with open(path, "rb") as fh:
                resp = requests.post(endpoint, auth=auth, data=fh, timeout=90,
                                     headers={"Content-Disposition": f'attachment; filename="{name}"', "Content-Type": mime})
            resp.raise_for_status()
            data = resp.json()
            new_url, new_id = data.get("source_url", ""), data.get("id", "")
            requests.post(f"{endpoint}/{new_id}", auth=auth, timeout=30,
                          json={"title": name, "alt_text": alt, "caption": "", "description": ""})
        except Exception as e:
            log.warning(f"  upload failed {name}: {e}")
            failed += 1
            continue
        mmap[it["og"]] = {"url": new_url, "id": new_id}
        same[digest(path)] = mmap[it["og"]]
        rename.append({"final_local_path": pb._portable(path), "final_category": "", "caption": "", "caption_source": "none", "ocr": "",
                       "new_name": name, "alt_text": alt, "alt_source": "pending", "alt_flag": "topup", "name_fixes": [],
                       "description": "", "phash": "", "og_url": it["og"], "og_name": path.name, "og_library_path": "",
                       "join_status": "direct", "join_distance": 0, "wp_url": new_url, "wp_id": new_id})
        got += 1
        time.sleep(args.delay)
        if got % 10 == 0:                                         # save as we go: a stop never loses the IDs
            json.dump(mmap, open(config.MEDIA_MAP_FILE, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
            json.dump(rename, open(config.MEDIA_RENAME_MAP, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    json.dump(mmap, open(config.MEDIA_MAP_FILE, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    json.dump(rename, open(config.MEDIA_RENAME_MAP, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    log.info(f"Done: {got} uploaded, {reused} already in the library, {small} too small, {failed} failed. media map now {len(mmap)} entries.")


if __name__ == "__main__":
    main()
