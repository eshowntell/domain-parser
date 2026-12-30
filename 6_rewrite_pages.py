#!/usr/bin/env python3
"""
6_rewrite_pages.py  —  Phase 2: AI rewrite + publish for site pages.

Reads page_keepers.csv (or data/06c_decisions_pages.json if it exists) and for
each page:
  1. Sorts pages shallowest-first so parents exist before children
  2. Auto-creates stub parent pages for any missing intermediate paths
  3. Fetches rendered HTML from the live site (extracts body + images)
  4. Calls the Anthropic API for Gutenberg block HTML + a short clean slug
  5. Validates output
  6. Optionally POSTs to ftj3.local as a draft page with correct slug + parent

Usage
─────
  python 6_rewrite_pages.py                     # dry-run all pages
  python 6_rewrite_pages.py --post              # rewrite AND post to new site
  python 6_rewrite_pages.py --post --limit 1    # single page smoke test
  python 6_rewrite_pages.py --url /about-us     # single page by path
  python 6_rewrite_pages.py --force             # redo pages already written

Outputs
───────
  data/06_pages/<slug>.json   — one file per rewritten page
"""

import argparse
import csv
import importlib
import json
import os
import re
import sys
import time
from datetime import datetime
from urllib.parse import urlparse

import requests
from tqdm import tqdm

sys.path.insert(0, os.path.dirname(__file__))
import config
import theme_vocab
import theme_lint
from utils import setup_logging
from rewrite_utils import (
    active_llm, active_model_label,
    call_anthropic, fetch_page_html, validate_content,
    format_image_lines, page_discovered_images, gallery_block, insert_gallery, core_block_reference, extended_block_reference,
    extract_content_from_html as _extract_content,
)

from money_edits import apply_edits, expand_buttons, leftover_tokens, load_edits
import embeds
import sidebar_layout
import wp_paths
import videos

log = setup_logging("6_rewrite_pages")

# ── Paths ──────────────────────────────────────────────────────
KEEPER_CSV     = os.path.join(os.path.dirname(__file__), "page_keepers.csv")
DECISIONS_FILE = os.path.join(config.DATA_DIR, "06c_decisions_pages.json")
PAGES_DIR      = os.path.join(config.DATA_DIR, "06_pages")
MEDIA_MAP_FILE = os.path.join(config.DATA_DIR, "06_media_map.json")

# Slug → WP page ID cache (populated as pages are posted, so children find parents)
_slug_cache: dict[str, int] = {}


# ══════════════════════════════════════════════════════════════════════════════
#  SYSTEM PROMPT
# ══════════════════════════════════════════════════════════════════════════════

SYSTEM_PROMPT_BASE = f"""You are a content writer for Franke Tobey Jones (FTJ), a nonprofit \
senior living community at 5340 N Bristol St, Tacoma, WA 98407. You are helping migrate \
their website to a clean new WordPress build.

Your task: given source material and layout instructions, write polished Gutenberg block HTML \
for a site page.

TONE
- Warm, clear, welcoming — audience is seniors and adult children making housing decisions
- Confident but not salesy; informative but not clinical
- No keyword stuffing, no repetitive phrases, no filler

OUTPUT FORMAT
Begin your response with exactly one slug line, then the Gutenberg HTML.
The slug line must be the very first line, in this exact format:
  SLUG: your-short-slug-here

Then output ONLY WordPress Gutenberg block HTML. No preamble, no explanation, no markdown fences.

BLOCK REFERENCE
───────────────
{core_block_reference()}
{extended_block_reference()}

{theme_vocab.prompt_block()}

RULES
- LINKS: the source text marks every hyperlink as [link text](address). Keep every one as <a href="address">link text</a> \
in the same sentence or list item, using the address EXACTLY as given. Never invent a link or change an address. \
A "[image link: ...]" marker is a link wrapped around an image: do not print the marker, but link that image to the address.
- Do NOT include the page title as H1 — the theme renders that from the post title
- Do NOT include navigation, header, or footer content
- DO preserve all factual details exactly: addresses, phone numbers, room counts, pricing, staff names
- Headings: H2 for each main section, H3 for sub-points inside a section. Never use H1.
- DO follow the LAYOUT HINT and NOTES provided in the user message
- If the source text contains a token like [[FTJ_BUTTON|/pricing/x|Button text]] or [[FTJ_ROOBRIK|key]], copy it
  EXACTLY, once, on a line of its own, outside any paragraph or other block (a Column block is fine). Do not
  change it. A [[FTJ_ROOBRIK|key]] token is shown in the page's right-hand SIDEBAR, not in the body: you may
  put it on its own line anywhere (it is wrapped into the sidebar for you); do not build a column for it.
- To put a group of blocks (for example a set of buttons) in the right-hand sidebar instead of the body, wrap them in
  <!-- wp:ftj/sidebar-content --> ... <!-- /wp:ftj/sidebar-content --> ONLY when LAYOUT NOTES ask for it.
- Do NOT add custom CSS classes of your own; use only the theme colors, block styles and layout listed above
- If image URLs are provided, include them using the IMAGE block format above
- SLUG rules: 3-6 words, lowercase, hyphenated, descriptive of actual content.
  Use only the last meaningful path segment.
  Good: duplex-cottages  Bad: duplex-cottages-independent-senior-living
- Output the SLUG line first, then ONLY the Gutenberg block HTML"""


EDIT_TASK = """Your task: you are a TYPESETTER, not a writer. Given source text and layout instructions, lay the source text \
out as Gutenberg block HTML for a site page. The words are not yours to change."""

EDIT_RULES = """EDIT RULES (the most important rules, they override anything else below)
- Every sentence, list item and table cell on the page must be copied from the SOURCE CONTENT WORD FOR WORD, \
including its numbers, names, spelling and punctuation. Copy; do not retype from memory.
- Do NOT add anything: no introduction, transition, summary, conclusion, call to action, tagline or friendly sentence. \
No new headings: use only heading text that is in the source or in EXISTING HEADINGS.
- Do NOT remove sentences or facts. Do NOT reword, shorten, merge, split, reorder or "improve" anything. \
(Text the source already marks with a [[FTJ_...]] token, and the lines the layout notes tell you to move, are the only exceptions.)
- Your only freedom is LAYOUT: choose headings (from the source), paragraphs, lists, columns, tables, buttons and image \
placement, as the layout hint and notes say. If in doubt, leave the text exactly as it is in a plain paragraph."""


def build_system_prompt(theme_context: str = "") -> str:
    base = SYSTEM_PROMPT_BASE
    if getattr(config, "PAGE_MODE", "edit") == "edit":
        i, j = base.index("Your task:"), base.index("TONE")
        k = base.index("OUTPUT FORMAT")
        base = base[:i] + EDIT_TASK + "\n\n" + EDIT_RULES + "\n\n" + base[k:]
        base = base.replace("- Headings: H2 for each main section, H3 for sub-points inside a section. Never use H1.",
                            "- Headings: H2 for a main section, H3 for a sub-point, using only heading text from the source. Never use H1.")
        base = base.replace("- DO preserve all factual details exactly: addresses, phone numbers, room counts, pricing, staff names",
                            "- Facts, numbers, phone numbers, addresses, names and prices stay exactly as in the source")
    if theme_context:
        return base + f"\n\nTHEME CONTEXT (reference only):\n{theme_context[:3000]}"
    return base


# ══════════════════════════════════════════════════════════════════════════════
#  HELPERS
# ══════════════════════════════════════════════════════════════════════════════

def slug_from_path_segment(url: str) -> str:
    """Last path segment only, lowercased and hyphenated."""
    from rewrite_utils import slug_from_url
    return slug_from_url(url, fallback="page")


def path_depth(url: str) -> int:
    return len(urlparse(url).path.strip("/").split("/"))


# fetch_page_html → imported from rewrite_utils


def _strip_gravity_forms(html: str) -> tuple[str, list]:
    """Gravity Forms and MapPress maps are not text: take each out of the HTML before extracting (so field labels, the
    honeypot "LinkedIn" label and the map's address copy never reach the page), and remember what it was and the text
    just above it, so the page gets a placeholder block in the same spot."""
    if "gform_wrapper" not in html and "<mappress-map" not in html and "illdp-close-button" not in html:
        return html, []
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "lxml")
    for x in soup.select("#illdp-close-button"):          # the lightbox plugin's close button: its "x" is not text
        x.decompose()
    found = []
    for w in soup.select("div.gform_wrapper"):
        m = re.search(r"gform_wrapper_(\d+)", w.get("id", "") or "")
        found.append((w, {"kind": "gravity", "id": m.group(1) if m else "", "note": ""}))
    for w in soup.find_all("mappress-map"):
        poi = w.find("poi")
        found.append((w, {"kind": "map", "id": w.get("mapid", ""), "note": (poi.get("address", "") if poi else "")}))
    forms = []
    for w, info in found:
        prev = w.find_previous(["p", "h1", "h2", "h3", "h4", "li"])
        info["after"] = prev.get_text(" ", strip=True)[:120] if prev else ""
        forms.append(info)
        w.decompose()
    return str(soup), forms


def extract_content_from_html(html: str, page_url: str = "") -> dict:
    """Strip chrome, return body text (links kept inline as [text](href)), headings (as string), content image URLs
    and the page's link inventory. Delegates to the shared util."""
    return _extract_content(html, headings_as_str=True, keep_links=True, page_url=page_url)


def ensure_parent_chain(url: str, dry_run: bool, target_path: str = "") -> int:
    """
    ID of the direct parent for the page at this address, creating STUB pages for missing ancestors.
    Returns 0 for a root-level page or a dry-run.
    """
    # target_path (from 6c_stamp_targets.py) or the navigation map says where the page will live
    parts = wp_paths.planned_for(url, target_path).strip("/").split("/")
    if len(parts) <= 1 or dry_run:
        return 0
    return wp_paths.ensure("/".join(parts[:-1]))


def load_pages_from_csv(csv_path: str) -> list[dict]:
    pages = []
    with open(csv_path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            url = row.get("URL", "").strip().rstrip("/")
            if not url:
                continue
            title = row.get("Title", "").strip() or row.get("H1 (Best)", "").strip()
            pages.append({
                "url":          url,
                "title":        title,
                "new_title":    title,
                "new_slug":     slug_from_path_segment(url),
                "page_type":    "generic",
                "layout_hint":  "",
                "note":         "",
                "css_classes":  [],
                "extra_blocks": [],
                "image_urls":   [],
                "video_urls":   [],
                "body_text":    "",
                "headings":     "",
            })
    log.info(f"  Loaded {len(pages)} pages from {csv_path}")
    return pages


def page_entry(hit: dict, slug: str, target_path: str = "") -> dict:
    """The rewriter's page entry for one page of the extract."""
    p6c = importlib.import_module("6c_prep_pages")
    kind = p6c.detect_page_type(hit["url"], hit.get("title", ""), "")
    cfg = p6c.PAGE_TYPE_CONFIG.get(kind, p6c.PAGE_TYPE_CONFIG["generic"])
    return {"url": hit["url"], "new_slug": slug, "new_title": hit.get("title", ""), "page_type": kind,
            "layout_hint": cfg.get("layout_hint", ""), "css_classes": cfg.get("css_classes", []),
            "extra_blocks": cfg.get("extra_blocks", []), "note": cfg.get("note", ""), "target_path": target_path}


def extract_by_path() -> dict:
    with open(os.path.join(config.DATA_DIR, "02_content.json"), encoding="utf-8") as f:
        return {wp_paths.clean(urlparse(p["url"]).path): p for p in json.load(f) if "?" not in p["url"]}


def load_keepers() -> list[dict]:
    """
    Every kept page in the navigation map export, with its planned address. Blog posts (6_rewrite.py), the blog hub
    and the home page are left out; "page needed" entries have no old page to edit.
    """
    content = extract_by_path()
    kept, missing = [], []
    for path, r in wp_paths.plan().items():
        old = r["old_path"]
        if r["kind"] != "kept" or old == "/" or old.startswith("/blog/") or path == "/community/blog":
            continue
        if old in content:
            kept.append((path, content[old]))
        else:
            missing.append(old)
    names = {path: path.strip("/").split("/") for path, _ in kept}
    pages = []
    for path, hit in kept:                                   # the slug also names the saved JSON, so keep it unique
        parts, n = names[path], 1
        while n < len(parts) and sum(other[-n:] == parts[-n:] for other in names.values()) > 1:
            n += 1
        pages.append(page_entry(hit, "-".join(parts[-n:]), path))
    log.info(f"  Loaded {len(pages)} kept pages from the navigation map")
    for old in missing:
        log.warning(f"  Kept page not in the extract: {old}")
    return pages


def page_from_extract(path: str) -> dict | None:
    """A page entry for one page of the extract that is not on the keeper list (single-page runs with --url)."""
    hit = extract_by_path().get(wp_paths.clean(path))
    return page_entry(hit, path.split("/")[-1]) if hit else None


def load_pages_from_decisions(json_path: str) -> tuple[list[dict], str]:
    with open(json_path, encoding="utf-8") as f:
        data = json.load(f)
    pages = data.get("pages", [])
    theme_context = data.get("theme_context", "")
    log.info(f"  Loaded {len(pages)} pages from {json_path}")
    return pages, theme_context


def build_prompt(page: dict, media_map: dict) -> str:
    lines = [
        f"PAGE URL:     {page['url']}",
        f"PAGE TITLE:   {page.get('new_title', '')}",
        f"SUGGESTED SLUG (improve if too long): {page.get('new_slug', '')}",
        f"PAGE TYPE:    {page.get('page_type', 'generic')}",
        f"LAYOUT HINT:  {page.get('layout_hint', '')}",
    ]

    css = page.get("css_classes", [])
    blocks = page.get("extra_blocks", [])
    if css:
        lines.append(f"SUGGESTED CSS CLASSES: {', '.join(css)}")
    if blocks:
        lines.append(f"AVAILABLE EXTRA BLOCKS: {', '.join(blocks)}")

    note = page.get("note", "")
    if note:
        lines.append(f"\nLAYOUT NOTES (follow precisely):\n{note}")

    headings = page.get("headings", "")
    if headings:
        lines.append(f"\nEXISTING HEADINGS (structure reference):\n{headings[:500]}")

    image_urls = page.get("image_urls", [])
    if image_urls:
        lines.append("\nIMAGE URLS — include as wp:image blocks:")
        lines.extend(format_image_lines(image_urls, media_map, limit=10))

    if page.get("gallery_note"):
        lines.append(f"\nPHOTO GALLERY: {page['gallery_note']} photos are added to this page automatically "
                     "as a gallery block. Do NOT write image blocks for them or add a gallery heading.")

    video_urls = page.get("video_urls", [])
    if video_urls:
        lines.append("\nVIDEO / EMBED URLS:")
        for u in video_urls[:3]:
            lines.append(f"  {u}")

    body = page.get("body_text", "")
    words = body.split()
    if len(words) > 3000:
        body = " ".join(words[:3000]) + " […]"

    lines.append(f"\nSOURCE CONTENT ({len(body.split())} words):\n{body}")
    lines.append("\nRemember: first line must be SLUG: your-slug-here, then the Gutenberg HTML.")
    return "\n".join(lines)


# call_anthropic → imported from rewrite_utils


def post_to_new_site(page: dict, content: str, parent_id: int, overwrite: bool = False) -> int | None:
    ok, reason = validate_content(content)
    if not ok:
        log.error(f"    Refusing to post — {reason}")
        return None

    title    = page.get("new_title") or page.get("title", "Untitled")
    new_slug = (page.get("new_slug") or slug_from_path_segment(page["url"])).strip("/")
    payload = {
        "title":   title,
        "content": content,
        "status":  config.PHASE2_POST_STATUS,
        "slug":    new_slug,
    }
    if getattr(config, "PAGE_TEMPLATE", ""):          # e.g. the theme's "Full" template (no sidebar)
        payload["template"] = config.PAGE_TEMPLATE

    modified = page.get("modified", "") or page.get("date_modified", "")
    if modified and len(modified) == 10:
        payload["date"] = modified + "T00:00:00"

    path = wp_paths.planned_for(page.get("url", ""), page.get("target_path", ""))
    try:
        post_id, how = wp_paths.save_page(path, payload, overwrite)      # fills the STUB at the planned address
        if how == "kept":
            log.warning(f"    NOT posted: {path} already has a built page (ID {post_id}); use --overwrite to replace it")
            return None
        log.info(f"    → {how} {path}  (ID {post_id})")
        return post_id
    except requests.exceptions.HTTPError as e:
        log.error(f"    WP POST failed: {e} — {getattr(resp, 'text', '')[:300]}")
    except Exception as e:
        log.error(f"    WP POST error: {e}")
    return None


def save_result(result: dict) -> str:
    os.makedirs(PAGES_DIR, exist_ok=True)
    path = os.path.join(PAGES_DIR, result["new_slug"] + ".json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    return path


# ══════════════════════════════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════════════════════════════

def main():
    ap = argparse.ArgumentParser(description="Phase 2: AI page rewriter")
    ap.add_argument("--post",   action="store_true",
                    help="POST pages to new site (default: dry-run)")
    ap.add_argument("--limit",  type=int, default=config.PHASE2_LIMIT,
                    help="Max pages to process this run (0 = no limit)")
    ap.add_argument("--list",   action="store_true",
                    help="List the pages that would be processed, then stop (no AI calls, nothing written)")
    ap.add_argument("--type",   type=str, default=None,
                    help="Only process pages of this type (e.g. team, faq)")
    ap.add_argument("--url",    type=str, default=None,
                    help="Process a single page by its path")
    ap.add_argument("--force",  action="store_true",
                    help="Reprocess pages that already have a JSON")
    ap.add_argument("--overwrite", action="store_true",
                    help="Replace a page that is already built (default: only STUB or missing pages are written)")
    args = ap.parse_args()

    dry_run = not args.post

    log.info("=" * 65)
    log.info("6_rewrite_pages — Phase 2: Page rewriter")
    log.info("=" * 65)
    log.info(f"  New site:  {config.NEW_SITE_URL}")
    log.info(f"  Dry run:   {dry_run}")
    log.info(f"  Limit:     {args.limit or 'none'}")

    # ── Load pages ───────────────────────────────────────────────
    theme_context = ""
    if os.path.exists(DECISIONS_FILE):                       # only its theme notes are used when the exports exist
        old_pages, theme_context = load_pages_from_decisions(DECISIONS_FILE)
    if wp_paths.plan():
        pages = load_keepers()
    elif os.path.exists(DECISIONS_FILE):
        pages = old_pages
    elif os.path.exists(KEEPER_CSV):
        log.warning(f"  Input: {KEEPER_CSV} (legacy fallback)")
        pages = load_pages_from_csv(KEEPER_CSV)
    else:
        log.error("  No input found. Export ftj_navigation_map.csv from the dashboard first.")
        sys.exit(1)

    system_prompt = build_system_prompt(theme_context)
    money_edits = load_edits()
    if money_edits:
        log.info(f"  Money edits: {sum(len(v) for v in money_edits.values())} edits on {len(money_edits)} page(s)")

    # ── Load media map ───────────────────────────────────────────
    media_map = {}
    if os.path.exists(MEDIA_MAP_FILE):
        with open(MEDIA_MAP_FILE, encoding="utf-8") as f:
            media_map = json.load(f)
        log.info(f"  Media map: {len(media_map)} entries")

    # ── Filter ───────────────────────────────────────────────────
    os.makedirs(PAGES_DIR, exist_ok=True)
    todo = pages

    if args.url:
        target = args.url.rstrip("/")
        target = urlparse(target).path.rstrip("/")           # a full address or just the path
        todo = [p for p in pages if urlparse(p.get("url", "")).path.rstrip("/") == target] or [p for p in [page_from_extract(target)] if p]
        if not todo:
            log.error(f"No page found matching path '{args.url}'")
            sys.exit(1)

    if args.type:
        todo = [p for p in todo if p.get("page_type") == args.type]
        log.info(f"  Filtered to type '{args.type}': {len(todo)} pages")

    if not dry_run and not args.overwrite:                  # already built on the site: do not spend an AI call on it
        before = len(todo)
        todo = [p for p in todo
                if not (hit := wp_paths.find(wp_paths.planned_for(p.get("url", ""), p.get("target_path", ""))))
                or wp_paths.is_stub(hit)]
        if before - len(todo):
            log.info(f"  Skipping {before - len(todo)} pages already built on the site (--overwrite to redo)")

    if not args.force and dry_run:
        before = len(todo)
        todo = [p for p in todo
                if not os.path.exists(
                    os.path.join(PAGES_DIR,
                                 (p.get("new_slug") or slug_from_path_segment(p.get("url", ""))) + ".json")
                )]
        skipped = before - len(todo)
        if skipped:
            log.info(f"  Skipping {skipped} already-written pages (--force to redo)")

    # ── CRITICAL: sort shallowest first so parents post before children ──
    todo.sort(key=lambda p: path_depth(p.get("target_path") or p.get("url", "")))

    if args.limit and args.limit > 0:
        todo = todo[:args.limit]

    if not todo:
        log.info("Nothing to process.")
        sys.exit(0)

    if args.list:
        for p in todo:
            log.info(f"  {p.get('page_type', ''):14} {p.get('target_path') or urlparse(p['url']).path}")
        log.info(f"  {len(todo)} pages listed; nothing processed.")
        return

    log.info(f"\nProcessing {len(todo)} pages (shallowest first) …\n")

    ok = posted = failed = 0

    # exact-wording pages are built by 6i_qa_page.py, never by the model (--url and --force included)
    todo = [p for p in todo if urlparse(p.get("url", "")).path.rstrip("/") not in config.NO_AI_PAGES]

    for page in tqdm(todo, desc="Rewriting", unit="pg"):
        url       = page.get("url", "")
        title     = page.get("new_title") or page.get("title", url)
        fallback_slug = page.get("new_slug") or slug_from_path_segment(url)
        page_type = page.get("page_type", "generic")

        log.info(f"\n{'─'*55}")
        log.info(f"  [{page_type}] {title}")
        log.info(f"  {url}")

        # Fetch live content + images if not already populated
        if not page.get("body_text"):
            live_html = fetch_page_html(url)
            if live_html:
                live_html, page["gravity_forms"] = _strip_gravity_forms(live_html)
                if page["gravity_forms"]:
                    log.info(f"  Gravity form / map on the old page: {[(f['kind'], f['id']) for f in page['gravity_forms']]} (placeholder block will be added)")
                extracted = extract_content_from_html(live_html, url)
                page["body_text"] = extracted["body_text"]
                page["links"]     = extracted.get("links", [])
                page["headings"]  = extracted["headings"]
                if not page.get("image_urls"):
                    page["image_urls"] = extracted.get("image_urls", [])
                log.info(f"  Fetched {len(page['body_text'].split())} words, "
                         f"{len(page.get('image_urls', []))} images")
            else:
                log.warning(f"  Could not fetch {url} — content will be sparse")

        if getattr(config, "PAGE_MODE", "edit") == "edit" and page.get("body_text"):
            import page_fidelity as _pf
            page["body_text"] = _pf.strip_chrome_prefix(page["body_text"])    # old <title>, skip link, hero captions

        if not (page.get("body_text") or "").strip():     # nothing to edit (old site unreachable?): never write a page from nothing
            log.error("  ✗ no source text for this page (is alpha.local running?) - skipped")
            failed += 1
            continue

        # Ensure parent chain exists on WP before posting this page
        parent_id = ensure_parent_chain(url, dry_run, page.get("target_path", ""))

        # Hand-made money edits (data/06e_money_edits.json): swap the chosen sentences before the model sees them
        if money_edits:
            page["body_text"], n_applied, n_missed = apply_edits(url, page.get("body_text", ""), money_edits)
            if n_missed:                          # the sentence may span a [link](href) in the source text: retry link-aware
                import link_tools
                from money_edits import flex as _flex, norm as _mnorm
                for it in money_edits.get(_mnorm(url), []):
                    if it.get("original", "")[:80] in n_missed:
                        page["body_text"], ok_ = link_tools.apply_edit_through_links(
                            page["body_text"], it["original"], it.get("replacement", ""), _flex)
                        if ok_:
                            n_applied += 1
                            n_missed.remove(it["original"][:80])
            if n_applied or n_missed:
                log.info(f"  Money edits: {n_applied} applied, {len(n_missed)} not found in the source text")
            for m in n_missed:
                log.warning(f"    not found: '{m}'")

        # Roobrik survey widget this page showed on the old site (extract drops scripts): leave a token for it
        page["body_text"], rb_key = embeds.add_roobrik_token(url, page.get("body_text", ""))
        if rb_key:
            log.info(f"  Roobrik widget: {rb_key}")

        # Images the extract missed (and the whole photo album) come from the media discovery database
        disc_content, disc_gallery = page_discovered_images(url)
        for u in disc_content:
            if u not in page.get("image_urls", []):
                page.setdefault("image_urls", []).append(u)
        _gsrc = getattr(config, "PAGE_GALLERY_FROM", {}).get(urlparse(url).path.rstrip("/"))
        if _gsrc:                                  # this page shows the album of another old page (the live site's page has more photos)
            _c2, _g2 = page_discovered_images(config.SITE_URL.rstrip("/") + _gsrc)
            if _g2 or _c2:
                disc_gallery = _g2 or _c2
                log.info(f"  Photo gallery taken from {_gsrc}")
        gallery_html, n_gallery = gallery_block(disc_gallery, media_map)
        if n_gallery:
            page["gallery_note"] = n_gallery
            log.info(f"  Photo gallery: {n_gallery} photos (inserted as one gallery block)")

        prompt    = build_prompt(page, media_map)
        expected_text = page.get("body_text", "")      # approved edits already applied: the model should say only this
        _w = expected_text.split()
        if len(_w) > 3000:
            expected_text = " ".join(_w[:3000])
        edit_mode = getattr(config, "PAGE_MODE", "edit") == "edit"
        _temp = 0.1 if edit_mode else None
        rewritten, suggested_slug = call_anthropic(system_prompt, prompt, temperature=_temp,
                                                   max_tokens=(getattr(config, "PAGE_MAX_TOKENS", 8192) if edit_mode else None))
        truncated = []
        if edit_mode and rewritten:
            import page_fidelity as _pfb
            truncated = _pfb.balance_problems(rewritten)
            if truncated:
                log.error("  ✗ the model's answer is cut off or its markup is broken (" + "; ".join(truncated[:3]) + ") - page will be HELD")

        if not rewritten:
            log.error("  ✗ API returned nothing — skipping")
            failed += 1
            continue

        # Fidelity gate: did the model keep to the text it was given? See page_fidelity.py
        fidelity_held = False
        review_sentences = []
        try:
            import page_fidelity
            if edit_mode:      # pages are edited: put the source's words back, drop invented sentences, ask for omitted ones
                rewritten, fidelity, fidelity_held, _info = page_fidelity.enforce(
                    system_prompt, prompt, rewritten, expected_text,
                    lambda s, p_: call_anthropic(s, p_, temperature=0.1, max_tokens=getattr(config, "PAGE_MAX_TOKENS", 8192)), retries=getattr(config, "PAGE_EDIT_RETRIES", 1), log=log)
                fidelity["repair"] = _info
                review_sentences = list(_info.get("restored_omitted", []))
            else:
                fidelity = page_fidelity.check(expected_text, rewritten)
            page_fidelity.save(fallback_slug, fidelity)
            (log.warning if fidelity["severity"] in ("HIGH", "MEDIUM") else log.info)(
                f"  fidelity {page_fidelity.summary_line(fidelity)}" + ("   -> HELD (will not be posted)" if fidelity_held else ""))
            fidelity_short = {k: v for k, v in fidelity.items() if k != "detail"}
            if truncated:
                fidelity_held = True
                fidelity_short["truncated"] = truncated
        except Exception as e:                         # a gate bug must never stop a run
            log.warning(f"  fidelity check failed: {e}")
            fidelity_short = {}

        rewritten, rb_fallback = embeds.expand_roobrik(rewritten)
        if embeds.leftover_tokens(rewritten):
            log.warning("    a Roobrik token was left unexpanded - check the page")
        for k in rb_fallback:
            log.warning(f"    Roobrik '{k}': no code in the table (or ROOBRIK_MODE=placeholder) - placeholder block left")

        rewritten, _vids0 = sidebar_layout.shorten_video_buttons(rewritten, getattr(config, "VIDEO_LABEL_MAX", 28))   # first: the row-fit rule measures the short labels
        rewritten, btn_moved = sidebar_layout.consolidate_buttons(rewritten)
        if btn_moved:
            log.info(f"  Buttons moved to sidebar: {', '.join(btn_moved)}")
        rewritten, sb_moved = sidebar_layout.move_to_sidebar(rewritten)
        if sb_moved:
            log.info(f"  Moved to sidebar: {', '.join(sb_moved)}")

        rewritten, intro_mt = sidebar_layout.intro_media_text(rewritten)
        if intro_mt:
            log.info("  Short intro paragraph and picture placed side by side (media-text)")
        rewritten, hero_swapped = (rewritten, False) if intro_mt else sidebar_layout.hero_first(rewritten)
        if hero_swapped:
            log.info("  Opening picture moved above the intro paragraph (hero first)")

        from rewrite_utils import _alt_by_id
        rewritten, badge_added = sidebar_layout.ensure_badge(rewritten, page.get("image_urls", []), media_map, _alt_by_id())
        if badge_added:
            log.info("  Award badge was missing from the model's output: put back as the last sidebar block")

        if gallery_html:
            rewritten = insert_gallery(rewritten, gallery_html)

        if money_edits:                       # [[FTJ_BUTTON|...]] tokens -> real button blocks
            rewritten = expand_buttons(rewritten)
            rewritten, btn_moved2 = sidebar_layout.consolidate_buttons(rewritten)   # the pricing buttons only exist now
            if btn_moved2:
                log.info(f"  Buttons moved to sidebar (after money edits): {', '.join(btn_moved2)}")
            if leftover_tokens(rewritten):
                log.warning("    a pricing-button token was left unexpanded - check the page")

        page_links = page.get("links")
        if page_links is None:                       # body text came from the decisions file, not a live fetch
            import link_tools
            from bs4 import BeautifulSoup
            lh = fetch_page_html(url)
            page_links = link_tools.page_links(BeautifulSoup(lh, "lxml"), url) if lh else []
        rewritten, badge_linked = sidebar_layout.link_badge(rewritten, page_links)
        if badge_linked:
            log.info(f"  Award badge linked to {badge_linked}")
        import link_tools as _lt
        link_check = _lt.check(page_links, rewritten, url)
        if link_check["missing"] and getattr(config, "LINK_REPAIR", True):
            fixed = _lt.repair_missing(rewritten, link_check["missing"])
            if fixed != rewritten:
                rewritten = fixed
                log.info(f"  Links the model left out were added back as a 'Related links' list ({len(link_check['missing'])})")
                link_check["repaired"] = [l["abs"] for l in link_check["missing"] if l.get("text")]
        log.info(f"  Links: {link_check['source']} in the source, {link_check['output']} in the output, "
                 f"{len(link_check['missing'])} missing, {len(link_check['extra'])} not in the source")
        for l in link_check["missing"]:
            log.warning(f"    MISSING link: [{l['kind']}] {l['text'][:50]!r} -> {l['abs'][:90]}")
        for h in link_check["extra"]:
            log.info(f"    link not in the source (money-edit button, or the model added it): {h[:90]}")

        rewritten, vid_changed = sidebar_layout.shorten_video_buttons(rewritten, getattr(config, "VIDEO_LABEL_MAX", 28))
        for v in vid_changed:
            log.info(f"  Video button label shortened: {v}")
        rewritten, btn_moved3 = sidebar_layout.consolidate_buttons(rewritten)       # again: the repaired "Related links" now exist
        if btn_moved3:
            log.info(f"  Buttons moved to sidebar (links + related): {', '.join(btn_moved3)}")
        if getattr(config, "PARAGRAPH_MAX_SENTENCES", 0):
            rewritten, n_split = sidebar_layout.split_long_paragraphs(rewritten, config.PARAGRAPH_MAX_SENTENCES)
            if n_split:
                log.info(f"  Long paragraphs split (over {config.PARAGRAPH_MAX_SENTENCES} sentences): {n_split}")

        from rewrite_utils import swap_alpha_images
        rewritten, swapped, unresolved = swap_alpha_images(rewritten, media_map)
        if swapped:
            log.info(f"  Resized/thumbnail image URLs resolved to uploads: {len(swapped)}")
        for u in unresolved:
            log.warning(f"    image still on alpha.local (not in the media library): {u}")
        rewritten, n_dup_img = sidebar_layout.dedupe_gallery_images(rewritten)
        if n_dup_img:
            log.info(f"  Photos already in the album removed from the body: {n_dup_img}")
        if page.get("gravity_forms"):
            rewritten, n_forms = sidebar_layout.add_form_placeholders(rewritten, page["gravity_forms"])
            log.info(f"  Gravity form placeholder block(s) added: {n_forms}")

        page_videos = videos.capture(fetch_page_html(url) or "")     # not in the text the model sees; see videos.py
        if page_videos:
            rewritten, unplaced = videos.place(rewritten, page_videos)
            log.info(f"  Videos from the old page: {len(page_videos)} added as players")
            for v in unplaced:
                log.warning(f"    video put at the end (the text before it was not found): {v['url']}")
            if videos.missing(rewritten, page_videos):
                fidelity_held = True
                log.warning("  HELD: a video from the old page is missing from the output")

        if review_sentences and getattr(config, "PAGE_REVIEW_BLOCK", True):
            import html as _html
            items = "".join(f"<!-- wp:list-item --><li>{_html.escape(s)}</li><!-- /wp:list-item -->" for s in review_sentences)
            rewritten = rewritten.rstrip() + (
                '\n\n<!-- wp:group {"className":"ftj-review-note"} -->\n<div class="wp-block-group ftj-review-note">'
                '<!-- wp:heading {"level":3} --><h3 class="wp-block-heading">REVIEW ONLY: sentences the model left out and the code put back</h3><!-- /wp:heading -->'
                '<!-- wp:paragraph --><p>Each one is in the source text. Their placement above is a best guess: search the page for the start of a sentence to check where it landed. '
                'Visitors who are not logged in do not see this block; delete it when you are done.</p><!-- /wp:paragraph -->'
                f'<!-- wp:list --><ul class="wp-block-list">{items}</ul><!-- /wp:list --></div><!-- /wp:group -->')
            log.info(f"  Review block added: {len(review_sentences)} put-back sentence(s) listed at the bottom")

        new_slug = suggested_slug or fallback_slug
        if page.get("target_path"):          # a set target path pins the slug: its last segment
            new_slug = page["target_path"].strip("/").split("/")[-1]
        page["new_slug"] = new_slug
        log.info(f"  → /{new_slug}  (parent_id={parent_id})  ({len(rewritten.split())} words)")

        # Theme lint: flag anything the installed theme does not offer (retired classes, off-palette colors, an H1...)
        lint_issues = theme_lint.lint(rewritten)
        for sev, code, msg in lint_issues:
            (log.warning if sev == "error" else log.info)(f"    theme-lint {sev}: {msg}")

        result = {
            "url":               url,
            "new_slug":          new_slug,
            "new_title":         title,
            "page_type":         page_type,
            "layout_hint":       page.get("layout_hint", ""),
            "rewritten_content": rewritten,
            "image_urls":        page.get("image_urls", []),
            "parent_id":         parent_id,
            "target_path":       page.get("target_path", ""),
            "post_id":           None,
            "posted_at":         None,
            "model":             active_llm()[1],
            "provider":            active_llm()[0],
            "timestamp":         datetime.utcnow().isoformat() + "Z",
            "word_count_out":    len(rewritten.split()),
            "ai_slug":           suggested_slug,
            "lint":              [f"{sev}:{code}" for sev, code, _ in lint_issues],
            "link_check":        link_check,
            "fidelity":          fidelity_short,
            "fidelity_held":     fidelity_held,
            "videos":            len(page_videos),
            "page_mode":         getattr(config, "PAGE_MODE", "edit"),
        }

        saved_path = save_result(result)
        log.info(f"  Saved → {saved_path}")
        ok += 1

        if not dry_run and fidelity_held and getattr(config, "PAGE_HOLD_ON_FIDELITY", True):
            log.warning("  HELD: the page still differs from its source text; not posted. See data/06_fidelity/" + fallback_slug + ".json")
        elif not dry_run:
            post_id = post_to_new_site(page, rewritten, parent_id, args.overwrite)
            if post_id:
                result["post_id"]   = post_id
                result["posted_at"] = datetime.utcnow().isoformat() + "Z"
                save_result(result)
                posted += 1

        time.sleep(0.5)

    log.info(f"\n{'='*65}")
    log.info("Page rewrite complete")
    log.info(f"  Rewritten: {ok}")
    if not dry_run:
        log.info(f"  Posted:    {posted}")
    log.info(f"  Failed:    {failed}")
    if dry_run:
        log.info(f"\n  Dry-run — nothing posted. Run with --post when ready.")
    log.info("=" * 65)


if __name__ == "__main__":
    main()
