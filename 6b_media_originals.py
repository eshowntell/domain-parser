#!/usr/bin/env python3
"""
6b_media_originals.py  --  Swap WordPress resized copies (name-600x400.jpg) in media_downloads/ for the full-size original
(name.jpg) from the live site, when one exists. The file keeps its ORIGINAL (variant) path, so its og_url, alt text and
page context do not change; the replaced variant is kept in media_variants_backup/ (same relative path).

    python 6b_media_originals.py            # all suffixed files
    python 6b_media_originals.py --dry-run
Run phoso_bridge.py --reconcile --direct afterwards (hashes change).
"""
import argparse, json, os, re, shutil, sys, time
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config
from utils import setup_logging
import requests

log = setup_logging("6b_media_originals")
SUFFIX = re.compile(r"-\d+x\d+(\.\w+)$")
UA = {"User-Agent": "Mozilla/5.0 (compatible; ftj-migration/1.0)"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--delay", type=float, default=0.6)
    a = ap.parse_args()
    base = Path(config.MEDIA_DOWNLOAD_DIR)
    backup = Path(config.BASE_DIR) / "media_variants_backup"
    live = config.OLD_SITE_PUBLIC_URL.rstrip("/")
    log_rows, swapped = [], 0
    for f in sorted(p for p in base.rglob("*") if p.is_file() and SUFFIX.search(p.name)):
        rel = f.relative_to(base).as_posix()
        orig_path = "/" + SUFFIX.sub(r"\1", rel)
        try:
            r = requests.get(live + orig_path, timeout=60, headers=UA)
        except Exception as e:
            log_rows.append({"file": rel, "result": f"error {e}"[:80]})
            continue
        if r.status_code == 200 and r.headers.get("content-type", "").startswith("image") and len(r.content) > f.stat().st_size:
            log.info(f"  {rel}: {f.stat().st_size // 1024} KB -> {len(r.content) // 1024} KB")
            if not a.dry_run:
                (backup / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, backup / rel)
                f.write_bytes(r.content)
            swapped += 1
            log_rows.append({"file": rel, "result": "swapped", "old_kb": f.stat().st_size // 1024, "new_kb": len(r.content) // 1024})
        else:
            log_rows.append({"file": rel, "result": f"kept variant (status {r.status_code})"})
        time.sleep(a.delay)
    with open(os.path.join(config.DATA_DIR, "06_media_originals_log.json"), "w", encoding="utf-8") as fh:
        json.dump(log_rows, fh, indent=2)
    log.info(f"Swapped {swapped} of {len(log_rows)} suffixed files for full-size originals{' (dry run)' if a.dry_run else ''}")


if __name__ == "__main__":
    main()
