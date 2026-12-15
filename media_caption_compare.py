#!/usr/bin/env python3
"""
media_caption_compare.py  --  Compare three ways of getting alt text for a folder of downloaded images.

  existing : the alt text / caption the old site already had (data/06_media_og_alts.json)
  florence : Phoso's own Florence-2 captioner run directly (headless; same model and settings as Phoso)
  fused    : an LLM writes the alt text from the Florence caption + the page's title and text. It cannot see
             the image, so it may only describe what Florence reported and use the page for names / places.

Also shows the file name each would produce. Nothing is uploaded and Phoso's files are not changed.

    python media_caption_compare.py --page /living-options/assisted-living/lillian-pratt-al
Output: output/06_media_caption_compare.csv (+ a table in the log).
"""

import argparse
import csv
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config
import media_gates as gates
from rewrite_utils import active_model_label
from phoso_bridge import seo_slug
from utils import setup_logging

log = setup_logging("media_caption_compare")
PHOSO_DIR = os.environ.get("PHOSO_DIR", r"F:\phoso")
IMG = (".jpg", ".jpeg", ".png", ".webp")

def page_context(page_url: str) -> tuple[str, str]:
    with open(os.path.join(config.DATA_DIR, "02_content.json"), encoding="utf-8") as f:
        pages = json.load(f)
    key = page_url.rstrip("/")
    for p in pages:
        if p["url"].rstrip("/") == key:
            return p.get("title", ""), re.sub(r"\s+", " ", p.get("body_text", ""))[:1500]
    return "", ""


def florence_captions(files: list[Path]) -> dict:
    sys.path.insert(0, PHOSO_DIR)
    import torch
    from PIL import Image
    from src.florence import florence
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    log.info(f"  Loading Florence-2 on {dev} ...")
    florence.load(dev)
    out = {}
    for p in files:
        with Image.open(p) as im:
            r = florence.caption_and_ocr(im.convert("RGB"))
        out[str(p)] = r
        log.info(f"  florence: {p.name}: {r['caption'][:80]}")
    florence.unload()
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--page", required=True)
    ap.add_argument("--dir", default=str(Path.home() / "Downloads" / "ftj-media-test"))
    args = ap.parse_args()

    page_url = args.page if args.page.startswith("http") else config.SITE_URL.rstrip("/") + "/" + args.page.lstrip("/")
    title, text = page_context(page_url)
    files = sorted(p for p in Path(args.dir).rglob("*") if p.suffix.lower() in IMG)
    alts = {}
    if os.path.exists(config.MEDIA_OG_ALTS):
        with open(config.MEDIA_OG_ALTS, encoding="utf-8") as f:
            alts = json.load(f)
    log.info(f"Page: {title!r}   images: {len(files)}   fusing with: {active_model_label('rewrite')}")

    flo = florence_captions(files)

    rows, used = [], set()
    for p in files:
        og_url = config.SITE_URL.rstrip("/") + "/" + p.relative_to(args.dir).as_posix()
        existing, _ = gates.fix_names(alts.get(og_url, ""))
        caption = flo[str(p)]["caption"]
        fused = gates.fuse_alt(caption, title, text, flo[str(p)]["ocr"] if flo[str(p)]["has_text"] else "",
                               label=gates.staff_label(existing))
        rows.append({
            "file": p.name,
            "existing_alt": existing, "existing_ok": "yes" if gates.alt_ok(existing, p.name)[0] else "no",
            "florence": caption, "label": gates.staff_label(existing), "fused": fused,
            "name_from_existing": seo_slug(existing) if existing else "",
            "name_from_florence": seo_slug(caption),
            "name_from_fused": seo_slug(fused),
            "ocr": flo[str(p)]["ocr"][:80],
        })

    os.makedirs(config.OUTPUT_DIR, exist_ok=True)
    out = os.path.join(config.OUTPUT_DIR, "06_media_caption_compare.csv")
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    log.info(f"\nWritten: {out}")
    for r in rows:
        print(f"\n{r['file']}\n  existing: {r['existing_alt']}\n  florence: {r['florence']}\n  fused:    {r['fused']}\n"
              f"  names:    {r['name_from_existing']}  |  {r['name_from_florence']}  |  {r['name_from_fused']}")


if __name__ == "__main__":
    main()
