"""
8d_schema_carry.py - copy the old pages' hand-written schema (JSON-LD) onto the matching built drafts.

    python 8d_schema_carry.py            # dry run: what would be added, and what is held for a person
    python 8d_schema_carry.py --apply    # add the block at the end of each draft (old content saved first)

Yoast writes the general schema (page, breadcrumbs, article) itself; this carries only what the old pages added by
hand. Copied: video details (only for a video that is on the new page), the retirement community block, team/about
blocks. The FAQ block is rebuilt from the page's own drop-downs. Held and listed in output/08_schema_review.csv:
business and review blocks, anything with a price or another phone number, and addresses with no new equivalent.
Addresses point at config.SCHEMA_BASE_URL (the live domain). No AI; nothing else on a page changes.
"""
import argparse
import csv
import html
import importlib
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import requests
from bs4 import BeautifulSoup

import config
import wp_paths

AUTH = (config.NEW_WP_USERNAME, config.NEW_WP_APP_PASSWORD)
WP = config.NEW_SITE_URL.rstrip("/") + "/wp-json/wp/v2"
OLD = config.SITE_URL.rstrip("/")
NEW = config.NEW_SITE_URL.rstrip("/")
LIVE = config.SCHEMA_BASE_URL.rstrip("/")
REVIEW = os.path.join(config.OUTPUT_DIR, "08_schema_review.csv")
COPY = {"VideoObject", "Residence", "AboutPage"}
PHONE = re.compile(r"\(?\b(\d{3})\)?[\s.-]?(\d{3})[\s.-](\d{4})\b")
OUR_PHONE = config.ORG_PHONE[-10:]
BLOCK = re.compile(r'\n*<!-- wp:html -->\s*<script type="application/ld\+json" class="ftj-schema">.*?</script>\s*'
                   r"<!-- /wp:html -->", re.S)
OLD_URL = re.compile(re.escape(OLD) + r"""[^\s"'<>\\]*""")

yoast = importlib.import_module("8a_yoast_review")            # the kept pages and posts, old -> new address


def address_map():
    """old address (no trailing slash) -> address on the live domain."""
    out = {}
    with open(os.path.join(config.OUTPUT_DIR, "07_redirects.csv"), encoding="utf-8-sig", newline="") as f:
        out.update({r["old_url"].rstrip("/"): LIVE + r["new_path"] for r in csv.DictReader(f)})
    out.update({(OLD + o).rstrip("/"): LIVE + n for o, n in yoast.kept()})
    with open(os.path.join(config.DATA_DIR, "06_media_map.json"), encoding="utf-8") as f:
        out.update({k.rstrip("/"): v["url"].replace(NEW, LIVE) for k, v in json.load(f).items() if v.get("url")})
    out[OLD] = LIVE + "/"
    return out


IMAGE = re.compile(r"\.(?:jpe?g|png|gif)(?:\.webp)?$|\.webp$", re.I)


def missing_images(found, addresses):
    """Old images named by a copyable block that the new library does not have."""
    urls = set()
    for text in (t for blocks in found if blocks for t in blocks):
        try:
            block = json.loads(text)
        except ValueError:
            continue
        if kind_of(block) in COPY:
            urls.update(u for u in OLD_URL.findall(json.dumps(block))
                        if IMAGE.search(u) and u.rstrip("/") not in addresses)
    return sorted(urls)


def copy_images(urls):
    """Upload them with the media top-up step (identical files are reused, never uploaded twice)."""
    listing = os.path.join(config.DATA_DIR, "08d_alpha_images.txt")
    with open(listing, "w", encoding="utf-8") as f:
        f.write("\n".join(urls) + "\n")
    subprocess.run([sys.executable, os.path.join(config.BASE_DIR, "6b_media_topup.py"), "--post",
                    "--alpha-urls", listing], cwd=config.BASE_DIR, check=True)


def old_blocks(path):
    """The page's hand-written blocks, or None when the old site would not give the page."""
    for attempt in range(3):
        try:
            r = requests.get(OLD + path.rstrip("/") + "/", timeout=180)
            r.raise_for_status()
            break
        except requests.RequestException:
            time.sleep(10)                                    # the local old site stumbles under load
    else:
        return None
    soup = BeautifulSoup(r.text, "lxml")
    return [t.get_text().strip() for t in soup.find_all("script", type="application/ld+json")
            if "yoast-schema-graph" not in (t.get("class") or [])]


def kind_of(block):
    types = block.get("@type") or [g.get("@type") for g in block.get("@graph", [])]
    return str(types if isinstance(types, str) else types[0] if types else "unknown")


def faq_from(content):
    """A FAQPage built from the page's own drop-downs."""
    def text(s):
        return " ".join(html.unescape(re.sub(r"<!--.*?-->|<[^>]+>", " ", s, flags=re.S)).split())
    pairs = [(text(q), text(a)) for q, a in
             re.findall(r"<summary>(.*?)</summary>(.*?)</details>", content, re.S)]
    return {"@context": "https://schema.org", "@type": "FAQPage",
            "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}}
                           for q, a in pairs if q and a]}


def prepare(block, content, addresses):
    """(block ready to add, "") or (None, why it is held)."""
    kind = kind_of(block)
    if kind == "FAQPage":
        built = faq_from(content)
        return (built, "") if built["mainEntity"] else (None, "no drop-downs on the new page to build the FAQ from")
    if kind not in COPY:
        return None, "not copied automatically: check by hand"
    raw = json.dumps(block, ensure_ascii=False)
    if re.search(r"\$\s?\d", raw):
        return None, "mentions a price"
    if any("".join(m) != OUR_PHONE for m in PHONE.findall(raw)):
        return None, "has a different phone number"
    if kind == "VideoObject":
        ids = re.findall(r"(?:embed/|watch\?v=|youtu\.be/|/vi/)([\w-]{11})", raw)
        if not ids or not any(i in content for i in ids):
            return None, "its video is not on the new page"
    missing = []

    def swap(m):
        url = m.group(0)
        new = addresses.get(url.split("#")[0].split("?")[0].rstrip("/"))
        if not new:
            missing.append(url)
        return new or url

    raw = OLD_URL.sub(swap, raw)
    if missing:
        return None, "no new address for " + missing[0]
    return json.loads(raw), ""


def wrap(block):
    body = json.dumps(block, indent=1, ensure_ascii=False).replace("</", "<\\/")
    return f'<!-- wp:html -->\n<script type="application/ld+json" class="ftj-schema">\n{body}\n</script>\n<!-- /wp:html -->'


def main():
    ap = argparse.ArgumentParser(description="Carry the old pages' hand-written schema over")
    ap.add_argument("--apply", action="store_true", help="write (default: dry run)")
    a = ap.parse_args()
    items = {p.rstrip("/").lower() or "/": i for p, i in wp_paths.index().items()}
    items.update({f"/community/blog/{i['slug']}": i for i in wp_paths.all_items("posts")})
    pairs = [(o, n) for o, n in yoast.kept()
             if (i := items.get(n.rstrip("/").lower() or "/")) and not wp_paths.is_stub(i)]
    with ThreadPoolExecutor(3) as pool:
        found = list(pool.map(lambda p: old_blocks(p[0]), pairs))
    addresses, held, changed = address_map(), [], 0
    images = missing_images(found, addresses)
    if images and a.apply:
        copy_images(images)
        addresses = address_map()
    elif images:
        print("  images to copy into the library first: " + ", ".join(u.rsplit("/", 1)[-1] for u in images))
    for (old, new), blocks in zip(pairs, found):
        if blocks is None:
            held.append((new, "", "could not read the old page: run again"))
        if not blocks:
            continue
        item = items[new.rstrip("/").lower() or "/"]
        content = item["content"]["raw"]
        plain = BLOCK.sub("", content).rstrip()
        add, seen = [], set()
        for text in blocks:
            try:
                block = json.loads(text)
            except ValueError:
                held.append((new, "unreadable", "not valid JSON on the old page"))
                continue
            ready, why = prepare(block, plain, addresses)
            if ready is None:
                held.append((new, kind_of(block), why))
            elif (w := wrap(ready)) not in seen:
                seen.add(w)
                add.append(ready)
        wanted = plain + "".join("\n\n" + wrap(b) for b in add)
        if wanted.strip() == content.strip():
            continue
        changed += 1
        print(f"  {new}  (id {item['id']}): {', '.join(kind_of(b) for b in add)}")
        if not a.apply or item["status"] != "draft":
            continue
        backup = os.path.join(config.DATA_DIR, "08d_backup")
        os.makedirs(backup, exist_ok=True)
        with open(os.path.join(backup, f"{item['id']}.html"), "w", encoding="utf-8", newline="") as f:
            f.write(content)
        kind = "posts" if item.get("type") == "post" else "pages"
        requests.post(f"{WP}/{kind}/{item['id']}", json={"content": wanted}, auth=AUTH, timeout=120).raise_for_status()
    with open(REVIEW, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["address", "schema_type", "why_held"])
        w.writerows(held)
    print(f"{changed} item(s) {'updated' if a.apply else 'would change'}; {len(held)} block(s) held -> {REVIEW}")


if __name__ == "__main__":
    main()
