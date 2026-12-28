#!/usr/bin/env python3
"""
upload_pages.py  —  Upload AI-enhanced page JSONs to WordPress.

Reads every JSON from data/06_pages_ai/ (or --src) and POSTs each one to the
new WordPress site via REST API. No rewriting, no Anthropic calls — pure upload.

Each page goes to its planned address: a STUB is filled, a missing page is created, and a page that is already built
is KEPT (it may be hand-edited) unless --overwrite is given. Run 7f_link_rewrite.py afterwards.

USAGE
─────
  python upload_pages.py                  # dry-run, preview only
  python upload_pages.py --post           # upload for real
  python upload_pages.py --post --limit 3 # smoke test, 3 pages
  python upload_pages.py --post --slug memory-care  # single page
  python upload_pages.py --post --status publish    # publish instead of draft
"""

import argparse
import glob
import json
import os
import sys
import time
from datetime import datetime
from urllib.parse import urlparse

import requests

sys.path.insert(0, os.path.dirname(__file__))
import config
from utils import setup_logging
import theme_lint
import wp_paths
from rewrite_utils import count_h1

log = setup_logging("upload_pages")

BASE     = config.NEW_SITE_URL.rstrip("/")
API      = f"{BASE}/wp-json/wp/v2"
AUTH     = (config.NEW_WP_USERNAME, config.NEW_WP_APP_PASSWORD)

SRC_DIR  = getattr(config, "PAGES_SCHEMA_DIR",
                   os.path.join(config.DATA_DIR, "06_pages_schema"))

# ══════════════════════════════════════════════════════════════════════════════
#  PARENT RESOLUTION
# ══════════════════════════════════════════════════════════════════════════════

def path_depth(url: str) -> int:
    return len([s for s in urlparse(url).path.split("/") if s])


def current_page(page: dict) -> tuple:
    """(planned path, the page on the site this record belongs to or None). The record's own post_id wins."""
    path = wp_paths.planned_for(page.get("url", ""), page.get("target_path", ""))
    post_id = page.get("post_id")
    if post_id:
        r = requests.get(f"{API}/pages/{post_id}", auth=AUTH, params={"context": "edit"}, timeout=30)
        if r.ok and r.json().get("status") != "trash":
            return path, r.json()
    return path, wp_paths.find(path)


# ══════════════════════════════════════════════════════════════════════════════
#  POST TO WORDPRESS
# ══════════════════════════════════════════════════════════════════════════════

def post_page(page: dict, status: str, dry_run: bool, overwrite: bool) -> tuple:
    """(post_id, "created" | "filled" | "updated" | "kept"). A built page may be hand-edited: it is only replaced with
    --overwrite, and then keeps its status and address."""
    path, there = current_page(page)
    stub = bool(there) and wp_paths.is_stub(there)
    how = "created" if not there else "filled" if stub else "updated" if overwrite else "kept"
    if dry_run or how == "kept":
        return (there["id"] if there else None), how

    payload = {"title": page.get("new_title", page.get("new_slug", "Untitled")),
               "content": page.get("rewritten_content", "")}
    if how != "updated":
        payload["status"] = status
    if getattr(config, "PAGE_TEMPLATE", ""):          # e.g. the theme's "Full" template (no sidebar)
        payload["template"] = config.PAGE_TEMPLATE
    try:
        if not there:
            return wp_paths.save_page(path, payload)
        resp = requests.post(f"{API}/pages/{there['id']}", json=payload, auth=AUTH, timeout=60)
        resp.raise_for_status()
        return resp.json()["id"], how
    except requests.exceptions.HTTPError as e:
        log.error(f"    WP request failed: {e} — {e.response.text[:300]}")
    except Exception as e:
        log.error(f"    WP request error: {e}")
    return None, "failed"


# ══════════════════════════════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════════════════════════════

def main():
    ap = argparse.ArgumentParser(description="Upload AI-enhanced pages to WordPress")
    ap.add_argument("--src",    default=SRC_DIR,
                    help=f"Source folder of page JSONs (default: {SRC_DIR})")
    ap.add_argument("--post",   action="store_true",
                    help="Upload to WordPress (default: dry-run)")
    ap.add_argument("--limit",  type=int, default=0,
                    help="Max pages to upload this run (0 = no limit)")
    ap.add_argument("--slug",   type=str, default="",
                    help="Upload a single page by slug")
    ap.add_argument("--status", type=str, default="draft",
                    choices=["draft", "publish"],
                    help="WP post status (default: draft)")
    ap.add_argument("--overwrite", action="store_true",
                    help="Replace pages that are already built (their hand edits are lost)")
    args = ap.parse_args()

    dry_run = not args.post

    log.info("=" * 65)
    log.info("upload_pages — Upload AI-enhanced pages to WordPress")
    if dry_run:
        log.info("  *** DRY RUN — nothing will be posted ***")
    log.info("=" * 65)
    log.info(f"  Source:  {args.src}")
    log.info(f"  Site:    {BASE}")
    log.info(f"  Status:  {args.status}")

    if not os.path.exists(args.src):
        log.error(f"  Source folder not found: {args.src}")
        log.error("  Run ai_enhance_pages.py first, or set PAGES_AI_DIR in config.py")
        sys.exit(1)

    # Load all JSONs
    files = sorted(glob.glob(os.path.join(args.src, "*.json")))
    if args.slug:
        files = [f for f in files if os.path.basename(f) == f"{args.slug}.json"]
        if not files:
            log.error(f"  No file found for slug: {args.slug}")
            sys.exit(1)

    pages = []
    for filepath in files:
        with open(filepath, encoding="utf-8") as f:
            page = json.load(f)
        page["_filepath"] = filepath
        pages.append(page)

    # Sort shallowest first so parents post before children
    pages.sort(key=lambda p: path_depth(p.get("target_path") or p.get("url", "")))

    if args.limit and args.limit > 0:
        pages = pages[:args.limit]

    log.info(f"  {len(pages)} pages to upload (built pages are replaced)" if args.overwrite else f"  {len(pages)} pages to check (built pages are kept)\n")

    if not pages:
        log.info("  Nothing to upload.")
        sys.exit(0)

    ok = failed = skipped = kept = 0
    h1_multi, h1_theme_double = [], []   # double-H1 gate
    lint_bad = []                         # pages with theme-lint errors (warning only)

    for i, page in enumerate(pages, 1):
        slug  = page.get("new_slug", "?")
        title = page.get("new_title", slug)
        ptype = page.get("page_type", "")

        log.info(f"\n  [{i}/{len(pages)}] [{ptype}] {title}")
        log.info(f"    /{slug}")

        # Skip pages with no content
        if not page.get("rewritten_content", "").strip():
            log.warning("    No content — skipping")
            skipped += 1
            continue

        # Double-H1 gate (content-level; the rendered page is the final judge)
        n_h1 = count_h1(page.get("rewritten_content", ""))
        if n_h1 > 1:
            log.warning(f"    ⚠ {n_h1} H1 headings in the content — expected at most 1")
            h1_multi.append(slug)
        elif n_h1 == 1 and getattr(config, "THEME_RENDERS_TITLE_H1", True):
            h1_theme_double.append(slug)

        errs = [m for sev, _, m in theme_lint.lint(page.get("rewritten_content", "")) if sev == "error"]
        if errs:
            log.warning(f"    THEME-LINT: {len(errs)} error(s): {'; '.join(errs[:3])}")
            lint_bad.append(slug)

        post_id, how = post_page(page, args.status, dry_run, args.overwrite)
        log.info(f"    {'would be ' if dry_run else ''}{how}" + (f"  (ID {post_id})" if post_id else ""))
        if how == "kept":
            kept += 1
            continue
        if how == "failed":
            failed += 1
            continue
        ok += 1
        if dry_run:
            continue
        # Record the post_id in the JSON
        page["post_id"]   = post_id
        page["posted_at"] = datetime.utcnow().isoformat() + "Z"
        filepath = page.pop("_filepath")
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump({k: v for k, v in page.items() if not k.startswith("_")},
                      f, indent=2, ensure_ascii=False)

        time.sleep(0.3)

    log.info(f"\n{'='*65}")
    log.info(f"  Uploaded: {ok}  Failed: {failed}  Skipped: {skipped}  Kept (built already): {kept}")
    if h1_multi:
        log.warning(f"  ⚠ DOUBLE-H1 GATE: {len(h1_multi)} page(s) have 2+ H1s in their content: {h1_multi[:10]}")
    if lint_bad:
        log.warning(f"  THEME-LINT: {len(lint_bad)} page(s) have errors the theme will not render as intended: {lint_bad[:10]} (run theme_lint.py for the list)")
    if h1_theme_double:
        log.warning(f"  ⚠ DOUBLE-H1 GATE: {len(h1_theme_double)} page(s) have an H1 in the content and "
                    f"config.THEME_RENDERS_TITLE_H1 is True — the theme's title H1 makes TWO H1s on each.")
    if h1_multi or h1_theme_double:
        log.warning("  Reminder: after the pages are live (or previewable), view source on a few and confirm exactly one <h1>.")
    if dry_run:
        log.info("  Dry-run complete — run with --post when ready.")
    log.info("=" * 65)


if __name__ == "__main__":
    main()
