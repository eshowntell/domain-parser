"""
7g_timeline.py - put each timeline entry's full story on the timeline page, in a collapsed Details block.

    python 7g_timeline.py            # dry run
    python 7g_timeline.py --apply    # patch the built timeline draft

The old timeline's "READ MORE" links open separate entry pages that are not carried over. This replaces each link with
the entry's own words and pictures (no AI, nothing reworded). The page is patched, not rebuilt, and a second run finds
nothing to do. Run it before 7f_link_rewrite.py, which brings the pictures into the media library.

data/07g_timeline.json records old entry address -> timeline page for the redirect list.
"""
import argparse
import json
import os
import re
import sys
from html import escape, unescape
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup, NavigableString, Tag

import config
import wp_paths

PAGE = "/about-us/our-story/timeline"
OLD_PAGE = "/timeline/"
OLD = config.SITE_URL.rstrip("/")
AUTH = (config.NEW_WP_USERNAME, config.NEW_WP_APP_PASSWORD)
WP = config.NEW_SITE_URL.rstrip("/") + "/wp-json/wp/v2"
RECORD = os.path.join(config.DATA_DIR, "07g_timeline.json")
ENTRY = r'(?:https?://[^"/]+)?/blog/timeline-item/[^"]+'
INLINE = re.compile(r'<!-- wp:paragraph -->\s*<p><a href="(' + ENTRY + r')">[^<]*</a></p>\s*<!-- /wp:paragraph -->')
BUTTON = re.compile(r'<!-- wp:button --><div class="wp-block-button"><a [^>]*href="' + ENTRY
                    + r'"[^>]*>[^<]*</a></div><!-- /wp:button -->\s*')


def tidy(content):
    """The page build left a half-written "<!-- wp:" line and closed the sidebar block with the wrong name."""
    content = re.sub(r"<!-- wp:[ \t]*\n\s*(?=<!-- wp:)", "", content)
    if "<!-- wp:post-content" not in content:
        content = content.replace("<!-- /wp:post-content -->", "<!-- /wp:ftj/sidebar-content -->")
    return content


def unpaired(content):
    """Block names whose opening and closing markers do not nest."""
    stack = []
    for closing, name, single in re.findall(r"<!-- (/?)wp:([\w/-]+)(?:\s+\{.*?\})?\s*(/?)-->", content, re.S):
        if single:
            continue
        if not closing:
            stack.append(name)
        elif not stack or stack.pop() != name:
            return name
    return stack[-1] if stack else ""


def soup_of(address):
    r = requests.get(urljoin(OLD + "/", address), timeout=120)
    r.raise_for_status()
    return BeautifulSoup(r.text, "lxml")


def full_size(src):
    return re.sub(r"-\d+x\d+(\.\w+)$", r"\1", urljoin(OLD + "/", src.split("?")[0]))


def paragraph(markup):
    return f"<!-- wp:paragraph -->\n<p>{markup}</p>\n<!-- /wp:paragraph -->"


def heading(level, text):
    return (f'<!-- wp:heading {{"level":{level}}} -->\n<h{level} class="wp-block-heading">{escape(text, quote=False)}'
            f"</h{level}>\n<!-- /wp:heading -->")


def image(img):
    return ('<!-- wp:image {"sizeSlug":"large","linkDestination":"none"} -->\n<figure class="wp-block-image size-large">'
            f'<img src="{escape(full_size(img["src"]))}" alt="{escape(img.get("alt") or "")}"/></figure>\n<!-- /wp:image -->')


def inline(node):
    """Text with its links and emphasis; everything else is unwrapped."""
    if isinstance(node, NavigableString):
        return escape(str(node), quote=False)
    if node.name in ("img", "style", "script"):
        return ""
    if node.name == "br":
        return "<br>"
    inside = "".join(inline(c) for c in node.children)
    if node.name in ("strong", "b", "em", "i") and inside.strip():
        tag = {"b": "strong", "i": "em"}.get(node.name, node.name)
        return f"<{tag}>{inside}</{tag}>"
    if node.name == "a" and node.get("href") and inside.strip():
        return f'<a href="{escape(urljoin(OLD + "/", node["href"]))}">{inside}</a>'
    return inside


def blocks(node):
    """The blocks for the children of one piece of the old markup, in order."""
    out, loose = [], []

    def flush():
        text = re.sub(r"\s+", " ", "".join(loose).replace("\xa0", " ")).strip()
        loose.clear()
        if text:
            out.append(paragraph(text))

    for c in node.children:
        if isinstance(c, Tag) and c.name in ("style", "script", "h1"):
            continue
        if isinstance(c, Tag) and "gallery" in (c.get("class") or []):
            flush()
            pictures = [image(i) for i in c.find_all("img", src=True)]
            if pictures:
                out.append('<!-- wp:gallery {"linkTo":"none"} -->\n<figure class="wp-block-gallery has-nested-images '
                           'columns-default is-cropped">' + "\n".join(pictures) + "</figure>\n<!-- /wp:gallery -->")
        elif isinstance(c, Tag) and c.name == "p":
            flush()
            out += [image(i) for i in c.find_all("img", src=True)]
            loose.append(inline(c))
            flush()
        elif isinstance(c, Tag) and re.fullmatch("h[2-6]", c.name):
            flush()
            out.append(heading(4, c.get_text(" ", strip=True)))
        elif isinstance(c, Tag) and c.name in ("ul", "ol"):
            flush()
            items = "".join(f"<!-- wp:list-item -->\n<li>{inline(li)}</li>\n<!-- /wp:list-item -->"
                            for li in c.find_all("li", recursive=False))
            tag = ' {"ordered":true}' if c.name == "ol" else ""
            out.append(f'<!-- wp:list{tag} -->\n<{c.name} class="wp-block-list">{items}</{c.name}>\n<!-- /wp:list -->')
        elif isinstance(c, Tag) and c.name in ("div", "section", "figure", "blockquote", "table", "dl", "dt", "dd"):
            flush()
            out += blocks(c)
        elif isinstance(c, Tag) and c.name == "img":
            flush()
            out.append(image(c))
        else:
            loose.append(inline(c))
    flush()
    return out


def story(address):
    """(the Details block for one entry, its word count)."""
    post = soup_of(address).select_one("#main .post")
    if post is None or post.h1 is None:
        sys.exit(f"the entry page has no story where expected: {address}")
    inner = "\n\n".join(blocks(post))
    words = len(re.sub(r"<!--.*?-->|<[^>]+>", " ", inner, flags=re.S).split())
    return ('<!-- wp:details -->\n<details class="wp-block-details"><summary>Read the full story</summary>\n'
            f"{inner}</details>\n<!-- /wp:details -->"), words


def later_items(soup, after):
    """The old timeline's items from the decade after `after`, as headings, summaries and stories. The page build ran
    these together into one block of text, so they are taken from the old page again."""
    out, stories, group = [], {}, None
    for item in soup.select("div.bold_timeline_item"):
        year = item.select_one(".bold_timeline_item_header_supertitle")
        year = year.get_text(" ", strip=True) if year else ""
        first = re.search(r"(19|20)\d\d", year)
        if not first or int(first.group()) <= after:
            continue
        holder = item.find_parent("div", class_="bold_timeline_group")
        if holder is not None and holder is not group:
            group = holder
            anchor = holder.find_previous(id=re.compile(r"^\d{4}s$"))
            name = anchor.find_parent("h2") if anchor else None
            if name:
                out.append(heading(2, name.get_text(" ", strip=True)))
        title = item.select_one(".bold_timeline_item_header_title")
        out.append(heading(3, f"{year} {title.get_text(' ', strip=True) if title else ''}".strip()))
        body = item.select_one(".bold_timeline_item_text_inner")
        if body is None:
            continue
        link = body.find("a", href=re.compile("timeline-item"))
        address = None
        if link:
            address = urljoin(OLD + "/", link["href"])
            (link.find_parent("p") or link).decompose()
        out += blocks(body)
        if address:
            out.append(story(address)[0])
            stories[address] = True
    return out, stories


def main():
    ap = argparse.ArgumentParser(description="Full timeline stories on the timeline page")
    ap.add_argument("--apply", action="store_true", help="write the change (default: dry run)")
    a = ap.parse_args()
    page = wp_paths.find(PAGE)
    if not page or wp_paths.is_stub(page):
        print(f"{PAGE} is not built yet: nothing to do.")
        return
    content = tidy(page["content"]["raw"].replace("\r\n", "\n"))
    if not re.search(ENTRY, content):
        print("No entry links left on the timeline page: nothing to do.")
        return

    done, words = {}, 0

    def swap(m):
        nonlocal words
        address = urljoin(OLD + "/", unescape(m.group(1)))
        block, n = story(address)
        done[address] = True
        words += n
        return block

    out = INLINE.sub(swap, content)

    # entries whose link never made it into the body (it sits in the "Related links" buttons)
    loose = {urljoin(OLD + "/", u) for u in re.findall(r'href="(' + ENTRY + r')"', out)} - set(done)
    if loose:
        years = [int(y) for u in done for y in re.findall(r"timeline-item/(\d{4})", u)]
        extra, stories = later_items(soup_of(OLD_PAGE), max(years))
        done.update(stories)
        missing = loose - set(stories)
        if missing:
            sys.exit(f"could not place {len(missing)} entries, page left as it is: {sorted(missing)[:3]}")
        # the run-together text starts at the paragraph that swallowed the next decade's heading
        blob = re.search(r"<!-- wp:paragraph -->\s*<p>READ MORE (?:Expand )?\d{4}s:", out)
        side = out.find("<!-- wp:ftj/sidebar-content", blob.start() if blob else 0)
        side = side if side >= 0 else len(out)
        if blob:
            last = out.rfind("<!-- wp:details -->", blob.start(), side)
            if last < 0:
                sys.exit("the last story is not where expected; page left as it is")
            out = out[:blob.start()] + out[last:side].rstrip() + "\n\n" + "\n\n".join(extra) + "\n\n" + out[side:]
            # its review note only listed the sentences that are now back in place
            out = re.sub(r'\s*<!-- wp:group \{"className":"ftj-review-note"\} -->.*?</div>\s*<!-- /wp:group -->', "",
                         out, flags=re.S)
        else:
            out = out[:side] + "\n\n".join(extra) + "\n\n" + out[side:]
    out = BUTTON.sub("", out)

    bad = unpaired(out)
    if bad:
        sys.exit(f"the patched page has an unpaired '{bad}' block; page left as it is")
    print(f"{len(done)} entry stories on {PAGE} (page {page['id']}); page goes from "
          f"{len(content.split())} to {len(out.split())} words of markup")
    if not a.apply:
        print("Dry run. Re-run with --apply.")
        return
    backup = os.path.join(config.DATA_DIR, "07g_timeline_before.html")
    if not os.path.exists(backup):
        with open(backup, "w", encoding="utf-8", newline="") as f:
            f.write(content)
    r = requests.post(f"{WP}/pages/{page['id']}", json={"content": out}, auth=AUTH, timeout=120)
    r.raise_for_status()
    with open(RECORD, "w", encoding="utf-8") as f:
        json.dump({u: PAGE for u in sorted(done)}, f, indent=1)
    print(f"Saved. Addresses -> {RECORD}")


if __name__ == "__main__":
    main()
