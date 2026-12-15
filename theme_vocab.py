"""
theme_vocab.py  --  The one place that says what the installed theme offers.

The prompts (6_rewrite_pages.py, 6c_prep_pages.py, rewrite_utils.py) and the check (theme_lint.py) both read this, so they
cannot drift apart. The vocabulary is read FROM THE THEME (theme.json palette, registered block styles, page templates, ACF
blocks) into theme_vocab.json, which is committed so any machine can use it without the theme folder:

    python theme_vocab.py --refresh      re-read the theme (after the agency updates it) and rewrite theme_vocab.json
    python theme_vocab.py                print what the pipeline will tell the model

RESERVE_COLORS are colors the old plan used that the theme does NOT have. They are kept on file for future color work and are
never offered to the model: a class like has-teal-button-color does nothing unless the theme (or Additional CSS) defines it.
"""

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config

SNAPSHOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "theme_vocab.json")

# Not in the theme. Kept for later; NOT offered to the model. {name: hex}
RESERVE_COLORS = {
    "green-dark":    "#367c2b",
    "green-darker":  "#2d5a3d",
    "teal-button":   "#1a5c4e",
    "orange-button": "#D48103",
    "tan-light":     "#f9f5e9",   # the theme's light_tan is #f9f7ea
    "grey-light":    "#d8d5cc",
}

# The only custom classes / blocks that are ours (everything else custom is retired).
OUR_CLASSES = ["ftj-button-grid", "ftj-roobrik", "ftj-embed-placeholder", "ftj-image-placeholder", "ftj-sidebar-bridge", "ai-summary"]
OUR_BLOCKS = ["ftj/sidebar-content"]

# Core styles WordPress itself provides (not registered by the theme).
CORE_STYLES = ["default", "rounded", "outline", "fill", "wide", "dots", "plain", "stripes"]


def kebab(slug: str) -> str:
    return slug.replace("_", "-")


def refresh() -> dict:
    d = config.THEME_DIR
    if not d or not os.path.isdir(d):
        sys.exit("Set FTJ_THEME_DIR (or config.THEME_DIR) to the installed theme folder, e.g. ...\\wp-content\\themes\\ftj-2026")
    tj = json.load(open(os.path.join(d, "theme.json"), encoding="utf-8"))
    s = tj.get("settings", {})
    palette = [{"slug": c["slug"], "name": c.get("name", c["slug"]), "color": c["color"]} for c in s.get("color", {}).get("palette", [])]
    fn = open(os.path.join(d, "functions.php"), encoding="utf-8").read()
    styles = {}
    for blk, name in re.findall(r"register_block_style\(\s*'(core/[a-z-]+)'\s*,\s*array\(\s*'name'\s*=>\s*'([^']+)'", fn):
        styles.setdefault(blk, []).append(name)
    templates = {}
    tdir = os.path.join(d, "templates")
    for f in sorted(os.listdir(tdir)) if os.path.isdir(tdir) else []:
        m = re.search(r"Template Name:\s*(.+)", open(os.path.join(tdir, f), encoding="utf-8").read())
        if m:
            templates[m.group(1).strip()] = "templates/" + f
    acf = re.findall(r"'([a-z-]+)'\s*=>\s*'[A-Za-z ]+',", open(os.path.join(d, "inc", "acf-blocks.php"), encoding="utf-8").read().split("$blocks = [")[1].split("];")[0])
    data = {
        "theme": "ftj-2026", "palette": palette, "layout": s.get("layout", {}),
        "block_styles": styles, "templates": templates, "acf_blocks_need_pro": acf,
        "group_padding_note": "Every core/group gets 120px top and bottom padding from theme.json.",
    }
    json.dump(data, open(SNAPSHOT, "w", encoding="utf-8"), indent=2)
    return data


def load() -> dict:
    return json.load(open(SNAPSHOT, encoding="utf-8"))


def palette_hex() -> set:
    return {c["color"].lower() for c in load()["palette"]}


def palette_classes() -> set:
    out = set()
    for c in load()["palette"]:
        k = kebab(c["slug"])
        out |= {f"has-{k}-color", f"has-{k}-background-color", f"has-{k}-border-color"}
    return out


def allowed_styles() -> set:
    v = load()
    names = set(CORE_STYLES)
    for lst in v["block_styles"].values():
        names |= set(lst)
    return names


def prompt_block() -> str:
    """Text for the rewrite prompts: what the theme actually offers. Replaces the old ftj-* class and color lists."""
    v = load()
    lines = ["THEME COLORS (the ONLY colors; use the block's color setting with the slug, or the class)"]
    for c in v["palette"]:
        k = kebab(c["slug"])
        lines.append(f"  {c['slug']:<12} {c['color']}   classes has-{k}-color / has-{k}-background-color")
    lines += [
        "  Do not use any other color and do not type hex codes.",
        "",
        "THEME BLOCK STYLES",
        "  Button: default (filled), is-style-arrowed (text + arrow), is-style-only-arrowed (arrow only)",
        "  Separator: is-style-wide.   Details block = an accordion (use it for FAQs).",
        "",
        "THEME LAYOUT",
        f"  Content width {v['layout'].get('contentSize', '1200px')}. Every Group block gets 120px of padding top and bottom from the theme,",
        "  so use a Group only to make a colored band, not to wrap ordinary text.",
        "  Use core Columns and Media & Text for side-by-side layouts. Page title is the H1; never output an H1.",
        "",
        "CUSTOM CLASSES: do not invent any. The only one that exists:",
        "  ftj-button-grid  on a Buttons block that holds 3 or more buttons, so they form an even, centered grid",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    if "--refresh" in sys.argv:
        d = refresh()
        print(f"Wrote {SNAPSHOT}: {len(d['palette'])} colors, styles {d['block_styles']}, templates {list(d['templates'])}, {len(d['acf_blocks_need_pro'])} ACF blocks")
    print(prompt_block())
