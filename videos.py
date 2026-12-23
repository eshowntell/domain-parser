"""
Videos embedded on the old page, carried across without the AI.

capture() reads each video and the text just before it from the old page's HTML; place() puts a WordPress embed
block after the block that holds that text. A video whose text cannot be found goes to the end and is reported.
"""
import importlib
import json
import re
from html import unescape
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup

_HOSTS = ("youtube.com", "youtube-nocookie.com", "youtu.be", "vimeo.com")
_TEXT_TAGS = ["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "figcaption"]
_BLOCK = re.compile(r"<!--\s*(/?)wp:([a-z0-9/\-]+)(?:(?!-->).)*?(/?)\s*-->", re.S)


def watch_url(src: str) -> str:
    """The ordinary watch address for an embed address (WordPress turns that into a player)."""
    src = unescape(src.strip())
    if src.startswith("//"):
        src = "https:" + src
    u = urlsplit(src)
    host, q = u.netloc.lower(), parse_qs(u.query)
    m = re.match(r"/embed/([\w-]{6,})", u.path)
    if "youtu" in host and m and m.group(1) != "videoseries":
        start = (q.get("start") or [""])[0]
        return f"https://www.youtube.com/watch?v={m.group(1)}" + (f"&t={start}s" if start.isdigit() else "")
    if "youtu" in host and m and q.get("list"):
        return f"https://www.youtube.com/playlist?list={q['list'][0]}"
    m = re.match(r"/video/(\d+)", u.path)
    if "vimeo" in host and m:
        return f"https://vimeo.com/{m.group(1)}"
    return src


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", unescape(text).lower())


def capture(html: str) -> list:
    """[{url, anchors}] in page order. anchors = (end of the text, which element it was), best match first."""
    soup = BeautifulSoup(html, "html.parser")
    content = importlib.import_module("2_extract").find_content_element(soup) or soup
    out, seen = [], []
    for el in content.find_all(["iframe", "figure"]):
        if el.name == "iframe":
            src = el.get("src") or el.get("data-src") or el.get("data-lazy-src") or ""
        else:                                                   # an embed block saved as a bare address
            wrap = el.find(class_="wp-block-embed__wrapper")
            if not wrap or el.find("iframe"):
                continue
            src = wrap.get_text(strip=True)
        if not any(h in src for h in _HOSTS):
            continue
        texts = []                                              # best match first: the video's own line, then what precedes it
        own = el.find_parent(["p", "li", "figcaption"])
        if own is not None and content in own.parents and _norm(own.get_text(" ")):
            texts.append(own)
        node = el
        while len(texts) < 4:
            node = node.find_previous(_TEXT_TAGS)
            if node is None or content not in node.parents:
                break
            if _norm(node.get_text(" ")) and el not in node.descendants and not any(node is t for t in texts):
                texts.append(node)
        anchors = []
        for t in texts:
            if not any(t is u for u in seen):
                seen.append(t)
            anchors.append((_norm(t.get_text(" "))[-40:], next(i for i, u in enumerate(seen) if u is t)))
        out.append({"url": watch_url(src), "anchors": anchors})
    return out


def embed_block(url: str) -> str:
    provider = "vimeo" if "vimeo.com" in url else "youtube"
    attrs = {"url": url, "type": "video", "providerNameSlug": provider, "responsive": True,
             "className": "wp-embed-aspect-16-9 wp-has-aspect-ratio"}
    attr_json = json.dumps(attrs, separators=(",", ":")).replace("&", "\\u0026")
    return (f"<!-- wp:embed {attr_json} -->\n"
            f'<figure class="wp-block-embed is-type-video is-provider-{provider} wp-block-embed-{provider} '
            f'wp-embed-aspect-16-9 wp-has-aspect-ratio"><div class="wp-block-embed__wrapper">\n'
            f"{url.replace('&', '&amp;')}\n</div></figure>\n<!-- /wp:embed -->")


def _top_blocks(markup: str) -> list:
    """[(start, end, name)] of the outermost blocks."""
    out, depth, start, name = [], 0, 0, ""
    for m in _BLOCK.finditer(markup):
        closing, tag, self_closing = m.group(1), m.group(2), m.group(3)
        if self_closing and not closing:
            if depth == 0:
                out.append((m.start(), m.end(), tag))
        elif not closing:
            if depth == 0:
                start, name = m.start(), tag
            depth += 1
        else:
            depth -= 1
            if depth == 0:
                out.append((start, m.end(), name))
    return out


def place(markup: str, videos: list) -> tuple:
    """(markup with the videos added, [videos whose text was not found])."""
    blocks = _top_blocks(markup)
    texts = [_norm(re.sub(r"<!--.*?-->|<[^>]+>", " ", markup[a:b], flags=re.S)) for a, b, _ in blocks]
    after, unplaced, at, used = {}, [], 0, {}
    for v in videos:
        if watch_present(markup, v["url"]):
            continue
        for words, spot in v["anchors"]:
            # the same words under a different heading (repeated "Common Area"): move on to the next one
            first = at + 1 if used.get(words, spot) != spot else at
            order = list(range(first, len(blocks))) + list(range(0, first))
            hit = next((i for i in order if not blocks[i][2].startswith("ftj/") and words in texts[i]), None)
            if hit is not None:
                at, used[words] = hit, spot
                after.setdefault(hit, []).append(embed_block(v["url"]))
                break
        else:
            unplaced.append(v)
    for i in sorted(after, reverse=True):
        end = blocks[i][1]
        markup = markup[:end] + "\n\n" + "\n\n".join(after[i]) + markup[end:]
    if unplaced:                                  # no matching text: above the photo gallery / related links, else the end
        tail = next((a for a, b, name in _top_blocks(markup)          # the photo gallery sits in a "below" block
                     if name == "gallery" or (name == "ftj/sidebar-content" and '"position":"below"' in markup[a:a + 80])),
                    len(markup))
        added = "\n\n".join(embed_block(v["url"]) for v in unplaced)
        markup = markup[:tail].rstrip() + "\n\n" + added + ("\n\n" + markup[tail:] if tail < len(markup) else "")
    return markup, unplaced


def watch_present(markup: str, url: str) -> bool:
    """Is this video already embedded as a player in the markup?"""
    return f"\n{url.replace('&', '&amp;')}\n</div></figure>" in markup


def missing(markup: str, videos: list) -> list:
    return [v["url"] for v in videos if not watch_present(markup, v["url"])]
