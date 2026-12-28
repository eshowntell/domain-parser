"""
6g_dismissed_review.py - a review list of the dismissed blog posts: combine, point at an existing page, or blog home.

    python 6g_dismissed_review.py        # writes output/07_dismissed_blog_review.csv

Changes nothing on any site. The model (the same one the rewrite uses) labels each post and groups the
informational ones by topic; its answers are cached in data/06g_labels.json and data/06g_groups.json (delete them
to ask again). Fill in the "your_choice" column: combine / existing / home, and edit "target" or "group" as you like.
"""
import csv
import json
import os
import re
import sys

import config
import wp_paths
from rewrite_utils import llm_complete

LABELS = os.path.join(config.DATA_DIR, "06g_labels.json")
GROUPS = os.path.join(config.DATA_DIR, "06g_groups.json")
OUT = os.path.join(config.OUTPUT_DIR, "07_dismissed_blog_review.csv")

LABEL_SYSTEM = """You sort old blog posts of a senior living community. Label each post with one of:
info      - lasting information a future reader would still want (health, care, aging, choosing senior living, history of
            the organisation, how-to)
event     - an event or its recap, an announcement, news tied to a date, fundraising drive, award, job
schedule  - a calendar, class list, monthly highlights or program schedule
apartment - an apartment or floor plan that was available at the time
When unsure between info and another label, a post that only makes sense at its date is not info.
Also give program: senior_center, senior_university, wellness, or none.
Reply with JSON only: {"<number>": ["label", "program"], ...}"""

GROUP_SYSTEM = """You plan what to do with old informational blog posts that are not being carried to a new website.
You get the posts (number, title, opening words) and the pages and posts the new site WILL have (path, title).
Put every post in exactly one group by topic. For each group choose:
combine  - two or more posts on one lasting topic that no listed page or post already covers: worth one new article
existing - a listed page or post already covers the topic: give its path as target
home     - too thin, dated or off-topic to be worth either
Be selective with combine. Reply with JSON only:
[{"topic": "short name", "action": "combine|existing|home", "target": "/path or empty", "why": "one short line",
  "posts": [numbers]}, ...]"""


def ask(system, prompt):
    """The model's JSON answer; asked again when it does not parse."""
    for attempt in range(3):
        text, _ = llm_complete(system, prompt, max_tokens=8000, temperature=0.1 + attempt * 0.2)
        if not text:
            sys.exit("The model gave no answer; see the log above.")
        text = re.sub(r"^```\w*\s*|\s*```$", "", text.strip())
        try:
            return json.loads(re.sub(r",(\s*[}\]])", r"\1", text))      # trailing commas are the usual fault
        except json.JSONDecodeError as e:
            print(f"  answer was not valid JSON ({e}); asking again")
    sys.exit("Three answers in a row were not valid JSON.")


def cached(path, make):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    value = make()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(value, f, indent=1, ensure_ascii=False)
    return value


def path_of(url):
    return "/" + url.split("//", 1)[-1].split("/", 1)[-1].strip("/")


def main():
    def rows(name):
        with open(config.prep_file(name), encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))
    kept = {r["URL"].rstrip("/") for r in rows("ftj_keeper_list.csv")}
    kept |= {r["URL"].rstrip("/") for r in rows("ftj_decisions.csv") if r["Decision"].lower() == "keep"}
    with open(os.path.join(config.DATA_DIR, "03_merged.json"), encoding="utf-8") as f:
        data = json.load(f)
    data = data if isinstance(data, list) else list(data.values())
    posts = [p for p in data if (p.get("type") == "post" or "/blog/" in p["url"])
             and "?" not in p["url"] and p["url"].rstrip("/") not in kept]
    posts.sort(key=lambda p: p["url"])

    def opening(p, n):
        return " ".join((p.get("body_text") or "").split()[:n])

    def label():
        out = {}
        for i in range(0, len(posts), 40):
            batch = posts[i:i + 40]
            got = ask(LABEL_SYSTEM, "\n".join(f"{n}. {p['title']} | {opening(p, 35)}" for n, p in enumerate(batch)))
            for n, p in enumerate(batch):
                out[p["url"]] = got.get(str(n)) or ["?", "none"]
            print(f"  labelled {min(i + 40, len(posts))}/{len(posts)}")
        return out

    labels = cached(LABELS, label)
    info = [p for p in posts if labels[p["url"]][0] == "info"]
    site = {path: r["title"] for path, r in wp_paths.plan().items()}
    print(f"  {len(info)} informational posts to group")

    def group():
        out = []
        listing = "\n".join(f"{path} | {title}" for path, title in sorted(site.items()))
        # sorted by title so that similar posts tend to share a batch
        ordered = sorted(info, key=lambda p: p["title"].lower())
        for i in range(0, len(ordered), 100):
            batch = ordered[i:i + 100]
            seen = "\n".join(f"- {g['topic']}" for g in out)
            got = ask(GROUP_SYSTEM, "NEW SITE:\n" + listing + "\n\nTOPIC NAMES ALREADY USED (reuse when it fits):\n" + seen
                      + "\n\nPOSTS:\n" + "\n".join(f"{n}. {p['title']} | {opening(p, 40)}" for n, p in enumerate(batch)))
            for g in got:
                urls = [batch[int(n)]["url"] for n in g.get("posts", []) if 0 <= int(n) < len(batch)]
                same = next((x for x in out if x["topic"].lower() == g["topic"].lower()), None)
                if same:
                    same["posts"] += urls
                elif urls:
                    out.append(dict(g, posts=urls))
            print(f"  grouped {min(i + 100, len(ordered))}/{len(ordered)}")
        return out

    groups = cached(GROUPS, group)
    by_url = {p["url"]: p for p in posts}
    done, table = set(), []

    def add(name, action, target, why, urls):
        urls = [u for u in urls if u in by_url and u not in done]
        done.update(urls)
        total = sum(int(by_url[u].get("sessions_lifetime") or 0) for u in urls)
        for u in sorted(urls, key=lambda u: -int(by_url[u].get("sessions_lifetime") or 0)):
            p = by_url[u]
            table.append([action, total, name, len(urls), action, target, "", why, int(p.get("sessions_lifetime") or 0),
                          len((p.get("body_text") or "").split()), (p.get("date_created") or "")[:10], p["title"], u])

    for g in groups:
        action, target = g.get("action", "home"), (g.get("target") or "").strip()
        why = g.get("why", "")
        if action == "existing" and wp_paths.clean(target) not in site:
            why, target = f"suggested page {target} is not on the new site. {why}", ""
        if action == "combine" and len(set(g["posts"])) < 2:
            action, why = "home", "only one post on this topic. " + why
        add(g["topic"], action, "/community/blog" if action == "home" else target, why, g["posts"])

    # everything that is not informational: a standing page where there is one, else the blog home
    program_page = {"senior_center": "/lifestyle/pt-defiance-ruston-senior-center",
                    "senior_university": "/lifestyle/senior-university", "wellness": "/lifestyle/senior-wellness"}
    rest = {}
    for p in posts:
        kind, program = labels[p["url"]][:2]
        if p["url"] in done:
            continue
        if kind == "apartment":
            where = ("Past apartments", "existing", "/availability")
        elif kind == "schedule" and wp_paths.clean(program_page.get(program, "-")) in site:
            where = (f"Schedules: {program.replace('_', ' ')}", "existing", program_page[program])
        else:
            where = ({"event": "Events and announcements", "schedule": "Other schedules"}.get(kind, "Not sorted"),
                     "home", "/community/blog")
        rest.setdefault(where, []).append(p["url"])
    for (name, action, target), urls in rest.items():
        add(name, action, target, "not informational" if name != "Not sorted" else "the model gave no answer", urls)

    order = {"combine": 0, "existing": 1, "home": 2}
    table.sort(key=lambda r: (order.get(r[0], 3), -r[1], r[2]))
    os.makedirs(config.OUTPUT_DIR, exist_ok=True)
    with open(OUT, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["group_sessions", "group", "posts_in_group", "suggestion", "target", "your_choice", "why",
                    "sessions", "words", "date", "title", "old_url"])
        w.writerows(r[1:] for r in table)
    for action in order:
        sel = [r for r in table if r[0] == action]
        print(f"{action:9s} {len({r[2] for r in sel}):3d} groups, {len(sel):3d} posts, {sum(r[8] for r in sel):6d} sessions")
    print(f"{len(table)} of {len(posts)} posts -> {OUT}")


if __name__ == "__main__":
    main()
