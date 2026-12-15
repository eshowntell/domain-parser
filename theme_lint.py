#!/usr/bin/env python3
"""
theme_lint.py  --  Check rewritten page/post markup against what the installed theme actually offers.

READ-ONLY. The allowed colors, block styles and blocks come from theme_vocab.py (read from the theme itself), so a theme
update changes the prompts and this check together. Run it on a folder of page JSONs, or call lint(markup) from code.

    python theme_lint.py                         # data/06_pages
    python theme_lint.py --src data/06_pages_ai
    python theme_lint.py --slug lillian-pratt-al

What it flags ("error" = fix before upload, "warn" = look at it):
  error  H1 in the content            the theme prints the title as the one H1
  error  unexpanded [[FTJ_...]] token  a button/survey placeholder that never became a block
  error  retired ftj-* class           the old classes do not exist in the theme (only our own listed in theme_vocab.OUR_CLASSES)
  error  block needs ACF Pro / unknown block
  warn   off-palette color            a hex code or has-*-color class that is not in the theme palette
  warn   unknown class / style        a class the theme does not define
  warn   dollar amount left           ok only if the money plan says "Keep as is"
  warn   alpha.local URL              the media step swaps these
  warn   image without alt text
  warn   first heading is below H2
Custom HTML blocks (our embeds) are skipped for the class and color checks.
"""

import argparse
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config
import theme_vocab as tv

_HTML_BLOCK = re.compile(r"<!--\s*wp:html\b.*?<!--\s*/wp:html\s*-->", re.S)
_FONT = re.compile(r"^has-(?:x-small|small|medium|large|x-large|xx-large|huge|normal)-font-size$")
_GENERIC_HAS = {"has-text-color", "has-background", "has-link-color", "has-alpha-channel-opacity", "has-border-color",
                "has-custom-font-size", "has-drop-cap", "has-nested-images", "has-global-padding", "has-fixed-layout",
                "has-text-align-left", "has-text-align-center", "has-text-align-right", "has-text-align-justify",
                "has-inline-color", "has-small-font-size", "has-medium-font-size", "has-large-font-size", "has-x-large-font-size"}
_THEME_OK = {"ill_video_container", "ill_responsive_video", "img"}


def _class_ok(cls: str, palette: set, styles: set):
    """Returns (ok, code, message)."""
    if cls.startswith("ftj-") or cls == "ai-summary":
        if cls in tv.OUR_CLASSES:
            return True, "", ""
        return False, "retired-class", f"retired class '{cls}' (not in the theme)"
    if cls.startswith(("wp-", "is-layout-", "is-vertically-aligned-", "is-content-justification-", "group-width-", "align", "has-text-align-", "size-", "has-media-on-the-")):
        return True, "", ""
    if cls.startswith("is-style-"):
        return (cls[9:] in styles, "unknown-style", f"block style '{cls}' is not registered by the theme")
    if cls.startswith("is-") or cls in _GENERIC_HAS or cls in _THEME_OK or _FONT.match(cls):
        return True, "", ""
    if cls.startswith("has-") and cls.endswith(("-color", "-background-color", "-border-color")):
        return (cls in palette, "off-palette", f"color class '{cls}' is not in the theme palette")
    return False, "unknown-class", f"unknown class '{cls}'"


def lint(markup: str) -> list:
    """List of (severity, code, message)."""
    issues, seen = [], set()

    def add(sev, code, msg):
        if (code, msg) not in seen:
            seen.add((code, msg))
            issues.append((sev, code, msg))

    palette, styles, hexes = tv.palette_classes(), tv.allowed_styles(), tv.palette_hex()
    full = markup or ""
    body = _HTML_BLOCK.sub(" ", full)

    n_h1 = len(re.findall(r"<h1\b", body, re.I))
    if n_h1 and getattr(config, "THEME_RENDERS_TITLE_H1", True):
        add("error", "h1", f"{n_h1} H1 in the content (the theme prints the title as the H1)")
    if re.search(r"\[\[FTJ_", full):
        add("error", "token", "unexpanded [[FTJ_...]] placeholder left in the content")

    for name in re.findall(r"<!--\s*wp:([a-z0-9-]+(?:/[a-z0-9-]+)?)", full):
        if "/" not in name or name.startswith("core/"):
            continue
        if name in tv.OUR_BLOCKS:
            continue
        if name.startswith("acf/"):
            add("error", "acf-block", f"block '{name}' needs ACF Pro (not on the beta site)")
        else:
            add("error", "unknown-block", f"block '{name}' is not core or ours")

    classes = set()
    for m in re.finditer(r'class="([^"]*)"', body):
        classes |= set(m.group(1).split())
    for m in re.finditer(r'"className"\s*:\s*"([^"]*)"', body):
        classes |= set(m.group(1).split())
    for cls in sorted(classes):
        ok, code, msg = _class_ok(cls, palette, styles)
        if not ok:
            add("error" if code == "retired-class" else "warn", code, msg)

    for hx in sorted(set(re.findall(r"#[0-9a-fA-F]{6}\b", body))):
        if hx.lower() not in hexes:
            add("warn", "off-palette", f"color {hx} is not in the theme palette")

    text = re.sub(r"<[^>]+>", " ", body)
    if re.search(r"\$\s?\d", text):
        add("warn", "price", "dollar amount left in the text (ok only if the money plan says Keep as is)")
    if "alpha.local" in full:
        add("warn", "alpha-url", "alpha.local URL in the content (the media step swaps image URLs)")
    for img in re.findall(r"<img\b[^>]*>", body, re.I):
        if not re.search(r'\balt="[^"]+"', img):
            add("warn", "no-alt", "image without alt text")
            break
    first = re.search(r"<h([1-6])\b", body, re.I)
    if first and int(first.group(1)) > 2:
        add("warn", "heading-start", f"first heading is H{first.group(1)} (sections should start at H2)")
    return issues


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=os.path.join(config.DATA_DIR, "06_pages"))
    ap.add_argument("--slug", default="")
    args = ap.parse_args()
    files = sorted(glob.glob(os.path.join(args.src, "*.json")))
    if args.slug:
        files = [f for f in files if os.path.basename(f) == f"{args.slug}.json"]
    tot = {"error": 0, "warn": 0}
    clean = 0
    for f in files:
        page = json.load(open(f, encoding="utf-8"))
        issues = lint(page.get("rewritten_content", ""))
        if not issues:
            clean += 1
            continue
        print(f"\n{os.path.basename(f)}")
        for sev, code, msg in issues:
            tot[sev] += 1
            print(f"  {sev.upper():<5} {code:<14} {msg}")
    print(f"\n{len(files)} pages: {clean} clean, {tot['error']} errors, {tot['warn']} warnings")


if __name__ == "__main__":
    main()
