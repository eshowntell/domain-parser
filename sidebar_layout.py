"""
sidebar_layout.py  --  Move certain pieces of a rewritten page into the right-hand sidebar.

Uses the "Sidebar content" block of wp-plugins/ftj-sidebar-bridge (position: top / bottom / last). Done in code
after the model answers, so it does not depend on the model remembering:

  * a heading named in config.SIDEBAR_HEADINGS (default "Additional Resources", any level) plus the paragraph /
    list blocks that directly follow it  ->  bottom of the sidebar (below the theme's green and tan boxes).
    The heading is shown as an H4, the size the theme uses for sidebar box titles.
  * any block containing an image named in config.SIDEBAR_LAST_IMAGES (default the Best-in-Senior-Living badge)
    ->  the very last thing in the sidebar.

Blocks already inside a sidebar block are left alone. Pages without these pieces are returned unchanged.
"""

import re

import config

_COMMENT = re.compile(r"<!--\s*(/?)wp:([\w/-]+)(\s+\{.*?\})?\s*(/?)-->", re.S)
OPEN = '<!-- wp:ftj/sidebar-content {"position":"%s"} -->'
CLOSE = "<!-- /wp:ftj/sidebar-content -->"


def _top_level(markup: str) -> list[dict]:
    """Split markup into top-level blocks: {name, start, end, attrs}. Text between blocks is ignored."""
    blocks, stack = [], []
    for m in _COMMENT.finditer(markup):
        closing, name, attrs, selfclose = m.group(1), m.group(2), m.group(3), m.group(4)
        if selfclose:
            if not stack:
                blocks.append({"name": name, "start": m.start(), "end": m.end(), "attrs": attrs or ""})
        elif closing:
            if stack and stack[-1][0] == name:
                _, start, a = stack.pop()
                if not stack:
                    blocks.append({"name": name, "start": start, "end": m.end(), "attrs": a})
        else:
            stack.append((name, m.start(), attrs or ""))
    return blocks


def _level(b: dict) -> int:
    m = re.search(r'"level"\s*:\s*(\d)', b["attrs"])
    return int(m.group(1)) if m else 2


def _text(markup: str, b: dict) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", markup[b["start"]:b["end"]])).strip().lower()


def _as_h4(block: str) -> str:
    block = re.sub(r'(<!--\s*wp:heading\s*\{[^}]*?"level"\s*:\s*)\d', r"\g<1>4", block)
    block = re.sub(r"<(/?)h[1-6]\b", r"<\g<1>h4", block)
    return block


def _norm(t: str) -> str:
    return re.sub(r"[-_\s]+", " ", t.lower())


def move_to_sidebar(markup: str) -> tuple[str, list]:
    """Returns (markup, [what moved])."""
    heads = [h.lower() for h in getattr(config, "SIDEBAR_HEADINGS", ["additional resources"])]
    # matched on the file name OR the alt text: uploads are renamed, so the old file name is gone, but the alt keeps the words
    imgs = [_norm(i) for i in getattr(config, "SIDEBAR_LAST_IMAGES", ["best-in-senior-living"])]
    blocks = _top_level(markup)
    take: dict[int, str] = {}          # block index -> position
    moved: list = []

    for i, b in enumerate(blocks):
        if b["name"] == "ftj/sidebar-content" or i in take:
            continue
        if b["name"] == "heading" and _text(markup, b) in heads:
            take[i] = "bottom"
            j = i + 1
            while j < len(blocks) and blocks[j]["name"] in ("paragraph", "list"):
                take[j] = "bottom"
                j += 1
            moved.append(_text(markup, b))
        elif any(s in _norm(markup[b["start"]:b["end"]]) for s in imgs) and b["name"] in ("image", "paragraph", "group"):
            take[i] = "last"
            moved.append("image: " + imgs[0])
    if not take:
        return markup, []

    pieces = {"bottom": [], "last": []}
    for i in sorted(take):
        b = blocks[i]
        part = markup[b["start"]:b["end"]]
        if b["name"] == "heading":
            part = _as_h4(part)
        pieces[take[i]].append(part)
    out = markup
    for i in sorted(take, reverse=True):                      # cut from the end so offsets stay valid
        out = out[:blocks[i]["start"]] + out[blocks[i]["end"]:]
    out = re.sub(r"\n{3,}", "\n\n", out).rstrip() + "\n"
    for pos in ("bottom", "last"):
        if pieces[pos]:
            out += "\n" + OPEN % pos + "\n" + "\n\n".join(pieces[pos]) + "\n" + CLOSE + "\n"
    return out, moved


def ensure_badge(markup: str, image_urls: list, media_map: dict, alts_by_id: dict) -> tuple[str, bool]:
    """If the page showed the award badge on the old site (config.SIDEBAR_LAST_IMAGES) and the model dropped it,
    put it back as the last sidebar block. Returns (markup, added)."""
    from html import escape
    names = [_norm(i) for i in getattr(config, "SIDEBAR_LAST_IMAGES", ["best-in-senior-living"])]
    for u in image_urls or []:
        e = media_map.get(u)
        if not (isinstance(e, dict) and e.get("id") and any(n in _norm(u) for n in names)):
            continue
        if f'wp-image-{e["id"]}' in markup or e["url"] in markup:
            return markup, False
        alt = escape(alts_by_id.get(str(e["id"]), "") or "Best in Senior Living award badge", quote=True)
        block = (OPEN % "last" + f'\n<!-- wp:image {{"id":{e["id"]},"sizeSlug":"large","linkDestination":"none"}} -->\n'
                 f'<figure class="wp-block-image size-large"><img src="{e["url"]}" alt="{alt}" class="wp-image-{e["id"]}"/></figure>\n'
                 f'<!-- /wp:image -->\n' + CLOSE)
        return markup.rstrip() + "\n\n" + block + "\n", True
    return markup, False


def link_badge(markup: str, links: list) -> tuple[str, str]:
    """Wrap the award badge (the image in the last sidebar block) in its original link, taken from the page's link
    inventory (a link around an image whose file name matches config.SIDEBAR_LAST_IMAGES). Returns (markup, href)."""
    names = [_norm(i) for i in getattr(config, "SIDEBAR_LAST_IMAGES", ["best-in-senior-living"])]
    link = next((l for l in links or [] if l.get("img_src") and any(n in _norm(l["img_src"]) for n in names)), None)
    if not link:
        return markup, ""
    m = None
    for m in re.finditer(r'<!-- wp:ftj/sidebar-content \{"position":"last"\} -->.*?<!-- /wp:ftj/sidebar-content -->', markup, re.S):
        pass
    if not m or "<a " in m.group(0):
        return markup, ""
    seg = re.sub(r"(<img\b[^>]*>)", lambda i: f'<a href="{link["abs"]}" target="_blank" rel="noopener">{i.group(1)}</a>', m.group(0), count=1)
    return markup[:m.start()] + seg + markup[m.end():], link["abs"]


def hero_first(markup: str) -> tuple[str, bool]:
    """A page that opens with exactly one intro paragraph and then a single image (before any heading) gets the image
    first: title, [AI question + answer added later], hero image, intro paragraph. Anything else is left alone."""
    blocks = _top_level(markup)
    body = [i for i, b in enumerate(blocks) if b["name"] != "ftj/sidebar-content"]
    if len(body) < 2 or body[1] != body[0] + 1:                      # first two content blocks must be neighbours
        return markup, False
    p, im = blocks[body[0]], blocks[body[1]]
    if p["name"] != "paragraph" or im["name"] != "image":
        return markup, False
    para, img = markup[p["start"]:p["end"]], markup[im["start"]:im["end"]]
    return markup[:p["start"]] + img + "\n\n" + para + markup[im["end"]:], True


def _img_info(block_markup: str):
    """(src, alt, id) of a plain image block, or None when it has a link or a caption (those are left alone)."""
    if "<a " in block_markup or "<figcaption" in block_markup:
        return None
    m = re.search(r'<img[^>]*\ssrc="([^"]+)"', block_markup)
    if not m:
        return None
    alt = re.search(r'\salt="([^"]*)"', block_markup)
    mid = re.search(r'wp-image-(\d+)', block_markup)
    return m.group(1), (alt.group(1) if alt else ""), (mid.group(1) if mid else "")


def intro_media_text(markup: str) -> tuple[str, bool]:
    """A page that opens with ONE short intro paragraph and ONE picture (either order), followed by a heading, gets the
    picture as the editor's own "align right" image placed first, so the text wraps around it (like the old site).
    Longer intros keep the hero_first treatment instead."""
    blocks = _top_level(markup)
    body = [i for i, b in enumerate(blocks) if b["name"] != "ftj/sidebar-content"]
    if len(body) < 2 or body[1] != body[0] + 1:
        return markup, False
    a, b = blocks[body[0]], blocks[body[1]]
    if {a["name"], b["name"]} != {"paragraph", "image"}:
        return markup, False
    nxt = blocks[body[2]] if len(body) > 2 else None
    if nxt is not None and nxt["name"] != "heading":
        return markup, False
    p, im = (a, b) if a["name"] == "paragraph" else (b, a)
    para, img = markup[p["start"]:p["end"]], markup[im["start"]:im["end"]]
    n_words = len(re.sub(r"<[^>]+>", "", para).split())
    if not (getattr(config, "INTRO_MEDIA_MIN_WORDS", 20) <= n_words <= getattr(config, "INTRO_MEDIA_MAX_WORDS", 80)):
        return markup, False
    info = _img_info(img)
    if not info:
        return markup, False
    src, alt, mid = info
    mid_attr = f'"id":{mid},' if mid else ""
    cls = f' wp-image-{mid}' if mid else ""
    mt = (f'<!-- wp:image {{{mid_attr}"sizeSlug":"full","linkDestination":"none","align":"right","className":"ftj-intro-float"}} -->\n'
          f'<figure class="wp-block-image alignright size-full ftj-intro-float"><img src="{src}" alt="{alt}" class="{cls.strip()}"/></figure>\n'
          f'<!-- /wp:image -->\n\n{para}')
    return markup[:a["start"]] + mt + markup[b["end"]:], True


def add_form_placeholders(markup: str, forms: list) -> tuple[str, int]:
    """Gravity Forms and MapPress maps are not in the scraped text. Each one the old page had gets a placeholder block
    where it sat (after the block holding the text just above it), so the real form / map can be dropped in later."""
    n = 0
    for f in forms or []:
        is_map = f.get("kind") == "map"
        label = "Map goes here (MapPress)" if is_map else "Gravity form goes here"
        cls = "ftj-form-placeholder ftj-map-placeholder" if is_map else "ftj-form-placeholder"
        note = f'<!-- map: {f.get("note", "")} -->' if is_map else f'<!-- gravity-form-id:{f.get("id", "")} -->'
        ph = (f'<!-- wp:group {{"className":"{cls}"}} -->\n<div class="wp-block-group {cls}">'
              f'<!-- wp:paragraph {{"align":"center"}} --><p class="has-text-align-center">{label}</p><!-- /wp:paragraph -->'
              f'{note}</div>\n<!-- /wp:group -->')
        blocks = [b for b in _top_level(markup) if b["name"] != "ftj/sidebar-content"]
        key = _norm(f.get("after", ""))[:50]
        at = None
        if key:
            for b in blocks:
                if key in _norm(_text(markup, b)):
                    at = b["end"]
                    break
        if at is None:                                   # not found: after the last body block that is not the gallery
            body = [b for b in blocks if b["name"] != "gallery"]
            at = body[-1]["end"] if body else len(markup)
        markup = markup[:at] + "\n\n" + ph + markup[at:]
        n += 1
    return markup, n


# ── Buttons: no lone button at the top of the page; "Schedule a Tour" lives in the sidebar ───────────────────
def _button_children(markup: str, b: dict) -> tuple[int, int, list]:
    """For a top-level wp:buttons block: (inner_start, inner_end, child blocks with offsets into `markup`)."""
    seg = markup[b["start"]:b["end"]]
    open_end = b["start"] + _COMMENT.match(seg).end()
    close_start = b["start"] + seg.rfind("<!-- /wp:buttons")
    div_end = markup.rfind("</div>", open_end, close_start)          # the wrapper div's closing tag
    kids = _top_level(markup[open_end:div_end])
    for k in kids:
        k["start"] += open_end
        k["end"] += open_end
    return open_end, div_end, kids

# ── Paragraph length and video button labels (layout only: no word of the source is changed except a video label) ───
_INLINE = ("a", "strong", "em", "b", "i", "span", "mark", "u", "sup", "sub")
_ABBR = {"dr", "mr", "mrs", "ms", "st", "apt", "no", "vs", "etc", "jr", "sr", "inc", "ft", "sq", "approx", "fig", "mt",
         "e.g", "i.e", "a.m", "p.m", "u.s", "ave", "blvd", "dept", "est"}


def _balanced(fragment: str) -> bool:
    """True when the fragment closes every inline tag it opens (so it can stand as its own paragraph)."""
    for t in _INLINE:
        if len(re.findall(rf"<{t}[\s>]", fragment)) != len(re.findall(rf"</{t}>", fragment)):
            return False
    return fragment.rfind("<") <= fragment.rfind(">")


def sentences_html(inner: str) -> list:
    """Split the inside of a <p> into sentences without cutting a link/emphasis in two or splitting on 'Dr.', 'Apt.', 'a.m.'."""
    cuts, last = [], 0
    for m in re.finditer(r"([.!?]+[\"”’)]*)(\s+)(?=[\"“(\u2018]?[A-Z0-9])", inner):
        left = inner[last:m.end(1)]
        whole = inner[:m.end(1)]
        if not _balanced(left) or whole.rfind("<") > whole.rfind(">"):
            continue
        word = re.sub(r"<[^>]+>", "", left).split()[-1] if re.sub(r"<[^>]+>", "", left).split() else ""
        w = word.rstrip('.!?"”’)').lower()
        if m.group(1)[0] == "." and (w in _ABBR or (len(w) == 1 and w.isalpha()) or re.fullmatch(r"\d+", w) and len(w) < 3 and False):
            continue
        cuts.append((m.end(1), m.end(2)))
        last = m.end(2)
    out, pos = [], 0
    for a, b in cuts:
        out.append(inner[pos:a])
        pos = b
    out.append(inner[pos:])
    return [x for x in out if x.strip()]


def split_long_paragraphs(markup: str, max_sentences: int = 4) -> tuple[str, int]:
    """A paragraph of more than max_sentences sentences becomes several paragraphs of about equal length. Words are untouched.
       Paragraphs inside the review-only block are left alone."""
    head, sep, tail = markup.partition('<!-- wp:group {"className":"ftj-review-note"}')
    n_split = 0

    def fix(m):
        nonlocal n_split
        pattrs, inner = m.group(2), m.group(3)
        if "<!-- wp:" in inner or "<p" in inner:
            return m.group(0)
        sents = sentences_html(inner)
        if len(sents) <= max_sentences:
            return m.group(0)
        k = -(-len(sents) // max_sentences)
        size = -(-len(sents) // k)
        groups = [" ".join(sents[i:i + size]) for i in range(0, len(sents), size)]
        n_split += 1
        return "\n\n".join(f"<!-- wp:paragraph{m.group(1)}-->\n<p{pattrs}>{g}</p>\n<!-- /wp:paragraph -->" for g in groups)

    head = re.sub(r"<!-- wp:paragraph((?:\s+\{[^>]*\})?\s*)-->\s*<p((?:\s[^>]*)?)>(.*?)</p>\s*<!-- /wp:paragraph -->", fix, head, flags=re.S)
    return head + sep + tail, n_split


_VIDEO_HOSTS = ("youtube.com", "youtu.be", "vimeo.com")


def shorten_video_buttons(markup: str, max_len: int = 28) -> tuple[str, list]:
    """A video button label longer than max_len loses its leading 'View/Watch/See' and the words 'Common Area'; if it is still
       too long it becomes 'Watch the Video'. Returns (markup, ["old -> new", ...])."""
    changed = []

    def fix(m):
        href, label = m.group(2), m.group(4)
        plain = re.sub(r"<[^>]+>", "", label).strip()
        if "<" in label or not (any(h in href.lower() for h in _VIDEO_HOSTS) or "video" in plain.lower()) or len(plain) <= max_len:
            return m.group(0)
        new = re.sub(r"^(view|watch|see)\s+(the\s+)?", "", plain, flags=re.I)
        new = re.sub(r"\bcommon\s+area\b\s*", "", new, flags=re.I).strip()
        new = (new[:1].upper() + new[1:]) if new else new
        if not new or len(new) > max_len:
            new = "Watch the Video"
        changed.append(f"{plain} -> {new}")
        return m.group(1) + m.group(2) + m.group(3) + new + "</a>"

    out = re.sub(r'(<a\b[^>]*?href=")([^"]*)("[^>]*wp-block-button__link[^>]*>|[^>]*>)([^<]*(?:<[^/][^>]*>[^<]*)*?)</a>',
                 lambda m: fix(m) if "wp-block-button__link" in m.group(0)[:m.group(0).find(">") + 1] else m.group(0), markup, flags=re.S)
    return out, changed



def dedupe_gallery_images(markup: str) -> tuple[str, int]:
    """A photo that is already in the album is not repeated as its own image block in the body. The page's first image (the
       hero) and anything inside a sidebar block stay. Returns (markup, number removed)."""
    gal = set()
    for g in re.findall(r"<!-- wp:gallery.*?<!-- /wp:gallery -->", markup, flags=re.S):
        gal.update(re.findall(r'<img[^>]*\bsrc="([^"]+)"', g))
    if not gal:
        return markup, 0
    blocks = _top_level(markup)
    first_img = next((i for i, b in enumerate(blocks) if b["name"] == "image"), None)
    drop = []
    for i, b in enumerate(blocks):
        if b["name"] in ("ftj/sidebar-content", "gallery", "buttons", "heading", "paragraph", "list") or i == first_img:
            continue
        chunk = markup[b["start"]:b["end"]]
        srcs = re.findall(r'<img[^>]*\bsrc="([^"]+)"', chunk)
        text = re.sub(r"<!--.*?-->|<[^>]+>|\s+", "", chunk, flags=re.S)
        if srcs and not text and all(u in gal for u in srcs):          # a picture, or a grid of pictures with no words: all of it is in the album
            drop.append((b["start"], b["end"]))
    out = markup
    for s_, e_ in sorted(drop, reverse=True):
        out = out[:s_] + out[e_:]
    return re.sub(r"\n{3,}", "\n\n", out), len(drop)


def _row_fraction(texts: list) -> float:
    """Rough share of the content column a one-row button group would take (label length -> pixels)."""
    ch = getattr(config, "BUTTON_CHAR_PX", 5.5)
    pad = getattr(config, "BUTTON_PAD_PX", 28)
    gap = getattr(config, "BUTTON_GAP_PX", 8)
    col = getattr(config, "BUTTON_COLUMN_PX", 610)
    return (sum(ch * len(t) + pad for t in texts) + gap * (len(texts) - 1)) / col


def _group_stays(texts: list) -> bool:
    """A body button group stays on the page only when it is a real row: two or more buttons that fit on one line and
    fill between BUTTON_ROW_FIT (default 75%) and 95% of the column. Anything else goes to the sidebar."""
    lo, hi = getattr(config, "BUTTON_ROW_FIT", (0.75, 0.95))
    return len(texts) >= 2 and lo <= _row_fraction(texts) <= hi


def consolidate_buttons(markup: str) -> tuple[str, list]:
    """Body button groups go to the sidebar, except a group that is a real row (see _group_stays).
    1) A button whose text is in config.SIDEBAR_BUTTON_TEXTS (default "Schedule a Tour") always goes, duplicates merged.
    2) The group that opens the page, and a small "Pricing" call-to-action section, always go.
    3) A group under a "Related links" heading (added by the link repair) goes to the end of the sidebar's
       resources block, heading and all.
    Buttons go into the sidebar's existing top button group (or a new block at the top of the sidebar)."""
    texts = [t.lower() for t in getattr(config, "SIDEBAR_BUTTON_TEXTS", ["schedule a tour"])]
    rel_heads = [h.lower() for h in getattr(config, "SIDEBAR_RELATED_HEADINGS", ["related links"])]
    blocks = _top_level(markup)
    taken: list[tuple[int, int, str]] = []                  # (start, end, text) of button blocks to move
    related: list[tuple[int, int, str]] = []                # buttons that go under "Related links" in the sidebar
    drop_blocks: list[tuple[int, int]] = []                 # whole blocks to delete (became empty)
    moved: list[str] = []

    # A small "call to action" section (heading in config.SIDEBAR_CTA_HEADINGS, default "Pricing", then up to two short
    # paragraphs, then a button group) is a lone button with a pointer sentence: the sentence and heading are dropped
    # and the button(s) go to the sidebar.
    cta_heads = [h.lower() for h in getattr(config, "SIDEBAR_CTA_HEADINGS", ["pricing"])]
    cta: dict[int, list[int]] = {}                          # buttons block index -> heading/paragraph block indexes to delete
    for i, b in enumerate(blocks):
        if b["name"] == "heading" and _text(markup, b) in cta_heads:
            j, paras = i + 1, []
            while j < len(blocks) and blocks[j]["name"] == "paragraph" and len(_text(markup, blocks[j])) <= 250 and len(paras) < 2:
                paras.append(j)
                j += 1
            if j < len(blocks) and blocks[j]["name"] == "buttons":
                cta[j] = [i] + paras

    first_content = next((i for i, b in enumerate(blocks) if b["name"] != "ftj/sidebar-content"), None)
    for i, b in enumerate(blocks):
        if b["name"] != "buttons":
            continue
        _, _, kids = _button_children(markup, b)
        kids = [k for k in kids if k["name"] == "button"]
        labels = [_text(markup, k) for k in kids if not any(t in _text(markup, k) for t in texts)]   # the Schedule-a-Tour button leaves anyway: measure the rest
        is_rel = i > 0 and blocks[i - 1]["name"] == "heading" and _text(markup, blocks[i - 1]) in rel_heads
        lone_top = (i == first_content)                       # the group that opens the page (any size) joins the sidebar
        goes_all = is_rel or lone_top or i in cta or not _group_stays(labels)
        picked = [k for k in kids if goes_all or any(t in _text(markup, k) for t in texts)]
        if i in cta and picked:
            for n in cta[i]:
                drop_blocks.append((blocks[n]["start"], blocks[n]["end"]))
            moved.append("CTA section dropped: " + _text(markup, blocks[cta[i][0]]))
        for k in picked:
            (related if is_rel else taken).append((k["start"], k["end"], markup[k["start"]:k["end"]]))
        if is_rel and picked:
            drop_blocks.append((blocks[i - 1]["start"], blocks[i - 1]["end"]))
        if picked and len(picked) == len(kids):
            drop_blocks.append((b["start"], b["end"]))
        elif picked:
            for k in picked:
                drop_blocks.append((k["start"], k["end"]))
    if not taken and not related:
        return markup, []

    def _uniq(items):
        seen, parts = set(), []
        for _, _, part in items:
            key = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", part)).strip().lower() + "|" + ",".join(re.findall(r'href="([^"]*)"', part))
            if key not in seen:
                seen.add(key)
                parts.append(part.strip())
                moved.append(re.sub(r"<[^>]+>", "", part).strip())
        return parts
    parts, rel_parts = _uniq(taken), _uniq(related)

    out = markup
    for s, e in sorted(set(drop_blocks), reverse=True):
        out = out[:s] + out[e:]
    out = re.sub(r"\n{3,}", "\n\n", out)

    if parts:
        sidebars = [b for b in _top_level(out) if b["name"] == "ftj/sidebar-content" and '"position":"bottom"' not in b["attrs"]
                    and '"position":"last"' not in b["attrs"]]
        target = next((b for b in sidebars if "<!-- wp:buttons" in out[b["start"]:b["end"]]), None)
        if target:                                              # join the existing group of sidebar buttons
            seg = out[target["start"]:target["end"]]
            bpos = seg.rfind("<!-- /wp:buttons")
            div = seg.rfind("</div>", 0, bpos)
            seg = seg[:div] + "\n" + "\n".join(parts) + "\n" + seg[div:]
            out = out[:target["start"]] + seg + out[target["end"]:]
        else:                                                   # no sidebar buttons: new block at the top of the sidebar
            new = (OPEN % "top" + '\n<!-- wp:buttons {"className":"ftj-button-grid"} --><div class="wp-block-buttons ftj-button-grid">\n'
                   + "\n".join(parts) + "\n</div><!-- /wp:buttons -->\n" + CLOSE + "\n\n")
            first = sidebars[0]["start"] if sidebars else len(out)
            out = out[:first] + (new if sidebars else "\n" + new.rstrip() + "\n") + out[first:]

    if rel_parts:                                               # under the resources list, as a stacked set of buttons
        heading = ('<!-- wp:heading {"level":4} -->\n<h4 class="wp-block-heading">Related links</h4>\n<!-- /wp:heading -->\n'
                   '<!-- wp:buttons {"className":"ftj-sidebar-links"} --><div class="wp-block-buttons ftj-sidebar-links">\n'
                   + "\n".join(rel_parts) + "\n</div><!-- /wp:buttons -->\n")
        bottoms = [b for b in _top_level(out) if b["name"] == "ftj/sidebar-content" and '"position":"bottom"' in b["attrs"]]
        if bottoms:                                             # the end of the last resources block
            b = bottoms[-1]
            seg = out[b["start"]:b["end"]]
            close = seg.rfind("<!-- /wp:ftj/sidebar-content")
            seg = seg[:close] + heading + seg[close:]
            out = out[:b["start"]] + seg + out[b["end"]:]
        else:                                                   # no resources block: a new bottom block after the last sidebar block
            sbs = [b for b in _top_level(out) if b["name"] == "ftj/sidebar-content" and '"position":"last"' not in b["attrs"]]
            at = sbs[-1]["end"] if sbs else len(out)
            out = out[:at] + "\n\n" + OPEN % "bottom" + "\n" + heading + CLOSE + out[at:]
    return out, moved


def media_text_to_float(markup: str) -> tuple[str, int]:
    """Turn an earlier intro media-text block (class ftj-intro-media) into a right-aligned image followed by its paragraph."""
    n = 0
    for m in list(re.finditer(r'<!-- wp:media-text \{[^}]*"ftj-intro-media"\} -->.*?<!-- /wp:media-text -->', markup, re.S))[::-1]:
        seg = m.group(0)
        im = re.search(r'<img src="([^"]+)" alt="([^"]*)" class="[^"]*?(?:wp-image-(\d+))?[^"]*"/>', seg)
        para = re.search(r'<div class="wp-block-media-text__content">(.*?)</div><figure', seg, re.S)
        if not im or not para:
            continue
        src, alt, mid = im.group(1), im.group(2), im.group(3) or ""
        ia = f'"id":{mid},' if mid else ""
        cl = f"wp-image-{mid}" if mid else ""
        new = (f'<!-- wp:image {{{ia}"sizeSlug":"full","linkDestination":"none","align":"right","className":"ftj-intro-float"}} -->\n'
               f'<figure class="wp-block-image alignright size-full ftj-intro-float"><img src="{src}" alt="{alt}" class="{cl}"/></figure>\n'
               f'<!-- /wp:image -->\n\n{para.group(1).strip()}')
        markup = markup[:m.start()] + new + markup[m.end():]
        n += 1
    return markup, n


def strip_stray_x(markup: str) -> tuple[str, int]:
    """The old site's lightbox plugin left its close button ("x") in the text: drop a paragraph that is only "x", and a
    trailing " x" at the end of a paragraph."""
    n0 = len(markup)
    markup = re.sub(r'<!-- wp:paragraph[^>]*-->\s*<p[^>]*>\s*[xX×]\s*</p>\s*<!-- /wp:paragraph -->\s*', '', markup)
    markup = re.sub(r'(\S)\s+[xX×]\s*(</p>)', r'\1\2', markup)
    return markup, n0 - len(markup)
