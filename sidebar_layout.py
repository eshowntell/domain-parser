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


def move_to_sidebar(markup: str) -> tuple[str, list]:
    """Returns (markup, [what moved])."""
    heads = [h.lower() for h in getattr(config, "SIDEBAR_HEADINGS", ["additional resources"])]
    imgs = [i.lower() for i in getattr(config, "SIDEBAR_LAST_IMAGES", ["best-in-senior-living"])]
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
        elif any(s in markup[b["start"]:b["end"]].lower() for s in imgs) and b["name"] in ("image", "paragraph", "group"):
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
