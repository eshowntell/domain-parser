"""
7h_page_checks.py - what a built page lost or still needs, checked against its old page. No AI, nothing reworded.

    python 7h_page_checks.py            # dry run
    python 7h_page_checks.py --apply    # patch built pages

- A page that says "fill out the form below" and has no form gets a form placeholder.
- Photos the old page showed and the new one dropped go back under the same heading (from the media library).
- Every form, map and widget on a built page is listed in output/07_placeholders.csv.
Run it before 7f_link_rewrite.py. A second run finds nothing to do.
"""
import argparse
import csv
import importlib
import json
import os
import re
from html import escape, unescape

import requests
from bs4 import BeautifulSoup

import config
import sidebar_layout
import wp_paths
from rewrite_utils import fetch_page_html

AUTH = (config.NEW_WP_USERNAME, config.NEW_WP_APP_PASSWORD)
WP = config.NEW_SITE_URL.rstrip("/") + "/wp-json/wp/v2"
REPORT = os.path.join(config.OUTPUT_DIR, "07_placeholders.csv")
FORM_TEXT = re.compile(r"(fill(ing)? out|complete) (the|this|our) [^.!?<]{0,20}form|form below", re.I)
HEADINGS = ["h1", "h2", "h3", "h4", "h5", "h6"]


def norm(s):
    return re.sub(r"[^a-z0-9]", "", unescape(s).lower())


def stem(url):
    return re.sub(r"(-\d+x\d+|-scaled)?(-\d+)?\.\w+$", "", url.split("?")[0].rsplit("/", 1)[-1]).lower()


def old_addresses():
    """planned new address -> old address, from the navigation map."""
    with open(config.prep_file("ftj_navigation_map.csv"), encoding="utf-8-sig", newline="") as f:
        return {(r["new_path"] or r["old_path"]).rstrip("/").lower(): r["old_path"]
                for r in csv.DictReader(f) if r.get("kind") == "kept" and r.get("old_path")}


def add_form(content):
    if "ftj-form-placeholder" in content or "wp:gravityforms" in content:
        return content, False
    text = re.sub(r"<!--.*?-->|<[^>]+>", " ", content, flags=re.S)
    m = FORM_TEXT.search(text)
    if not m:
        return content, False
    around = re.split(r"(?<=[.!?])\s", text[max(0, m.start() - 80):m.end()])[-1].strip()
    out, n = sidebar_layout.add_form_placeholders(content, [{"kind": "gravity", "id": "", "after": around}])
    return out, bool(n)


def missing_photos(content, old_html, media, featured):
    """[(library record, heading text on the old page)] for photos the new page does not show."""
    main = BeautifulSoup(old_html, "lxml").select_one("#main")
    if main is None:
        return []
    shown = {stem(u) for u in re.findall(r'<img[^>]*\bsrc="([^"]+)"', content)}
    out = []
    for img in main.find_all("img", src=True):
        src = img["src"].split("?")[0]
        original = re.sub(r"-\d+x\d+(\.\w+)$", r"\1", src)
        rec = media.get(src) or media.get(original)
        if not rec or rec.get("id") == featured or stem(src) in shown or stem(rec["url"]) in shown:
            continue
        if re.search(r"logo|icon|badge", stem(src)):
            continue
        # side-by-side layouts put the picture just before its own heading; otherwise it belongs to the one above
        box = img.find_parent(class_=re.compile("ill_flex_box"))
        # a picture named after a heading (people's photos) belongs to it, whichever side of it the old page put it
        words = [w for w in re.split(r"[^a-z]+", stem(src)) if len(w) > 3]
        named = [h for h in main.find_all(HEADINGS) if any(w in norm(h.get_text()) for w in words)]
        head = (named[0] if len(named) == 1 else None) or (box.find(HEADINGS) if box else None) \
            or img.find_previous(lambda t: t.name in HEADINGS and t.get_text(strip=True))
        shown.add(stem(src))
        out.append(({**rec, "alt": img.get("alt", "")}, head.get_text(" ", strip=True) if head else ""))
    return out


def place(content, photos):
    for rec, heading in reversed(photos):            # reversed, so two under one heading keep their order
        block = (f'<!-- wp:image {{"id":{rec["id"]},"sizeSlug":"large","linkDestination":"none"}} -->\n'
                 f'<figure class="wp-block-image size-large"><img src="{escape(rec["url"])}" alt="{escape(rec["alt"])}" '
                 f'class="wp-image-{rec["id"]}"/></figure>\n<!-- /wp:image -->')
        at = None
        for m in re.finditer(r"<!-- wp:heading.*?<!-- /wp:heading -->", content, re.S):
            if norm(re.sub(r"<!--.*?-->|<[^>]+>", "", m.group(0))) == norm(heading):
                at = m.end()
                break
        if at is None:
            side = content.find("<!-- wp:ftj/sidebar-content")
            at = side if side >= 0 else len(content)
        content = content[:at].rstrip() + "\n\n" + block + "\n\n" + content[at:].lstrip()
    return content


def placeholders(content):
    found = []
    for m in re.finditer(r'<div class="wp-block-group ftj-form-placeholder( ftj-map-placeholder)?">', content):
        found.append(("map" if m.group(1) else "form", ""))
    found += [("widget", "Roobrik " + n.replace("_", " ")) for n in
              sorted(set(re.findall(r'id="rb_widget_(\w+?)_content"', content)))]
    return found


def main():
    ap = argparse.ArgumentParser(description="Missing forms and photos on built pages")
    ap.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    a = ap.parse_args()
    media = json.load(open(config.MEDIA_MAP_FILE, encoding="utf-8"))
    old = old_addresses()
    rows, changed = [], 0
    for path, page in sorted(wp_paths.index().items()):
        if wp_paths.is_stub(page):
            continue
        before = content = page["content"]["raw"]
        content, form = add_form(content)
        photos = []
        source = old.get(path.rstrip("/").lower())
        if source:
            try:
                html = fetch_page_html(config.SITE_URL.rstrip("/") + source.rstrip("/") + "/")
                photos = missing_photos(content, html, media, page.get("featured_media"))
                content = place(content, photos)
            except requests.RequestException as e:
                print(f"  could not read the old page for {path}: {e}")
        rows += [(page["id"], path, kind, note) for kind, note in placeholders(content)]
        if content == before:
            continue
        changed += 1
        print(f"  page {page['id']} {path}: " + ("form placeholder; " if form else "")
              + (f"{len(photos)} photo(s): " + ", ".join(stem(r["url"]) for r, _ in photos) if photos else ""))
        if a.apply:
            requests.post(f"{WP}/pages/{page['id']}", json={"content": content}, auth=AUTH,
                          timeout=120).raise_for_status()
    with open(REPORT, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["page_id", "address", "needs", "note"])
        w.writerows(rows)
    print(f"{changed} page(s) {'changed' if a.apply else 'would change'}; {len(rows)} form/map/widget spot(s) -> {REPORT}")


if __name__ == "__main__":
    main()
