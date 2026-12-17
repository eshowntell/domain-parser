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


def consolidate_buttons(markup: str) -> tuple[str, list]:
    """1) Any button whose text is in config.SIDEBAR_BUTTON_TEXTS (default "Schedule a Tour") is taken out of the
    page body (duplicates merged into one). 2) A lone button that opens the page (first content block is a
    wp:buttons holding exactly one button) is taken out too. 3) They go into the sidebar's existing top button
    group; if the sidebar has none, into a new block at the very top of the sidebar."""
    texts = [t.lower() for t in getattr(config, "SIDEBAR_BUTTON_TEXTS", ["schedule a tour"])]
    blocks = _top_level(markup)
    taken: list[tuple[int, int, str]] = []                  # (start, end, text) of button blocks to move
    drop_blocks: list[tuple[int, int]] = []                 # whole buttons blocks to delete (became empty)
    moved: list[str] = []

    first_content = next((i for i, b in enumerate(blocks) if b["name"] != "ftj/sidebar-content"), None)
    for i, b in enumerate(blocks):
        if b["name"] != "buttons":
            continue
        _, _, kids = _button_children(markup, b)
        kids = [k for k in kids if k["name"] == "button"]
        lone_top = (i == first_content and len(kids) == 1)
        picked = [k for k in kids if lone_top or any(t in _text(markup, k) for t in texts)]
        for k in picked:
            taken.append((k["start"], k["end"], markup[k["start"]:k["end"]]))
        if picked and len(picked) == len(kids):
            drop_blocks.append((b["start"], b["end"]))
        elif picked:
            for k in picked:
                drop_blocks.append((k["start"], k["end"]))
    if not taken:
        return markup, []

    seen, parts = set(), []
    for _, _, part in taken:
        key = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", part)).strip().lower() + "|" + ",".join(re.findall(r'href="([^"]*)"', part))
        if key not in seen:
            seen.add(key)
            parts.append(part.strip())
            moved.append(re.sub(r"<[^>]+>", "", part).strip())

    out = markup
    for s, e in sorted(set(drop_blocks), reverse=True):
        out = out[:s] + out[e:]
    out = re.sub(r"\n{3,}", "\n\n", out)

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
    return out, moved
