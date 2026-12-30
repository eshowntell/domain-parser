"""
8b_enhance_live.py - enhance what is on the new site NOW (after every build step and hand edit), never an older saved copy.

    python 8b_enhance_live.py                     # draft missing or too long descriptions into output/08_yoast.csv
    python 8b_enhance_live.py --intro             # preview the question heading + answer; nothing written
    python 8b_enhance_live.py --intro --apply     # put them at the top of those pages
    --limit N (default config.PHASE2_LIMIT; 0 = all)

The only change ever made to a page is adding the two intro blocks above its current content; everything else is left
as it is, and a page that already has them is skipped. Descriptions are written to a list for review, not to the site.
Question-and-answer pages (config.NO_AI_PAGES) get no AI text: their description is their own first paragraph.
Run 8a_yoast_review.py first: it says which pages already have a description to carry over.
"""
import argparse
import html
import importlib
import json
import os
import re

import requests

import config
import wp_paths
from rewrite_utils import llm_complete

enhance = importlib.import_module("ai_enhance_pages")          # the prompt for the intro
AUTH = (config.NEW_WP_USERNAME, config.NEW_WP_APP_PASSWORD)
WP = config.NEW_SITE_URL.rstrip("/") + "/wp-json/wp/v2"
yoast = importlib.import_module("8a_yoast_review")            # the review list the drafts go into
MAX_CHARS = config.META_DESCRIPTION_MAX
BANNED = re.compile(r"\$\s?\d|\(?\b\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b|community fee", re.I)


def built():
    """planned address -> page or post that has content."""
    items = {p.rstrip("/").lower() or "/": i for p, i in wp_paths.index().items()}
    items.update({f"/community/blog/{i['slug']}": i for i in wp_paths.all_items("posts")})
    return {p: i for p, i in items.items() if not wp_paths.is_stub(i)}


def plain(content):
    return " ".join(html.unescape(enhance.strip_wp_blocks(content)).split())


def first_words(content):
    """The page's own first paragraph, cut at a word."""
    paragraphs = [" ".join(html.unescape(re.sub(r"<[^>]+>", " ", p)).split())
                  for p in re.findall(r"<p[^>]*>(.*?)</p>", content, re.S)]
    text = next((p for p in paragraphs if len(p) > 60), "")
    if len(text) <= MAX_CHARS:
        return text
    cut = text[:MAX_CHARS + 1]
    end = max(cut.rfind(mark) for mark in (". ", "? ", "! "))          # whole sentences where one fits
    return cut[:end + 1] if end > 0 else text[:MAX_CHARS].rsplit(" ", 1)[0].rstrip(",;:")


def describe(title, content, old=""):
    """A description within the limit; with old, a shorter version of that one."""
    prompt = (f"Write the meta description for this web page.\n\nTITLE: {title}\n\nPAGE TEXT:\n{plain(content)}\n\n"
              f"One or two sentences, {MAX_CHARS} characters at most. Use only facts in the page text. No prices, dollar "
              "amounts or phone numbers. No quotation marks. Reply with the description only.")
    if old:
        prompt += f"\n\nThe current description is too long. Shorten it and keep its meaning:\n{old}"
    for _ in range(3):
        text, _info = llm_complete("", prompt, task="enhance", max_tokens=300, extract_slug=False)
        text = " ".join((text or "").split()).strip('"')
        if len(text) <= MAX_CHARS:
            break
        prompt += f"\n\nThat was {len(text)} characters. Make it shorter than {MAX_CHARS}."
    return text


def descriptions(items, limit):
    if not os.path.exists(yoast.CACHE):
        raise SystemExit("run 8a_yoast_review.py first")
    rows = yoast.write_list()                                     # picks up your edits first
    old = {r["address"]: r["old_description"] for r in yoast.load(yoast.CACHE, [])}
    drafts = yoast.load(yoast.DRAFTS, {})
    todo = [r["address"] for r in rows
            if not r["description"] and r["from"] != "your edit" and r["address"] not in drafts
            and r["address"].rstrip("/").lower() in items]
    todo.sort(key=lambda p: not old.get(p))                       # too long ones first
    batch = todo[:limit] if limit else todo
    for path in batch:
        item = items[path.rstrip("/").lower()]
        content = item["content"]["raw"]
        exact = any(path == new for new in config.NO_AI_PAGES.values())
        text = first_words(content) if exact else describe(item["title"]["raw"], content, old.get(path, ""))
        check = "; ".join(n for n, bad in (("empty", not text), ("too long", len(text) > MAX_CHARS),
                                           ("price, phone or fee", bool(BANNED.search(text)))) if bad)
        source = "page's own words" if exact else "AI, shortened" if old.get(path) else "AI"
        drafts[path] = {"text": text, "source": source, "check": check}
        print(f"  {path}\n      {text}" + (f"   <-- {check}" if check else ""))
    with open(yoast.DRAFTS, "w", encoding="utf-8") as f:
        json.dump(drafts, f, indent=1, ensure_ascii=False)
    yoast.write_list()
    print(f"{len(batch)} drafted, {len(todo) - len(batch)} built pages still to draft")
    print(f"REVIEW {yoast.review_file.path_of(yoast.NAME)}, edit it, then: python run.py yoast-write")


def intros(items, limit, apply):
    exact = set(config.NO_AI_PAGES.values())
    count = 0
    for path, item in sorted(items.items()):
        content = item["content"]["raw"]
        if limit and count >= limit:
            break
        if item.get("type") != "page" or path in exact or "ai-summary" in content:
            continue
        page = {"new_title": item["title"]["raw"], "new_slug": item["slug"], "rewritten_content": content,
                "word_count_out": len(plain(content).split())}
        if enhance.should_skip(page)[0]:
            continue
        block = enhance.call_claude(enhance.build_prompt(page))
        if not block or "wp:heading" not in block or "ai-summary" not in block or BANNED.search(block):
            print(f"  {path}: the answer was not usable, page left as it is")
            continue
        block = enhance.fix_heading_level(block.strip())
        count += 1
        print(f"  {path}\n      " + " | ".join(" ".join(t.split()) for t in re.findall(r">([^<>]+)</(?:h\d|p)>", block)))
        if not apply:
            continue
        backup = os.path.join(config.DATA_DIR, "08b_backup")
        os.makedirs(backup, exist_ok=True)
        with open(os.path.join(backup, f"{item['id']}.html"), "w", encoding="utf-8", newline="") as f:
            f.write(content)
        requests.post(f"{WP}/pages/{item['id']}", json={"content": enhance.prepend_to_content(content, block)},
                      auth=AUTH, timeout=120).raise_for_status()
    print(f"{count} page(s) {'updated' if apply else 'previewed, nothing written'}")


def main():
    ap = argparse.ArgumentParser(description="Enhance the current drafts")
    ap.add_argument("--intro", action="store_true", help="the question heading and answer, instead of descriptions")
    ap.add_argument("--apply", action="store_true", help="with --intro: write them to the pages")
    ap.add_argument("--limit", type=int, default=config.PHASE2_LIMIT)
    a = ap.parse_args()
    if a.intro:
        intros(built(), a.limit, a.apply)
    else:
        descriptions(built(), a.limit)


if __name__ == "__main__":
    main()
