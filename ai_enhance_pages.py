#!/usr/bin/env python3
"""
ai_enhance_pages.py  —  Add an AI-friendly question heading (H2) + direct answer to page JSONs.

The theme prints the page title as the page's ONE H1, so the question is an H2 (decided 2026-12-15; config
AI_QUESTION_HEADING_LEVEL). The answer is a short paragraph directly under it, near the top of the page.

Reads every JSON from a source folder (06_pages/), sends the page text (sidebar blocks, scripts and tags
stripped) to the LLM with a prompt to prepend a natural-language question heading and a 2-3 sentence direct
answer, then saves the enhanced JSON to a new folder (06_pages_ai/) with the same filename.

Pages that don't benefit (thank-you, payment, form-only, RSVP) are copied as-is
with a note, so the output folder is always complete.

USAGE
─────
  python ai_enhance_pages.py
  python ai_enhance_pages.py --src data/06_pages --out data/06_pages_ai
  python ai_enhance_pages.py --slug memory-care   # single page by slug
  python ai_enhance_pages.py --dry-run            # preview without API calls

SKIP TYPES  (copied unchanged)
────────────────────────────────
  Pages with these layout_hints or page_types are skipped:
    layout_hint: contact-page, form-page, payment-page, thank-you
    new_slug ending in: thank-you, payment, rsvp, sign-up, registration
    word_count_out < 80  (basically empty pages)
"""

import argparse
import glob
import json
import os
import sys
import time

import requests

sys.path.insert(0, os.path.dirname(__file__))
import config
from rewrite_utils import llm_complete, count_h1, active_llm
from utils import setup_logging

log = setup_logging("ai_enhance_pages")

# ── Config ────────────────────────────────────────────────────────────────────
SRC_DIR  = getattr(config, "PAGES_DIR",
                   os.path.join(os.path.dirname(__file__), "data", "06_pages"))
OUT_DIR  = getattr(config, "PAGES_AI_DIR",
                   os.path.join(os.path.dirname(__file__), "data", "06_pages_ai"))

MAX_TOKENS        = 1500
HEADING_LEVEL     = int(getattr(config, "AI_QUESTION_HEADING_LEVEL", 2))   # 2 = H2 (the theme owns the H1)

# Slugs/hints that indicate form/utility pages — skip AI enhancement
SKIP_HINTS = {"contact-page", "form-page", "payment-page", "thank-you-page"}
SKIP_SLUG_SUFFIXES = (
    "thank-you", "payment", "rsvp", "sign-up",
    "registration", "sitemap", "test-"
)
SKIP_MIN_WORDS = 80


# ── Helpers ───────────────────────────────────────────────────────────────────

from urllib.parse import urlparse


def should_skip(page: dict) -> tuple[bool, str]:
    if urlparse(page.get("url", "")).path.rstrip("/") in config.NO_AI_PAGES:
        return True, "exact wording required (config.NO_AI_PAGES)"
    hint  = (page.get("layout_hint") or "").lower()
    slug  = (page.get("new_slug") or "").lower()
    words = page.get("word_count_out", 0)
    ptype = (page.get("page_type") or "").lower()

    if hint in SKIP_HINTS:
        return True, f"layout_hint={hint}"
    if any(slug.endswith(s) for s in SKIP_SLUG_SUFFIXES):
        return True, f"slug ends with skip suffix"
    if words < SKIP_MIN_WORDS:
        return True, f"word_count={words} (too short)"
    return False, ""


def strip_wp_blocks(content: str) -> str:
    """Page text for the AI: sidebar blocks, scripts and styles removed first, then tags and block comments."""
    import re
    content = re.sub(r"<!--\s*wp:ftj/sidebar-content\b.*?<!--\s*/wp:ftj/sidebar-content\s*-->", " ", content, flags=re.S)
    content = re.sub(r"<(script|style)\b.*?</\1>", " ", content, flags=re.S | re.I)
    content = re.sub(r"<!-- /?wp:[^>]+ -->", "", content)
    content = re.sub(r"<[^>]+>", " ", content)
    content = re.sub(r"\s+", " ", content).strip()
    return content[:3000]  # cap input length


def build_prompt(page: dict) -> str:
    title    = page.get("new_title", "")
    slug     = page.get("new_slug", "")
    ptype    = page.get("page_type", "")
    hint     = page.get("layout_hint", "")
    content  = strip_wp_blocks(page.get("rewritten_content", ""))
    tag      = f"h{HEADING_LEVEL}"
    attr     = "" if HEADING_LEVEL == 2 else f' {{"level":{HEADING_LEVEL}}}'

    return f"""You are helping optimize a WordPress page for AI answer engines (ChatGPT, Perplexity, Google AI Overviews).

PAGE DETAILS
  Title (already shown as the page's H1; do not repeat it): {title}
  Slug: {slug}
  Page type: {ptype}

PAGE TEXT (stripped):
{content}

TASK
Write a question heading and a direct answer for the top of this page. Return ONLY the two WordPress blocks below, nothing else:

1. A heading block with a natural-language question.
   - Base it on the page title and what a person would actually search to find this page
   - Vary the wording across pages; do not reuse one template ("What is ... at Franke Tobey Jones?") for everything
   - For FAQ pages use the most common question answered on the page
   - Keep it under 12 words

2. A paragraph block (class "ai-summary") with a 2-3 sentence direct answer.
   - Answer the question directly and completely, using only facts that are in the page text
   - Put the answer in NEW words; do not copy sentences from the page's own introduction
   - Do NOT include prices, dollar amounts or phone numbers
   - Do NOT start with "Franke Tobey Jones"; vary the opening
   - Keep it under 60 words

FORMAT your response as exactly these two blocks and nothing else:
<!-- wp:heading{attr} -->
<{tag} class="wp-block-heading">YOUR QUESTION HERE</{tag}>
<!-- /wp:heading -->

<!-- wp:paragraph {{"className":"ai-summary"}} -->
<p class="ai-summary">YOUR ANSWER HERE</p>
<!-- /wp:paragraph -->"""


def fix_heading_level(blocks: str) -> str:
    """Safety net: whatever the model returns, force the question heading to the configured level."""
    import re
    tag = f"h{HEADING_LEVEL}"
    blocks = re.sub(r"<(/?)h[1-6]\b", lambda m: f"<{m.group(1)}{tag}", blocks)
    blocks = re.sub(r'<!-- wp:heading\s*\{[^}]*"level"\s*:\s*\d[^}]*\}\s*-->',
                    "<!-- wp:heading -->" if HEADING_LEVEL == 2 else f'<!-- wp:heading {{"level":{HEADING_LEVEL}}} -->', blocks)
    return blocks


def call_claude(prompt: str) -> str | None:
    text, _ = llm_complete(
        "", prompt, task="enhance",
        max_tokens=MAX_TOKENS, extract_slug=False,
    )
    return text


def prepend_to_content(original_content: str, ai_intro: str) -> str:
    """Prepend the AI intro blocks before the existing content."""
    return ai_intro + "\n\n" + original_content


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(description="Add AI-friendly intro to page JSONs")
    ap.add_argument("--src",     default=SRC_DIR,
                    help=f"Source folder of page JSONs (default: {SRC_DIR})")
    ap.add_argument("--out",     default=OUT_DIR,
                    help=f"Output folder (default: {OUT_DIR})")
    ap.add_argument("--slug",    default="",
                    help="Process a single page by slug")
    ap.add_argument("--dry-run", action="store_true",
                    help="Preview prompts without making API calls")
    args = ap.parse_args()

    log.info("=" * 65)
    log.info("ai_enhance_pages — Add AI-friendly intros to page JSONs")
    if args.dry_run:
        log.info("  *** DRY RUN — no API calls or files written ***")
    log.info("=" * 65)
    log.info(f"  Source: {args.src}")
    log.info(f"  Output: {args.out}")

    if not os.path.exists(args.src):
        log.error(f"  Source folder not found: {args.src}")
        sys.exit(1)

    files = sorted(glob.glob(os.path.join(args.src, "*.json")))
    if args.slug:
        files = [f for f in files if os.path.basename(f) == f"{args.slug}.json"]
        if not files:
            log.error(f"  No file found for slug: {args.slug}")
            sys.exit(1)

    log.info(f"  {len(files)} JSON files found\n")
    os.makedirs(args.out, exist_ok=True)

    enhanced = skipped = failed = 0
    h1_multi, h1_theme_double = [], []   # double-H1 gate

    for i, filepath in enumerate(files, 1):
        filename = os.path.basename(filepath)
        slug     = filename.replace(".json", "")

        with open(filepath, encoding="utf-8") as f:
            page = json.load(f)

        out_path = os.path.join(args.out, filename)

        # Check if should skip
        skip, reason = should_skip(page)
        if skip:
            log.info(f"  [{i}/{len(files)}] SKIP  {slug}  ({reason})")
            # Copy as-is with a note
            page["ai_enhanced"] = False
            page["ai_skip_reason"] = reason
            if not args.dry_run:
                with open(out_path, "w", encoding="utf-8") as f:
                    json.dump(page, f, indent=2, ensure_ascii=False)
            skipped += 1
            continue

        log.info(f"  [{i}/{len(files)}] ENHANCE  {slug}")

        if args.dry_run:
            prompt = build_prompt(page)
            log.info(f"    H1 would be generated for: {page.get('new_title','')}")
            log.info(f"    Prompt length: {len(prompt)} chars")
            enhanced += 1
            continue

        # Call Claude
        prompt   = build_prompt(page)
        ai_intro = call_claude(prompt)

        if not ai_intro:
            log.warning(f"    API returned nothing — copying original")
            page["ai_enhanced"] = False
            page["ai_skip_reason"] = "api_error"
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(page, f, indent=2, ensure_ascii=False)
            failed += 1
            continue

        # Validate we got the expected blocks
        if "wp:heading" not in ai_intro or "wp:paragraph" not in ai_intro:
            log.warning(f"    Unexpected API response format — copying original")
            log.warning(f"    Got: {ai_intro[:100]}")
            page["ai_enhanced"] = False
            page["ai_skip_reason"] = "bad_response_format"
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(page, f, indent=2, ensure_ascii=False)
            failed += 1
            continue

        ai_intro = fix_heading_level(ai_intro)

        # Prepend intro to content
        page["rewritten_content"] = prepend_to_content(
            page.get("rewritten_content", ""), ai_intro
        )
        page["ai_enhanced"]   = True
        page["ai_intro"]      = ai_intro
        page["ai_enhance_provider"], page["ai_enhance_model"] = active_llm("enhance")
        n_h1 = count_h1(page["rewritten_content"])
        page["h1_count_in_content"] = n_h1
        if n_h1 > 1:
            log.warning(f"    ⚠ {n_h1} H1 headings in this page's content (neither the rewrite nor enhance should add any)")
            h1_multi.append(slug)
        if n_h1 >= 1 and getattr(config, "THEME_RENDERS_TITLE_H1", True):
            h1_theme_double.append(slug)
        page["word_count_out"] = page.get("word_count_out", 0) + len(ai_intro.split())

        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(page, f, indent=2, ensure_ascii=False)

        log.info(f"    ✓ intro added")
        enhanced += 1
        time.sleep(0.3)  # rate limit buffer

    log.info(f"\n  Enhanced: {enhanced}  Skipped: {skipped}  Failed: {failed}")
    if h1_multi:
        log.warning(f"\n  ⚠ DOUBLE-H1 GATE: {len(h1_multi)} page(s) have 2+ H1s inside the content itself "
                    f"(definite problem, independent of theme): {h1_multi[:10]}{' …' if len(h1_multi) > 10 else ''}")
    if h1_theme_double:
        log.warning(f"\n  ⚠ DOUBLE-H1 GATE: {len(h1_theme_double)} enhanced page(s) now carry an H1 in the content, and "
                    f"config.THEME_RENDERS_TITLE_H1 is True (the theme renders the page title as an H1) — those pages "
                    f"will show TWO H1s.")
        log.warning("    Decide: demote the AI heading to H2, or set THEME_RENDERS_TITLE_H1 = False if the new theme "
                    "does not render the title as an h1. Then confirm on a rendered page (view source: exactly one <h1>).")
    log.info(f"  Output → {args.out}")
    log.info("  Done.")


if __name__ == "__main__":
    main()
