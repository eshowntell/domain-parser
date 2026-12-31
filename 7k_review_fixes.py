"""Apply the fixes from the user's page reviews (review_fixes.json) to built drafts. Dry run unless --apply.

Only the named words and blocks change; nothing is regenerated. Also removes a video embedded twice on one page.
"""
import argparse
import html
import json
import os
import re

import requests

import config
import wp_paths

RULES = os.path.join(config.BASE_DIR, "review_fixes.json")
BACKUP = os.path.join(config.DATA_DIR, "7k_backup")
PARAGRAPH = re.compile(r"<!-- wp:paragraph(?: \{.*?\})? -->\s*<p[^>]*>.*?</p>\s*<!-- /wp:paragraph -->\n*", re.S)
EMBED = re.compile(r"<!-- wp:embed (\{.*?\}) -->.*?<!-- /wp:embed -->\n*", re.S)


def plain(block):
    return " ".join(html.unescape(re.sub(r"<!--.*?-->|<[^>]+>", " ", block, flags=re.S)).split())


def fix(content, rule, everywhere):
    done = []
    for pattern, new in rule.get("replace_text", []):      # before the site-wide swaps, so a whole sentence still matches
        content, n = re.subn(pattern.replace(" ", r"(?:\s|&nbsp;)+"), new, content)
        if n:
            done.append(f"{n} x sentence -> {new}")
    for old, new in everywhere:
        if old in content:
            done.append(f"{content.count(old)} x {old} -> {new}")
            content = content.replace(old, new)

    for pattern, new in rule.get("replace_paragraphs", []):
        for block in PARAGRAPH.findall(content):
            if re.search(pattern, plain(block), re.I) and new not in block:
                content = content.replace(block, f"<!-- wp:paragraph -->\n{new}\n<!-- /wp:paragraph -->\n\n")
                done.append(f"replaced paragraph: {plain(block)[:60]}")

    if rule.get("drop_review_note"):
        content, n = re.subn(r'<!-- wp:group \{"className":"ftj-review-note"\} -->.*?</div>\s*<!-- /wp:group -->\n*',
                             "", content, flags=re.S)
        if n:
            done.append("removed the review-only note")

    button = rule.get("paragraphs_to_button")
    if button:
        hits = [b for b in PARAGRAPH.findall(content) if any(re.search(p, plain(b), re.I) for p in button["match"])]
        if hits:
            new = ('<!-- wp:buttons -->\n<div class="wp-block-buttons"><!-- wp:button --><div class="wp-block-button">'
                   f'<a class="wp-block-button__link wp-element-button" href="{button["href"]}">{button["label"]}</a>'
                   "</div><!-- /wp:button --></div>\n<!-- /wp:buttons -->\n\n")
            content = content.replace(hits[0], "\0", 1)
            for block in hits[1:]:
                content = content.replace(block, "", 1)
            content = content.replace("\0", new)
            done.append(f"{len(hits)} paragraph(s) -> pricing button")

    for name in rule.get("remove_images", []):
        content, n = re.subn(r"<!-- wp:image(?:(?!<!-- /wp:image -->).)*?" + re.escape(name) +
                             r"(?:(?!<!-- /wp:image -->).)*<!-- /wp:image -->\n*", "", content, flags=re.S)
        if n:
            done.append(f"removed image {name}")

    captions = rule.get("video_captions", {})      # video id -> label shown under that video
    if captions:
        def caption(m):
            video = next((v for v in captions if v in m.group(1)), None)
            if not video or "<figcaption" in m.group(0):
                return m.group(0)
            done.append(f"caption under {video}: {captions[video]}")
            return m.group(0).replace("</div></figure>",
                                      f'</div><figcaption class="wp-element-caption">{captions[video]}</figcaption></figure>')
        content = EMBED.sub(caption, content)
        if all(label in content for label in captions.values()):   # then drop the labels run together in one line
            joined = " ".join(captions.values())
            for block in PARAGRAPH.findall(content):
                if plain(block) == joined:
                    content = content.replace(block, "")
                    done.append("removed the run-together label line")

    seen = set()

    def once(m):
        url = json.loads(m.group(1)).get("url", "")
        if url in seen:
            done.append(f"removed repeated video {url}")
            return ""
        seen.add(url)
        return m.group(0)

    content = EMBED.sub(once, content)
    return content, done


def main():
    ap = argparse.ArgumentParser(description="Apply page review fixes to built drafts")
    ap.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    a = ap.parse_args()
    with open(RULES, encoding="utf-8") as f:
        rules = json.load(f)
    wp = config.NEW_SITE_URL.rstrip("/") + "/wp-json/wp/v2"
    auth = (config.NEW_WP_USERNAME, config.NEW_WP_APP_PASSWORD)

    items = [("pages", path, i) for path, i in wp_paths.index().items()]
    items += [("posts", "/community/blog/" + i["slug"], i) for i in wp_paths.all_items("posts")]
    changed, leftover = 0, []
    for kind, path, item in items:
        if wp_paths.is_stub(item) or item["status"] != "draft":
            continue
        content = item["content"]["raw"]
        out, done = fix(content, rules["pages"].get(path, {}), rules["everywhere"])
        leftover += [(item["id"], path, word) for word in rules.get("report", []) if word in out]
        if not done:
            continue
        changed += 1
        print(f"  {kind[:-1]} {item['id']} {path}: " + "; ".join(done))
        if a.apply:
            os.makedirs(BACKUP, exist_ok=True)
            backup = os.path.join(BACKUP, f"{item['id']}.html")
            if not os.path.exists(backup):
                with open(backup, "w", encoding="utf-8", newline="") as f:
                    f.write(content)
            requests.post(f"{wp}/{kind}/{item['id']}", json={"content": out}, auth=auth, timeout=90).raise_for_status()
    print(f"{changed} item(s) {'updated' if a.apply else 'would change (dry run)'}")
    for pid, path, word in leftover:
        print(f"  check by hand: {pid} {path} still says {word}")


if __name__ == "__main__":
    main()
