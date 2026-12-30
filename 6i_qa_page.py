"""
6i_qa_page.py - the question-and-answer pages (config.NO_AI_PAGES): the old drop-downs as Details blocks, word for word.
No AI.

    python 6i_qa_page.py                      # dry run
    python 6i_qa_page.py --post               # fill STUBs (a built page is kept)
    python 6i_qa_page.py --post --overwrite   # replace built pages (the old content is saved in data/06i_backup/)

Parkside View Q & A only: the deposit drop-down and any question naming a dollar amount are left out, and one
"Questions about pricing?" drop-down points to the pricing page instead.
"""
import argparse
import importlib
import os
import re

from bs4 import BeautifulSoup

import config
import embeds
import wp_paths

PARKSIDE = "/living-options-overview/were-expanding/parkside-view-q-a"
PRICING = "/pricing"
WHOLE_SECTION = re.compile(r"deposit", re.I)            # not the "Non-Entrance Fee" one
MONEY = re.compile(r"\$\s?\d")

timeline = importlib.import_module("7g_timeline")          # same old-markup -> blocks conversion


def details(summary, inner):
    return ('<!-- wp:details -->\n<details class="wp-block-details"><summary>' + summary
            + f"</summary>\n{inner}</details>\n<!-- /wp:details -->")


def groups(answer):
    """One drop-down's children, split where a new question (bold text) starts."""
    out = []
    for child in answer.find_all(recursive=False):
        if not out or child.find(["strong", "b"]) is not None:
            out.append([])
        out[-1].append(child)
    return out


def heading_only(group):
    text = " ".join(c.get_text(" ", strip=True) for c in group)
    return text == text.upper()


def build(old):
    """(title, content, what was left out) for one old page."""
    soup = timeline.soup_of(old + "/")
    main = soup.select_one("#main")
    post = main.select_one(".post") or main
    title = post.h1.get_text(" ", strip=True) if post.h1 else soup.title.get_text().split("|")[0].strip()
    for x in post.find_all(["script", "style", "header", "h1"]):
        x.decompose()
    parts, removed = [], []
    priced = old == PARKSIDE
    for el in post.find_all(recursive=False):
        classes = el.get("class") or []
        if "collapseomatic" in classes:
            continue                                               # the label: used with its answer below
        if "collapseomatic_content" in classes:
            label = post.find(id=el["id"].replace("target-", "", 1))
            name = label.get_text(" ", strip=True)
            if priced and WHOLE_SECTION.search(name):
                removed.append(f"the whole drop-down '{name}'")
                continue
            if priced:
                el = without_prices(el, name, removed)
            parts.append(details(timeline.escape(name, quote=False), "\n\n".join(timeline.blocks(el))))
            continue
        holder = BeautifulSoup("<div></div>", "html.parser").div
        holder.append(el)
        parts += timeline.blocks(holder)
    if priced:
        parts.append(details("Questions about pricing?",
                             '<!-- wp:buttons --><div class="wp-block-buttons"><!-- wp:button --><div class="wp-block-button">'
                             f'<a class="wp-block-button__link wp-element-button" href="{PRICING}">Visit our pricing page</a>'
                             "</div><!-- /wp:button --></div><!-- /wp:buttons -->"))
    widget = embeds.add_roobrik_token(config.SITE_URL.rstrip("/") + old, "")[0]
    if widget.strip():
        parts.append(embeds.expand_roobrik(widget.strip())[0])
    return title, "\n\n".join(parts), removed


def without_prices(answer, name, removed):
    """The drop-down's questions without those that name a dollar amount."""
    kept = []
    for group in groups(answer):
        text = " ".join(c.get_text(" ", strip=True) for c in group)
        if MONEY.search(text):
            first = group[0].find(["strong", "b"])
            removed.append(f"{name}: {(first.get_text(' ', strip=True) if first else text)[:110]}")
            continue
        kept.append(group)
    # a sub-heading whose questions were all taken out goes too
    kept = [g for i, g in enumerate(kept) if not heading_only(g) or (i + 1 < len(kept) and not heading_only(kept[i + 1]))]
    holder = BeautifulSoup("<div></div>", "html.parser").div
    for group in kept:
        for child in group:
            holder.append(child)
    return holder


def main():
    ap = argparse.ArgumentParser(description="Question-and-answer pages, word for word")
    ap.add_argument("--post", action="store_true", help="write the pages (default: dry run)")
    ap.add_argument("--overwrite", action="store_true", help="replace pages that are already built")
    a = ap.parse_args()
    for old, path in config.NO_AI_PAGES.items():
        title, content, removed = build(old)
        print(f"{path}: {content.count('<!-- wp:details')} drop-downs; unpaired block: "
              f"{timeline.unpaired(content) or 'none'}")
        for r in removed:
            print("   left out -", r)
        if not a.post:
            continue
        existing = wp_paths.find(path)
        if existing and not wp_paths.is_stub(existing):
            if not a.overwrite:
                print(f"   page {existing['id']}: kept (already built)")
                continue
            os.makedirs(os.path.join(config.DATA_DIR, "06i_backup"), exist_ok=True)
            with open(os.path.join(config.DATA_DIR, "06i_backup", f"{existing['id']}.html"), "w",
                      encoding="utf-8", newline="") as f:
                f.write(existing["content"]["raw"])
            title = existing["title"]["raw"]
        post_id, how = wp_paths.save_page(path, {"title": title, "content": content, "status": "draft"}, a.overwrite)
        print(f"   page {post_id}: {how} -> {config.NEW_SITE_URL.rstrip('/')}/?page_id={post_id}&preview=true")
    if not a.post:
        print("Dry run. Re-run with --post.")


if __name__ == "__main__":
    main()
