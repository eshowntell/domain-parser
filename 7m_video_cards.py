"""
7m_video_cards.py  --  Show a page's videos as the homepage design's green cards, two to a row.

Only the pages named in PAGES. Which label belongs to which video comes from the old page (the rewrite can
shift them). The video part of the draft is replaced; the closing paragraph and schema blocks are kept.
No AI. Dry run unless --apply; each page is backed up to data/7m_backup/ first.
"""
import argparse, html, os, re

import requests
from bs4 import BeautifulSoup

import config
import wp_paths

# new address -> the paragraph that starts the part of the page to keep
PAGES = {"/community/tours/virtual-tours": "For more Apartment videos"}
AUTH = (config.NEW_WP_USERNAME, config.NEW_WP_APP_PASSWORD)
API = config.NEW_SITE_URL.rstrip("/") + "/wp-json/wp/v2/pages/"
MARK = "ftj-video-cards"
PER_ROW = 2


def old_cards(old_path: str) -> list:
    """[(video address, label, small second line)] in the old page's order, each video once."""
    soup = BeautifulSoup(requests.get(config.SITE_URL.rstrip("/") + old_path, timeout=120).text, "lxml")
    body = soup.select_one(".entry-content") or soup.select_one("article") or soup.body
    cards, seen, label, sub = [], set(), "", ""
    for e in body.find_all(["h2", "h3", "span", "p", "iframe"]):
        text = e.get_text(" ", strip=True)
        if e.name == "iframe":
            src = e.get("src") or e.get("data-src") or ""
            m = re.search(r"youtube[^/]*/embed/([\w-]{11})(?:\?start=(\d+))?", src)
            if m and m[1] not in seen:
                seen.add(m[1])
                url = f"https://www.youtube.com/watch?v={m[1]}" + (f"&t={m[2]}s" if m[2] else "")
                cards.append((url, label, sub))
                sub = ""
        elif not text or e.find("iframe"):
            continue
        elif e.name in ("h2", "h3"):
            if text == "Common Area":
                sub = text
            else:
                label, sub = text, ""
        elif e.name == "span" and not e.find_parent(["h2", "h3", "p"]):
            label, sub = text, ""
        elif e.name == "p" and cards and len(text) < 30:          # a note under a video, such as "Duplex 2A"
            url, lab, s = cards[-1]
            cards[-1] = (url, lab, s or text)
    return cards


def card(url: str, label: str, sub: str) -> str:
    safe = url.replace("&", "&amp;")
    attr = url.replace("&", "\\u0026")
    white = '{"style":{"elements":{"link":{"color":{"text":"var:preset|color|white"}}},"spacing":{"padding":{"top":"20px","bottom":"20px","left":"24px","right":"24px"}}},"textColor":"white"}'
    text = f"<strong>{html.escape(label, quote=False)}</strong>" + (f"<br>{html.escape(sub, quote=False)}" if sub else "")
    return f'''<!-- wp:column -->
<div class="wp-block-column"><!-- wp:group {{"style":{{"border":{{"radius":"15px"}},"spacing":{{"padding":{{"top":"0px","bottom":"0px","left":"0px","right":"0px"}},"margin":{{"top":"0px","bottom":"0px"}}}}}},"backgroundColor":"dark_green","layout":{{"type":"default"}}}} -->
<div class="wp-block-group has-dark-green-background-color has-background" style="border-radius:15px;padding-top:0px;padding-right:0px;padding-bottom:0px;padding-left:0px;margin-top:0px;margin-bottom:0px"><!-- wp:embed {{"url":"{attr}","type":"video","providerNameSlug":"youtube","responsive":true,"className":"wp-embed-aspect-16-9 wp-has-aspect-ratio"}} -->
<figure class="wp-block-embed is-type-video is-provider-youtube wp-block-embed-youtube wp-embed-aspect-16-9 wp-has-aspect-ratio"><div class="wp-block-embed__wrapper">
{safe}
</div></figure>
<!-- /wp:embed -->

<!-- wp:paragraph {white} -->
<p class="has-white-color has-text-color has-link-color" style="padding-top:20px;padding-right:24px;padding-bottom:20px;padding-left:24px">{text}</p>
<!-- /wp:paragraph --></div>
<!-- /wp:group --></div>
<!-- /wp:column -->'''


def rows(cards: list) -> str:
    out = []
    for i in range(0, len(cards), PER_ROW):
        cols = [card(*c) for c in cards[i:i + PER_ROW]]
        cols += ['<!-- wp:column -->\n<div class="wp-block-column"></div>\n<!-- /wp:column -->'] * (PER_ROW - len(cols))
        out.append(f'<!-- wp:columns {{"className":"{MARK}"}} -->\n<div class="wp-block-columns {MARK}">'
                   + "\n\n".join(cols) + "</div>\n<!-- /wp:columns -->")
    return "\n\n".join(out)


def videos_in(markup: str) -> set:
    return set(re.findall(r'wp:embed \{"url":"[^"]*?v=([\w-]{11})', markup))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    index, plan = wp_paths.index(), wp_paths.plan()
    for path, keep_from in PAGES.items():
        item = index.get(path)
        if not item or wp_paths.is_stub(item):
            print(f"{path}: not built yet, skipped")
            continue
        raw = item["content"]["raw"]
        if MARK in raw:
            print(f"{path}: already has the cards")
            continue
        i = raw.find(keep_from)
        i = raw.rfind("<!-- wp:paragraph", 0, i) if i >= 0 else -1
        if i < 0:
            print(f"{path}: the draft has no paragraph starting {keep_from!r}, skipped")
            continue
        cards = old_cards(plan[path]["old_path"])
        have, new = videos_in(raw[:i]), {re.search(r"v=([\w-]{11})", c[0])[1] for c in cards}
        if have != new or not all(c[1] for c in cards):
            print(f"{path}: videos differ from the old page (only on draft {have - new}, only old {new - have}), skipped")
            continue
        for url, label, sub in cards:
            print(f"   {url[-11:]:12} {label}" + (f"  [{sub}]" if sub else ""))
        content = rows(cards) + "\n\n" + raw[i:]
        if args.apply:
            backup = os.path.join(config.DATA_DIR, "7m_backup")
            os.makedirs(backup, exist_ok=True)
            with open(os.path.join(backup, f"{item['id']}.html"), "w", encoding="utf-8") as f:
                f.write(raw)
            requests.post(API + str(item["id"]), auth=AUTH, json={"content": content}, timeout=180).raise_for_status()
        print(f"{path}: {len(cards)} video cards " + ("written" if args.apply else "would be written (dry run)"))


if __name__ == "__main__":
    main()
