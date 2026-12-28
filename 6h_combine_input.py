"""
6h_combine_input.py - your "combine" rows turned into small groups for 6c_combine.py.

    python 6h_combine_input.py                     # writes data/06g_combine.json; writes no article
    python 6c_combine.py --decisions data/06g_combine.json --group 2 --post

No article gets more than config.COMBINE_MAX_SOURCES posts (default 3): the model splits a bigger topic into
narrower ones. A post left without a partner is listed and stays on the blog home. Groups already written and
posted are left out. The file is kept once made, so group numbers stay put; --redo asks the model again.
"""
import argparse
import csv
import glob
import json
import os
import re
import sys

import config
from rewrite_utils import llm_complete

MARKED = os.path.join(config.OUTPUT_DIR, "07_dismissed_blog_review_marked.csv")
OUT = os.path.join(config.DATA_DIR, "06g_combine.json")
MOST = getattr(config, "COMBINE_MAX_SOURCES", 3)

SYSTEM = f"""You split a set of old blog posts into narrower articles. Each article merges 2 to {MOST} posts that
cover the same narrow subject, so that the result reads as one piece. Do not force a post in: leave out any that has
no close partner. Use each post at most once. Reply with JSON only:
[{{"title": "article title", "posts": [numbers], "backbone": number}}, ...]
"backbone" is the post in "posts" that best carries the article (current, substantial, written by the community)."""


def marked_groups():
    try:
        with open(MARKED, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
    except UnicodeDecodeError:
        with open(MARKED, encoding="cp1252", newline="") as f:
            rows = list(csv.DictReader(f))
    out = {}
    for r in rows:
        if (r.get("your_choice") or r.get("suggestion") or "").strip().lower() == "combine":
            out.setdefault(r["group"].strip(), []).append(r["old_url"])
    return out


def posted_urls():
    used = set()
    for f in glob.glob(os.path.join(config.DATA_DIR, "06c_combine", "*.json")):
        with open(f, encoding="utf-8") as h:
            d = json.load(h)
        if d.get("post_id"):
            used |= {u.rstrip("/") for u in d.get("member_urls", [])}
    return used


def slug(title):
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")


def split(posts):
    listing = "\n".join(f"{n}. {p['title']} ({(p.get('date_created') or '')[:4]}) | "
                        + " ".join((p.get("body_text") or "").split()[:80]) for n, p in enumerate(posts))
    for attempt in range(3):
        text, _ = llm_complete(SYSTEM, listing, max_tokens=2000, temperature=0.1 + attempt * 0.2)
        try:
            return json.loads(re.sub(r"^```\w*\s*|\s*```$", "", (text or "").strip()))
        except json.JSONDecodeError:
            pass
    sys.exit("The model gave no usable answer.")


def main():
    ap = argparse.ArgumentParser(description="Small combine groups from your marked review list")
    ap.add_argument("--redo", action="store_true", help="split again and replace the file")
    a = ap.parse_args()
    if os.path.exists(OUT) and not a.redo:
        with open(OUT, encoding="utf-8") as f:
            if json.load(f).get("max_sources") == MOST:
                sys.exit(f"{OUT} is already there; use --redo to split again.")
    with open(os.path.join(config.DATA_DIR, "03_merged.json"), encoding="utf-8") as f:
        by_url = {p["url"].rstrip("/"): p for p in json.load(f)}
    done = posted_urls()

    groups, alone = [], []
    for topic, urls in marked_groups().items():
        posts = [by_url[u.rstrip("/")] for u in urls if u.rstrip("/") in by_url and u.rstrip("/") not in done]
        if len(posts) < 2:
            alone += [p["url"] for p in posts]
            continue
        if len(posts) <= MOST:
            best = max(posts, key=lambda p: len((p.get("body_text") or "").split()))
            parts = [{"title": topic, "posts": list(range(len(posts))), "backbone": posts.index(best)}]
        else:
            parts = split(posts)
        used = set()
        for part in parts:
            picked = [n for n in dict.fromkeys(int(x) for x in part["posts"]) if 0 <= n < len(posts) and n not in used]
            picked = picked[:MOST]
            if len(picked) < 2:
                continue
            used.update(picked)
            main_post = int(part.get("backbone", picked[0]))
            main_post = main_post if main_post in picked else picked[0]
            groups.append({"group_id": len(groups) + 1, "topic": topic, "type": "factual",
                           "category": "Community Life", "combined_title": part["title"],
                           "combined_slug": slug(part["title"]), "primary_url": posts[main_post]["url"],
                           "members": [posts[n]["url"] for n in picked]})
        alone += [p["url"] for n, p in enumerate(posts) if n not in used]

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"max_sources": MOST, "groups": groups, "left_out": alone}, f, indent=1, ensure_ascii=False)
    for g in groups:
        print(f"{g['group_id']:2d}. [{g['topic']}] {g['combined_title']}")
        for u in g["members"]:
            print(f"      {'*' if u == g['primary_url'] else ' '} {by_url[u.rstrip('/')]['title']}")
    print(f"\n{len(groups)} articles; {len(alone)} posts without a partner (blog home):")
    for u in alone:
        print("      ", by_url[u.rstrip("/")]["title"])
    print(f"-> {OUT}   (* = backbone)")


if __name__ == "__main__":
    main()
