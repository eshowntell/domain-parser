#!/usr/bin/env python3
"""
6_rewrite.py  —  Phase 2: AI-assisted rewriting for SOLO BLOG POSTS.

For each blog post in the solo list:
  1. Reads data/06c_solo_blogs.json  (produced by 6c_prep_blogs.py)
     Falls back to ftj_keeper_list.csv if the JSON doesn't exist.
  2. Fetches rendered HTML from PHASE2_SOURCE_URL
  3. Sends content + context to the Anthropic API for rewriting
  4. Saves the result to data/06_rewrite/<slug>.json
  5. Optionally POSTs the rewritten post to ftj3.local as a WP *post* (not page)

Usage:
  python 6_rewrite.py                    # dry-run all solo blogs
  python 6_rewrite.py --post             # rewrite AND post to new site
  python 6_rewrite.py --post --limit 3   # smoke-test: rewrite + post 3
  python 6_rewrite.py --url /blog/slug   # single post by path
  python 6_rewrite.py --force            # reprocess already-written posts
  python 6_rewrite.py --source live      # pull from production instead of local

Outputs:
  data/06_rewrite/<slug>.json   — one file per rewritten post
"""

import argparse
import csv
import html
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
from utils import setup_logging
from rewrite_utils import (
    active_llm, active_model_label,
    call_anthropic, extract_content_from_html, fetch_page_html,
    source_url_for, slug_from_url, validate_content, map_image,
    format_image_lines, core_block_reference,
    page_discovered_images, gallery_block, insert_gallery, swap_alpha_images,
)
from money_edits import apply_edits, expand_buttons, leftover_tokens, load_edits
import link_tools
import sidebar_layout
import theme_lint
import page_fidelity
import wp_paths

log = setup_logging("6_rewrite")

# ── Paths ─────────────────────────────────────────────────────
SOLO_BLOGS_FILE = os.path.join(config.DATA_DIR, "06c_solo_blogs.json")  # preferred input
KEEPER_CSV      = config.PHASE2_KEEPER_CSV                               # legacy fallback
REWRITE_DIR     = config.PHASE2_REWRITE_DIR


# ╔══════════════════════════════════════════════════════════════╗
# ║  PROMPTS                                                     ║
# ╚══════════════════════════════════════════════════════════════╝

SYSTEM_PROMPT = f"""You are a content writer for Franke Tobey Jones (FTJ), a nonprofit \
senior living community at 5340 N Bristol St, Tacoma, WA 98407. You are helping migrate \
their website to a clean new WordPress build.

Your task: given source material from the old blog post, write a polished, improved version \
for the new site.

TONE
- Warm, clear, and welcoming — this audience is seniors and adult children making \
important housing decisions
- Confident but not salesy; informative but not clinical
- No keyword stuffing, no repetitive phrases, no filler

FORMAT
Begin your response with exactly one slug line, then the Gutenberg HTML.
The slug line must be the very first line, in this exact format:
  SLUG: your-short-slug-here

Then output only WordPress Gutenberg block HTML — no preamble, no explanation, no markdown fences.
Use these blocks:
{core_block_reference()}

RULES
- Do NOT include the post title as H1 — the theme renders that from the post title
- Do NOT include navigation, header, or footer content
- DO preserve all factual details exactly: addresses, phone numbers, names, dates, numbers
- Do not add facts, claims, statistics, names or numbers that are not in the source. Reword and reorganise freely; never invent.
- LINKS: the source text marks every hyperlink as [link text](address). Keep every one as <a href="address">link text</a> \
inside the sentence it was in. Do not add links that are not in the source.
- Never write a price or fee unless the source text has it; a [[FTJ_BUTTON|...]] token in the source stays exactly as written.
- Structure: opening paragraph (hook) → H2 for each main section, H3 for sub-points \
inside a section → closing paragraph. Never use H1. Conversational tone. No CTA button needed.
- If image_urls are provided in the user message, include them as wp:image blocks \
using the mapped new URLs. Place images where they naturally fit in the content flow.
- If a per-post note is provided, follow it precisely
- SLUG rules: 3-6 words, lowercase, hyphenated, no 'blog-' prefix, descriptive of the
  actual content topic.
  Good: spring-gardening-senior-center  Bad: plant-the-possibilities-spring-gardening-begins-at-ftj
- Output the SLUG line first, then ONLY the Gutenberg block HTML"""


# ╔══════════════════════════════════════════════════════════════╗
# ║  HELPERS                                                     ║
# ╚══════════════════════════════════════════════════════════════╝

# source_url_for, slug_from_url, fetch_page_html, extract_content_from_html
# → imported from rewrite_utils


def build_prompt(page: dict, live_content: dict | None, media_map: dict) -> str:
    title      = page.get("new_title") or page.get("title", "")
    old_url    = page.get("url", "")
    new_slug   = page.get("new_slug", "") or slug_from_url(old_url)
    note       = page.get("note", "")
    image_urls = page.get("image_urls", [])
    video_urls = page.get("video_urls", [])

    if live_content:
        body_text = live_content.get("body_text", "") or page.get("body_text", "")
        headings  = live_content.get("headings", []) or page.get("headings", [])
    else:
        body_text = page.get("body_text", "")
        headings  = page.get("headings", [])

    # headings from 6c_prep_blogs arrives as a raw string; normalise
    if isinstance(headings, str):
        headings = [{"level": "h2", "text": h.strip()} for h in headings.splitlines() if h.strip()]

    words = body_text.split()
    if len(words) > 3000:
        body_text = " ".join(words[:3000]) + " […]"

    lines = [
        f"PAGE:            {old_url}",
        f"NEW TITLE:       {title}",
        f"SUGGESTED SLUG (improve if too long): {new_slug}",
        f"CATEGORY:        {page.get('category', 'Uncategorized')}",
    ]
    if note:
        lines.append(f"\nPER-POST NOTE (follow this precisely):\n{note}")
    if headings:
        h_list = "\n".join(f"  [{h['level'].upper()}] {h['text']}" for h in headings[:20])
        lines.append(f"\nEXISTING HEADINGS (for structure reference):\n{h_list}")

    if image_urls:
        lines.append("\nIMAGE URLS — include as wp:image blocks using BOTH the URL and ID provided:")
        lines.extend(format_image_lines(image_urls, media_map or {}))

    if video_urls:
        lines.append("\nVIDEO / EMBED URLS:")
        for u in video_urls[:5]:
            lines.append(f"  {u}")

    lines.append(f"\nSOURCE CONTENT ({len(body_text.split())} words):\n{body_text}")
    lines.append("\nRemember: first line must be SLUG: your-slug-here, then the Gutenberg HTML.")
    return "\n".join(lines)


# call_anthropic → imported from rewrite_utils


_TRACK = re.compile(r"^(utm_.*|gclid|gbraid|wbraid|fbclid|gad_.*|landingreferrer|referrer_domain|rb_.*|roobrikutk|msclkid|mc_[ce]id)$", re.I)


def clean_tracking(url: str) -> str:
    """Drop advertising / tracking query parameters from an address. Long tracking strings are what a model most often garbles."""
    from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
    p = urlsplit(url)
    if not p.query:
        return url
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not _TRACK.match(k)]
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode(q), p.fragment))


def classify_category(title: str, body: str) -> str:
    """One short model call: which of the blog categories fits (config.CATEGORY_MAP names). Falls back to Uncategorized."""
    names = [n for n in config.CATEGORY_MAP if n != "Uncategorized"]
    prompt = (f"Blog post title: {title}\n\nStart of the post:\n{' '.join(body.split()[:220])}\n\n"
              "Which ONE category fits best? Choose exactly one of:\n" + "\n".join(f"- {n}" for n in names) +
              "\n\nAnswer with the category name only.")
    try:
        out, _ = call_anthropic("You label blog posts for a senior-living community. Answer with one category name only.", prompt,
                                max_tokens=20, temperature=0.0, extract_slug=False)
    except Exception as e:
        log.warning(f"    category call failed: {e}")
        return "Uncategorized"
    out = (out or "").strip().strip("-* \"'")
    for n in names:
        if n.lower() == out.lower() or n.lower() in out.lower():
            return n
    return "Uncategorized"


def finish_blog(rewritten: str, page: dict, src_links: list | None, body_text: str, media_map: dict) -> tuple[str, dict]:
    """Layout and safety steps shared with the page pipeline. Blogs may be reworded freely, so the fact check only warns."""
    info: dict = {}
    if getattr(config, "PHASE2_BLOG_MONEY", True):
        rewritten = expand_buttons(rewritten) if "[[FTJ_BUTTON" in rewritten else rewritten
        if leftover_tokens(rewritten):
            log.warning("    a pricing-button token was left unexpanded - check the post")
    rewritten, swapped, unresolved = swap_alpha_images(rewritten, media_map)
    if swapped:
        log.info(f"  Resized/thumbnail image URLs resolved to uploads: {len(swapped)}")
    for u in unresolved:
        log.warning(f"    image still on alpha.local (not in the media library): {u}")
    info["unresolved_images"] = unresolved

    # photo album from the discovery data (blogs with a NextGEN / gallery block)
    try:
        _content_imgs, gallery_imgs = page_discovered_images(page["url"])
    except Exception:
        gallery_imgs = []
    if gallery_imgs:
        g_html, n_g = gallery_block(gallery_imgs, media_map)
        if g_html:
            rewritten = insert_gallery(rewritten, g_html)
            log.info(f"  Photo gallery: {n_g} photos (inserted as one gallery block)")
    rewritten, n_dup = sidebar_layout.dedupe_gallery_images(rewritten)
    if n_dup:
        log.info(f"  Photos already in the album removed from the body: {n_dup}")

    # links: 1:1 check against the source; links the model dropped come back; dismissed pages are not linked
    if src_links is not None:
        chk = link_tools.check(src_links, rewritten, page["url"])
        if chk["missing"] and getattr(config, "LINK_REPAIR", True):
            fixed = link_tools.repair_missing(rewritten, chk["missing"])
            if fixed != rewritten:
                rewritten = fixed
                log.info(f"  Links the model left out were added back as a 'Related links' list ({len(chk['missing'])})")
        log.info(f"  Links: {chk['source']} in the source, {chk['output']} in the output, {len(chk['missing'])} missing, {len(chk['extra'])} not in the source")
        for l in chk["missing"]:
            log.warning(f"    MISSING link: [{l['kind']}] {l['text'][:50]!r} -> {l['abs'][:90]}")
        for h in chk["extra"]:                                   # a link the model invented: keep the words, drop the link
            if "wp-block-button" in rewritten and f'href="{h}"' in rewritten and 'wp-block-button__link' in rewritten[max(0, rewritten.find(f'href="{h}"') - 80): rewritten.find(f'href="{h}"')]:
                continue                                         # a button we added ourselves (repaired related link)
            new = re.sub(r'<a\b[^>]*href="%s"[^>]*>(.*?)</a>' % re.escape(h), r"\1", rewritten, flags=re.S)
            if new != rewritten:
                rewritten = new
                log.info(f"  Removed a link that is not in the source: {h[:80]}")
        info["link_check"] = {k: chk[k] for k in ("source", "output")} | {"missing": [l["abs"] for l in chk["missing"]]}
    rewritten, _vids = sidebar_layout.shorten_video_buttons(rewritten, getattr(config, "VIDEO_LABEL_MAX", 28))
    if getattr(config, "PARAGRAPH_MAX_SENTENCES", 0):
        rewritten, n_split = sidebar_layout.split_long_paragraphs(rewritten, config.PARAGRAPH_MAX_SENTENCES)
        if n_split:
            log.info(f"  Long paragraphs split (over {config.PARAGRAPH_MAX_SENTENCES} sentences): {n_split}")
    rewritten, _x = sidebar_layout.strip_stray_x(rewritten)

    # The first photo is the post's featured image (blog index cards). Blog posts use the theme's default hero banner, so the
    # photo stays in the body where the model put it.
    m_img = re.search(r"wp-image-(\d+)", rewritten)
    if m_img:
        info["featured_id"] = int(m_img.group(1))

    # fact check, warn-only (a blog may be reworded; a number, price, phone or e-mail that changes is what to look at)
    try:
        r = page_fidelity.check(body_text, rewritten)
        info["fidelity"] = {k: r[k] for k in r if k != "detail"}
        (log.warning if r["severity"] == "HIGH" else log.info)(f"  fact check (warn-only): {page_fidelity.summary_line(r)}")
    except Exception as e:
        log.warning(f"  fact check failed: {e}")
    for sev, code, msg in theme_lint.lint(rewritten):
        (log.warning if sev == "error" else log.info)(f"    theme-lint {sev}: {msg}")
    return rewritten, info


def wp_category_id(name: str) -> int:
    """The id of a category on the new site, created when it does not exist yet (cached)."""
    if name in _cat_cache:
        return _cat_cache[name]
    base = f"{config.NEW_SITE_URL.rstrip('/')}/wp-json/wp/v2/categories"
    auth = (config.NEW_WP_USERNAME, config.NEW_WP_APP_PASSWORD)
    cid = 1
    try:
        r = requests.get(base, params={"search": name, "per_page": 20}, auth=auth, timeout=20)
        hit = next((c for c in r.json() if html.unescape(c.get("name", "")).lower() == name.lower()), None) if r.ok else None
        if hit:
            cid = hit["id"]
        elif name != "Uncategorized":
            r = requests.post(base, json={"name": name}, auth=auth, timeout=20)
            if r.ok:
                cid = r.json()["id"]
            elif isinstance(r.json(), dict) and r.json().get("data", {}).get("term_id"):     # it already exists under another spelling
                cid = int(r.json()["data"]["term_id"])
    except Exception as e:
        log.warning(f"    category lookup failed for '{name}': {e}")
    _cat_cache[name] = cid
    return cid


_cat_cache: dict = {}


OVERWRITE = False          # --overwrite: replace posts that are already built, not only STUBs


def post_to_new_site(page: dict, rewritten_html: str) -> int | None:
    """POST a rewritten blog post to the new WP site via REST API.
    Always targets /wp-json/wp/v2/posts (not pages).
    """
    ok, reason = validate_content(rewritten_html)
    if not ok:
        log.error(f"    Refusing to post — {reason}")
        return None

    title    = page.get("new_title") or page.get("title", "Untitled")
    new_slug = page.get("new_slug", "").strip("/") or slug_from_url(page.get("url", ""))

    # Always strip any accidental 'blog-' prefix — WP blog posts don't need it
    new_slug = re.sub(r"^blog-", "", new_slug)

    # Category
    category_name = page.get("category") or "Uncategorized"
    category_id   = wp_category_id(category_name)

    # Date — WP requires ISO 8601: YYYY-MM-DDTHH:MM:SS
    # Prefer the original publish date; fall back to last-modified if unknown.
    original_date = (
        page.get("created", "") or page.get("date_created", "") or
        page.get("modified", "") or page.get("date_modified", "") or ""
    ).strip()
    # Normalise space-separated datetime to T-separated
    original_date = original_date.replace(" ", "T")
    # Bare date only → add midnight time
    if re.match(r"^\d{4}-\d{2}-\d{2}$", original_date):
        original_date = original_date + "T00:00:00"
    # Final validation — must match YYYY-MM-DDTHH:MM:SS
    if original_date and not re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", original_date):
        log.warning(f"    Ignoring unrecognised date format: '{original_date}'")
        original_date = ""

    # ── Always post as a WP post, never a page ────────────────
    endpoint = f"{config.NEW_SITE_URL.rstrip('/')}/wp-json/wp/v2/posts"

    payload = {
        "title":      title,
        "content":    rewritten_html,
        "status":     config.PHASE2_POST_STATUS,
        "slug":       new_slug,
        "categories": [category_id],
    }
    if original_date:
        payload["date"] = original_date
    if page.get("featured_id"):                                  # the first photo is the post's featured image (hero + blog index card)
        payload["featured_media"] = int(page["featured_id"])

    auth = (config.NEW_WP_USERNAME, config.NEW_WP_APP_PASSWORD)
    try:
        ex = requests.get(endpoint, params={"slug": new_slug, "status": "any", "context": "edit"}, auth=auth, timeout=20).json()
        if isinstance(ex, list) and ex:                         # already there: update in place, never a duplicate
            if not wp_paths.is_stub(ex[0]) and not OVERWRITE:
                log.warning(f"    NOT posted: {new_slug} is already a built post (ID {ex[0]['id']}); use --overwrite to replace it")
                return None
            endpoint = f"{endpoint}/{ex[0]['id']}"
    except Exception:
        pass
    try:
        resp = requests.post(
            endpoint,
            json=payload,
            auth=auth,
            timeout=30,
        )
        resp.raise_for_status()
        data    = resp.json()
        post_id = data.get("id")
        link    = data.get("link", f"/{new_slug}/")
        log.info(f"    → Posted  '{title}'  slug=/{new_slug}  (ID {post_id})  {link}")
        return post_id
    except requests.exceptions.HTTPError as e:
        log.error(f"    WP POST failed: {e} — {resp.text[:300]}")
    except Exception as e:
        log.error(f"    WP POST error: {e}")
    return None


def save_result(result: dict) -> str:
    os.makedirs(REWRITE_DIR, exist_ok=True)
    fname = slug_from_url(result["url"]) + ".json"
    path  = os.path.join(REWRITE_DIR, fname)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    return path


# ╔══════════════════════════════════════════════════════════════╗
# ║  INPUT LOADERS                                              ║
# ╚══════════════════════════════════════════════════════════════╝

def load_kept_blogs() -> list[dict]:
    """The new prep files: every blog post marked Keep in ftj_decisions.csv, its fixed new path from ftj_remap_map.csv
    (/community/blog/<slug>), and its title / dates from the extract. Merges are not used: each kept post stands alone."""
    dec_f, map_f = config.prep_file("ftj_decisions.csv"), config.prep_file("ftj_remap_map.csv")
    if not (os.path.exists(dec_f) and os.path.exists(map_f)):
        return []
    remap = {}
    with open(map_f, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            remap[(r.get("old_url") or "").strip().rstrip("/")] = r
    content = {}
    try:
        for x in json.load(open(os.path.join(config.DATA_DIR, "02_content.json"), encoding="utf-8")):
            content[x["url"].rstrip("/")] = x
    except Exception:
        pass
    # Your edited blog list (output/07_blog_list.csv): a post you removed from it is skipped, and a category you filled in wins
    chosen: dict = {}
    list_f = os.path.join(config.BASE_DIR, "output", "07_blog_list.csv")
    if os.path.exists(list_f):
        with open(list_f, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                u = (r.get("old_url") or "").strip().rstrip("/")
                if u:
                    cat_col = next((k for k in r if k.startswith("category")), "")
                    chosen[u] = {"category": (r.get(cat_col) or "").strip(), "group": (r.get("group (you fill in)") or "").strip()}
        log.info(f"  Blog list: {len(chosen)} posts in output/07_blog_list.csv (posts not in it are skipped)")
    pages = []
    with open(dec_f, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            url = (r.get("URL") or "").strip().rstrip("/")
            if chosen and url not in chosen:
                continue
            path = urlparse(url).path
            if (r.get("Decision") or "").strip().lower() != "keep" or not (path.startswith("/blog/") or path.startswith("/news/")):
                continue
            rm = remap.get(url, {})
            new_path = (rm.get("new_path") or "").strip()
            slug = new_path.rstrip("/").split("/")[-1] if new_path else slug_from_url(url)
            c = content.get(url, {})
            title = (rm.get("title") or r.get("Title") or c.get("title") or "").strip()
            pages.append({
                "url": url, "title": title, "new_title": title, "new_slug": slug, "target_path": new_path,
                "category": chosen.get(url, {}).get("category", ""), "group": chosen.get(url, {}).get("group", ""),
                "body_text": "", "headings": "", "image_urls": [], "video_urls": [],
                "created": c.get("date_created", ""), "modified": c.get("date_modified", ""),
                "note": (rm.get("note") or "").strip(), "type": "post",
            })
    log.info(f"  Loaded {len(pages)} kept blog posts from the decisions + remap exports")
    return pages


def load_solo_blogs() -> list[dict]:
    """
    Primary: read data/06c_solo_blogs.json (output of 6c_prep_blogs.py).
    These records already have: url, title, new_slug, category, body_text,
    image_urls, video_urls, headings.
    """
    with open(SOLO_BLOGS_FILE, encoding="utf-8") as f:
        records = json.load(f)
    log.info(f"  Loaded {len(records)} solo blog posts from {SOLO_BLOGS_FILE}")

    # Normalise field names to what the rest of this script expects
    pages = []
    for r in records:
        pages.append({
            "url":        r.get("url", "").rstrip("/"),
            "title":      r.get("title", ""),
            "new_title":  r.get("title", ""),
            "new_slug":   re.sub(r"^blog-", "", (r.get("new_slug") or "").strip("/")),
            "category":   r.get("category", "Uncategorized"),
            "body_text":  r.get("body_text", ""),
            "headings":   r.get("headings", ""),
            "image_urls": r.get("image_urls", []),
            "video_urls": r.get("video_urls", []),
            "created":    r.get("created", ""),
            "modified":   r.get("modified", ""),
            "note":       r.get("note", ""),
            # Always a post
            "type":       "post",
        })
    return pages


def load_keeper_csv() -> list[dict]:
    """
    Legacy fallback: read ftj_keeper_list.csv.
    Infers post vs page from URL path (/blog/ prefix).
    """
    if not os.path.exists(KEEPER_CSV):
        log.warning(f"  Keeper CSV not found: {KEEPER_CSV}")
        return []
    pages = []
    with open(KEEPER_CSV, encoding="utf-8-sig", newline="") as f:      # the dashboard exports UTF-8
        reader = csv.reader(f)
        for i, row in enumerate(reader):
            if i == 0 or not row:
                continue
            url      = row[0].strip().rstrip("/")
            category = row[6].strip() if len(row) > 6 else "Uncategorized"
            if not url:
                continue
            url_path = urlparse(url).path
            is_post  = url_path.startswith("/blog/") or url_path.startswith("/news/")
            pages.append({
                "url":        url,
                "title":      "",
                "new_title":  "",
                "new_slug":   slug_from_url(url),
                "category":   category,
                "body_text":  "",
                "headings":   [],
                "image_urls": [],
                "video_urls": [],
                "created":    "",
                "modified":   "",
                "note":       "",
                "type":       "post" if is_post else "page",
            })
    log.info(f"  Loaded {len(pages)} records from keeper CSV (fallback)")
    return pages


# ╔══════════════════════════════════════════════════════════════╗
# ║  MAIN                                                        ║
# ╚══════════════════════════════════════════════════════════════╝

def main():
    parser = argparse.ArgumentParser(description="Phase 2: AI blog post rewriter")
    parser.add_argument("--post",   action="store_true",
                        help="POST rewritten posts to the new site (default: dry-run)")
    parser.add_argument("--limit",  type=int, default=config.PHASE2_LIMIT,
                        help="Max posts to process this run (0 = no limit)")
    parser.add_argument("--force",  action="store_true",
                        help="Reprocess posts that already have a rewrite JSON")
    parser.add_argument("--url",    type=str, default=None,
                        help="Process a single post by its path (e.g. /blog/my-post)")
    parser.add_argument("--source", choices=["local", "live"], default=None,
                        help="Override source: 'local' = PHASE2_SOURCE_URL, 'live' = production")
    parser.add_argument("--overwrite", action="store_true",
                        help="Replace a post that is already built (default: only STUB or missing posts are written)")
    args = parser.parse_args()
    global OVERWRITE
    OVERWRITE = args.overwrite

    source_base = config.SITE_URL if args.source == "live" else config.PHASE2_SOURCE_URL
    dry_run = not args.post

    log.info("=" * 65)
    log.info("STEP 6 — Phase 2: AI blog post rewriter")
    log.info("=" * 65)
    log.info(f"  Source:   {source_base}")
    log.info(f"  New site: {config.NEW_SITE_URL}")
    log.info(f"  Model:    {active_model_label()}")
    log.info(f"  Dry run:  {dry_run}  (pass --post to write to new site)")
    log.info(f"  Limit:    {args.limit or 'none'}")

    # ── Load pages ────────────────────────────────────────────
    todo = load_kept_blogs()
    if todo:
        pass
    elif os.path.exists(SOLO_BLOGS_FILE):
        todo = load_solo_blogs()
    else:
        log.warning(f"  {SOLO_BLOGS_FILE} not found — falling back to keeper CSV")
        todo = load_keeper_csv()

    if not todo:
        log.error("No blog posts to process. Run 6c_prep_blogs.py first.")
        sys.exit(1)

    # ── Load media map ────────────────────────────────────────
    media_map_path = os.path.join(config.DATA_DIR, "06_media_map.json")
    media_map = {}
    if os.path.exists(media_map_path):
        with open(media_map_path, encoding="utf-8") as f:
            media_map = json.load(f)
        log.info(f"  Media map: {len(media_map)} entries loaded")
    else:
        log.warning("  No media map found — images will use original URLs without IDs")

    # ── Skip posts consumed by 6c_combine.py ─────────────────
    consumed_path = os.path.join(config.DATA_DIR, "06c_consumed.json")
    if os.path.exists(consumed_path):
        with open(consumed_path, encoding="utf-8") as f:
            consumed = set(json.load(f))
        before = len(todo)
        todo = [p for p in todo if p.get("url", "").rstrip("/") not in consumed]
        skipped = before - len(todo)
        if skipped:
            log.info(f"  Skipping {skipped} posts already merged by 6c_combine.py")

    # ── Filter to single URL if requested ────────────────────
    if args.url:
        target = args.url.rstrip("/")
        todo = [p for p in todo if urlparse(p.get("url","")).path.rstrip("/") == target]
        if not todo:
            log.error(f"No post found matching path '{args.url}'")
            sys.exit(1)

    # ── Skip already-done posts unless --force ────────────────
    os.makedirs(REWRITE_DIR, exist_ok=True)
    if not args.force:
        before = len(todo)
        todo = [p for p in todo
                if not os.path.exists(
                    os.path.join(REWRITE_DIR, slug_from_url(p.get("url","")) + ".json")
                )]
        skipped = before - len(todo)
        if skipped:
            log.info(f"  Skipping {skipped} already-rewritten posts (use --force to redo)")

    # ── Apply limit ───────────────────────────────────────────
    if args.limit and args.limit > 0:
        todo = todo[:args.limit]

    if not todo:
        log.info("Nothing to process.")
        sys.exit(0)

    log.info(f"\nProcessing {len(todo)} blog posts …\n")

    money_edits = load_edits()
    ok = posted = failed = 0

    for page in tqdm(todo, desc="Rewriting", unit="post"):
        url   = page.get("url", "")
        title = page.get("new_title") or page.get("title", url)

        log.info(f"\n{'─'*55}")
        log.info(f"  {title}")
        log.info(f"  {url}")

        # 1. Fetch live/local content (supplements pre-extracted body_text if available)
        fetch_url    = source_url_for(url, source_base)
        live_html    = fetch_page_html(fetch_url)
        live_content = None
        if live_html:
            live_html = re.sub(r'<a[^>]*id="illdp-close-button"[^>]*>.*?</a>', "", live_html, flags=re.S)   # lightbox plugin's close "x"
            live_content = extract_content_from_html(live_html, headings_as_str=True, keep_links=True, page_url=url)
            log.info(f"  Fetched {len(live_content['body_text'].split())} words from {fetch_url}")
            # the old blog sidebar's category list and the lightbox "x" were extracted as text: they are not part of the post
            bt = re.sub(r"(?:\s*\[[^\]]*\]\(https?://[^)]*/(?:blog/)?(?:category|tag)/[^)]*\))+", " ", live_content["body_text"])
            live_content["body_text"] = re.sub(r"\s+[xX]\s*$", "", bt).strip()
            live_content["body_text"] = re.sub(r"\]\((https?://[^)\s]+)\)", lambda m: "](" + clean_tracking(m.group(1)) + ")", live_content["body_text"])
            for l in live_content.get("links", []):
                l["abs"] = clean_tracking(l["abs"]); l["href"] = clean_tracking(l["href"])
            live_content["links"] = [l for l in live_content.get("links", [])
                                     if "/category/" not in l["abs"] and "/tag/" not in l["abs"]]
            if not page.get("image_urls"):
                page["image_urls"] = live_content.get("image_urls", [])
        else:
            log.warning(f"  Could not fetch {fetch_url} — using pre-extracted content")
        if live_content and live_content.get("body_text") and money_edits:        # approved money / text edits, same as pages
            live_content["body_text"], n_applied, n_missed = apply_edits(url, live_content["body_text"], money_edits)
            if n_applied or n_missed:
                log.info(f"  Money/text edits: {n_applied} applied, {len(n_missed)} not found")
        if not ((live_content or {}).get("body_text") or page.get("body_text") or "").strip():
            log.error("  ✗ no source text for this post (is alpha.local running?) - skipped")
            failed += 1
            continue

        # 2. Build prompt and call API
        prompt = build_prompt(page, live_content, media_map)
        log.info(f"  Calling {active_model_label()} …")
        rewritten, suggested_slug = call_anthropic(SYSTEM_PROMPT, prompt)

        if not rewritten:
            log.error("  ✗ API returned nothing — skipping")
            failed += 1
            continue
        for _try in range(2):                                   # a cut-off or broken answer: ask once more, then hold the post
            bad = page_fidelity.balance_problems(rewritten)
            if not bad:
                break
            log.warning(f"  answer has broken markup ({'; '.join(bad[:3])}) - asking again")
            again, _s = call_anthropic(SYSTEM_PROMPT, prompt)
            if again:
                rewritten = again
        held = bool(page_fidelity.balance_problems(rewritten))
        if held:
            log.error("  ✗ markup still broken after a retry: HELD (saved, not posted)")

        # 3. Final slug: the remap's fixed path wins; the model's suggestion only when the remap has none
        fallback_slug = page.get("new_slug", "") or slug_from_url(url)
        new_slug = re.sub(r"^blog-", "", (fallback_slug if page.get("target_path") else (suggested_slug or fallback_slug)).strip("/"))
        page["new_slug"] = new_slug
        log.info(f"  → /{new_slug}  ({len(rewritten.split())} words)")

        body_src = (live_content or {}).get("body_text") or page.get("body_text", "")
        rewritten, fin = finish_blog(rewritten, page, (live_content or {}).get("links"), body_src, media_map)
        page["featured_id"] = fin.get("featured_id")
        if not page.get("category"):
            page["category"] = classify_category(title, body_src)
            log.info(f"  Category: {page['category']}")

        # 4. Build result record
        result = {
            "url":               url,
            "new_slug":          new_slug,
            "new_title":         title,
            "category":          page.get("category", "Uncategorized"),
            "rewritten_content": rewritten,
            "image_urls":        page.get("image_urls", []),
            "video_urls":        page.get("video_urls", []),
            "source_fetched":    bool(live_html),
            "fetch_url":         fetch_url,
            "post_id":           None,
            "posted_at":         None,
            "model":             active_llm()[1],
            "provider":            active_llm()[0],
            "timestamp":         datetime.utcnow().isoformat() + "Z",
            "word_count_in":     len((live_content or {}).get("body_text","").split()),
            "word_count_out":    len(rewritten.split()),
            "ai_slug":           suggested_slug,
            "created":           page.get("created", ""),
            "target_path":       page.get("target_path", ""),
            **fin,
        }

        # 5. Save JSON
        saved_path = save_result(result)
        log.info(f"  Saved → {saved_path}")
        ok += 1

        # 6. POST to new site as a WP post
        if held:
            result["held"] = True                                # broken markup: never posted
        if not dry_run and not held:
            post_id = post_to_new_site(page, rewritten)
            if post_id:
                result["post_id"]   = post_id
                result["posted_at"] = datetime.utcnow().isoformat() + "Z"
                save_result(result)
                posted += 1

        time.sleep(0.5)

    # ── Summary ───────────────────────────────────────────────
    log.info(f"\n{'='*65}")
    log.info("Blog rewrite complete")
    log.info(f"  Rewritten: {ok}")
    if not dry_run:
        log.info(f"  Posted:    {posted}")
    log.info(f"  Failed:    {failed}")
    log.info(f"  Output:    {REWRITE_DIR}/")
    if dry_run:
        log.info(f"\n  Dry-run mode — nothing posted to {config.NEW_SITE_URL}")
        log.info(f"  Review the JSON files, then rerun with --post when ready.")
    log.info("=" * 65)


if __name__ == "__main__":
    main()
