#!/usr/bin/env python3
"""
6f_price_pages.py - the "price-page" format: a price sheet reproduced as a page, as it is.

No AI step. Each 2027 price sheet is transcribed once into price-pages/price_sheets.json (checked against the PDF's
text and the sheet itself); this script only turns that spec into Gutenberg blocks, so the same input always gives the
same page and nothing is added (no intro, no buttons, no download link).

  python 6f_price_pages.py                 # dry run: build + check, write data/06f_price_pages/*.json
  python 6f_price_pages.py --post          # also create/update the draft pages on NEW_SITE_URL
  python 6f_price_pages.py --only memory-care-2027
  python 6f_price_pages.py --list

Check: every number in the spec is compared with the numbers in the PDF's text (OCR slips such as `$S,200` are
normalised first). Anything only on one side is printed, so a typo in the spec - or a number the spec left out - shows.

Spec blocks: h (level, text) | p (text; **bold**, _italic_, \\n = line break; center) | table (head, rows) |
box (blocks) | cols (blocks per column, widths) | hr | gallery (library image IDs) | media_text (photo from hero_image_id + blocks beside it;
without a photo the blocks are placed plain).
The look of `ftj-price-box` comes from the ftj-sidebar-bridge plugin CSS.
Pages keep their slug and are updated in place on every --post (found by slug under the parent), never duplicated.
"""
import argparse
import html
import importlib
import json
import logging
import os
import re
import sys

import requests

import config
from utils import setup_logging

log = setup_logging("6f_price_pages")
SPEC = os.path.join(config.BASE_DIR, "price-pages", "price_sheets.json")
OUT_DIR = os.path.join(config.DATA_DIR, "06f_price_pages")
PDF_DIR = r"C:\Users\ErikS\Documents\FrankeTobeyJones\web_rebuild\project-repo\2027-pricing-pdfs"
AUTH = (config.NEW_WP_USERNAME, config.NEW_WP_APP_PASSWORD)
WP = config.NEW_SITE_URL.rstrip("/") + "/wp-json/wp/v2"


# ── inline text ──────────────────────────────────────────────────────────────
def inline(text: str) -> str:
    t = html.escape(text or "", quote=False)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"(?<![\w])_(.+?)_(?![\w])", r"<em>\1</em>", t)
    return t.replace("\n", "<br>")


# ── blocks ───────────────────────────────────────────────────────────────────
def r_heading(b):
    lv = b.get("h", 2)
    return (f'<!-- wp:heading {{"level":{lv}}} -->\n<h{lv} class="wp-block-heading">{inline(b["text"])}</h{lv}>\n'
            f'<!-- /wp:heading -->')


def r_para(b):
    if b.get("center"):
        return (f'<!-- wp:paragraph {{"align":"center"}} -->\n<p class="has-text-align-center">{inline(b["p"])}</p>\n'
                f'<!-- /wp:paragraph -->')
    return f'<!-- wp:paragraph -->\n<p>{inline(b["p"])}</p>\n<!-- /wp:paragraph -->'


def r_table(b):
    t = b["table"]
    head = ""
    if t.get("head"):
        head = "<thead><tr>" + "".join(f"<th>{inline(c)}</th>" for c in t["head"]) + "</tr></thead>"
    body = "<tbody>" + "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in row) + "</tr>"
                               for row in t["rows"]) + "</tbody>"
    return f'<!-- wp:table {{"className":"ftj-price-table"}} -->\n<figure class="wp-block-table ftj-price-table"><table>{head}{body}</table></figure>\n<!-- /wp:table -->'


def r_hr(_b):
    return '<!-- wp:separator -->\n<hr class="wp-block-separator has-alpha-channel-opacity"/>\n<!-- /wp:separator -->'


def r_box(b, ctx):
    inner = "\n\n".join(render(x, ctx) for x in b["box"])
    return (f'<!-- wp:group {{"className":"ftj-price-box","layout":{{"type":"constrained"}}}} -->\n'
            f'<div class="wp-block-group ftj-price-box">{inner}</div>\n<!-- /wp:group -->')


def r_cols(b, ctx):
    widths = b.get("widths")
    cols = []
    for i, col in enumerate(b["cols"]):
        inner = "\n\n".join(render(x, ctx) for x in col)
        if widths:
            cols.append(f'<!-- wp:column {{"width":"{widths[i]}%"}} -->\n<div class="wp-block-column" style="flex-basis:{widths[i]}%">'
                        f'{inner}</div>\n<!-- /wp:column -->')
        else:
            cols.append(f'<!-- wp:column -->\n<div class="wp-block-column">{inner}</div>\n<!-- /wp:column -->')
    return '<!-- wp:columns {"className":"ftj-price-cols"} -->\n<div class="wp-block-columns ftj-price-cols">' + "\n\n".join(cols) + '</div>\n<!-- /wp:columns -->'


def r_media_text(b, ctx):
    inner = "\n\n".join(render(x, ctx) for x in b["blocks"])
    hero = ctx.get("hero")
    if not hero:
        return inner
    alt = html.escape(hero.get("alt", ""), quote=True)
    return (f'<!-- wp:media-text {{"mediaId":{hero["id"]},"mediaType":"image","mediaWidth":34,"verticalAlignment":"center","className":"ftj-price-media"}} -->\n'
            f'<div class="wp-block-media-text is-stacked-on-mobile is-vertically-aligned-center ftj-price-media" style="grid-template-columns:34% auto">'
            f'<figure class="wp-block-media-text__media"><img src="{hero["url"]}" alt="{alt}" class="wp-image-{hero["id"]} size-full"/></figure>'
            f'<div class="wp-block-media-text__content">{inner}</div></div>\n<!-- /wp:media-text -->')


def r_gallery(b, ctx):
    imgs = [ctx["media"].get(i) for i in b["gallery"]]
    imgs = [m for m in imgs if m]
    if not imgs:
        return ""
    inner = "\n".join(
        f'<!-- wp:image {{"id":{m["id"]},"sizeSlug":"large","linkDestination":"none"}} -->\n'
        f'<figure class="wp-block-image size-large"><img src="{m["url"]}" alt="{html.escape(m.get("alt", ""), quote=True)}" class="wp-image-{m["id"]}"/></figure>\n'
        f'<!-- /wp:image -->' for m in imgs)
    return (f'<!-- wp:gallery {{"columns":{len(imgs)},"linkTo":"none"}} -->\n'
            f'<figure class="wp-block-gallery has-nested-images columns-{len(imgs)} is-cropped">{inner}</figure>\n<!-- /wp:gallery -->')


def render(b, ctx):
    if "h" in b:
        return r_heading(b)
    if "p" in b:
        return r_para(b)
    if "table" in b:
        return r_table(b)
    if "hr" in b:
        return r_hr(b)
    if "box" in b:
        return r_box(b, ctx)
    if "cols" in b:
        return r_cols(b, ctx)
    if "media_text" in b:
        return r_media_text(b, ctx)
    if "gallery" in b:
        return r_gallery(b, ctx)
    raise ValueError(f"unknown block {list(b)}")


# ── check against the PDF text ───────────────────────────────────────────────
def pdf_text(name: str) -> str:
    import pdfplumber
    with pdfplumber.open(os.path.join(PDF_DIR, name)) as pdf:
        return "\n".join((p.extract_text() or "") for p in pdf.pages)


def numbers(text: str) -> set:
    text = re.sub(r"\bSS,", "$5,", text)                      # 'SS,300' -> '$5,300'
    text = re.sub(r"\$,", "$", text)                         # '$,4,360' -> '$4,360'
    text = re.sub(r"(?<=[\s$(])S(?=[\d,])", "5", text)        # '$S,200' -> '$5,200'
    return {n.replace(",", "") for n in re.findall(r"\d[\d,]*\d|\d", text)}


def spec_text(blocks) -> str:
    out = []

    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k in ("h", "p"):
                    out.append(str(v) if k == "p" else x.get("text", ""))
                elif k == "table":
                    for c in (v.get("head") or []):
                        out.append(c)
                    for row in v["rows"]:
                        out.extend(row)
                elif k == "gallery":
                    pass
                elif k in ("box", "blocks"):
                    walk(v)
                elif k == "cols":
                    for col in v:
                        walk(col)
        elif isinstance(x, list):
            for i in x:
                walk(i)

    walk(blocks)
    return "\n".join(out)


# ── WordPress ────────────────────────────────────────────────────────────────
def fetch_media(mid):
    try:
        r = requests.get(f"{WP}/media/{mid}", auth=AUTH, params={"_fields": "id,source_url,alt_text"}, timeout=30)
        r.raise_for_status()
        j = r.json()
        return {"id": j["id"], "url": j["source_url"], "alt": j.get("alt_text", "")}
    except Exception as e:
        log.warning(f"  could not read media {mid}: {e}")
        return None


def post_page(spec, content, overwrite=False):
    rw = importlib.import_module("6_rewrite_pages")
    parent = rw.ensure_parent_chain("", False, spec["path"])
    q = requests.get(f"{WP}/pages", auth=AUTH, params={"slug": spec["slug"], "parent": parent, "status": "any",
                                                        "context": "edit", "_fields": "id,title"}, timeout=30).json()
    existing = q[0]["id"] if isinstance(q, list) and q else 0
    if existing and not overwrite and not q[0]["title"]["raw"].startswith("STUB"):
        return existing, "kept"                     # a built draft may be hand-edited
    payload = {"title": spec["title"], "content": content, "status": config.PHASE2_POST_STATUS, "slug": spec["slug"]}
    if parent:
        payload["parent"] = parent
    r = requests.post(f"{WP}/pages" + (f"/{existing}" if existing else ""), json=payload, auth=AUTH, timeout=60)
    r.raise_for_status()
    return r.json().get("id"), "updated" if existing else "created"


def main():
    ap = argparse.ArgumentParser(description="Price sheets as pages, as they are (no AI)")
    ap.add_argument("--post", action="store_true", help="create/update the draft pages on the new site")
    ap.add_argument("--overwrite", action="store_true", help="replace a price page that is already built")
    ap.add_argument("--only", default=None, help="one page slug")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--no-check", action="store_true", help="skip the PDF number check")
    a = ap.parse_args()
    specs = json.load(open(SPEC, encoding="utf-8"))
    if a.list:
        for s in specs:
            print(f"{s['slug']:26} {s['path']:34} hero={s.get('hero_image_id')}  {s['title']}")
        return
    if a.only:
        specs = [s for s in specs if s["slug"] == a.only]
        if not specs:
            sys.exit(f"no such slug: {a.only}")
    os.makedirs(OUT_DIR, exist_ok=True)
    problems = 0
    for s in specs:
        ctx = {"media": {}}
        if s.get("hero_image_id"):
            ctx["hero"] = fetch_media(s["hero_image_id"])
        for b in s["blocks"]:
            for mid in b.get("gallery", []):
                ctx["media"][mid] = fetch_media(mid)
        content = "\n\n".join(render(b, ctx) for b in s["blocks"])
        flag = ""
        if not a.no_check:
            try:
                want, got = numbers(pdf_text(s["pdf"])), numbers(spec_text(s["blocks"]))
                only_pdf, only_spec = sorted(want - got, key=int), sorted(got - want, key=int)
                if only_pdf or only_spec:
                    problems += 1
                    flag = f"  CHECK numbers only in PDF: {only_pdf}  only in spec: {only_spec}"
            except Exception as e:
                flag = f"  (number check skipped: {e})"
        rec = {"slug": s["slug"], "title": s["title"], "target_path": s["path"], "rewritten_content": content,
               "hero_image_id": s.get("hero_image_id"), "post_id": None}
        if a.post:
            pid, how = post_page(s, content, a.overwrite)
            rec["post_id"] = pid
            log.info(f"  {how} {s['path']}  (ID {pid})  {config.NEW_SITE_URL}/?page_id={pid}")
        else:
            log.info(f"  built {s['path']}  ({len(content.split())} words){' - no photo' if not s.get('hero_image_id') else ''}")
        if flag:
            log.warning(f"    {s['slug']}:{flag}")
        with open(os.path.join(OUT_DIR, s["slug"] + ".json"), "w", encoding="utf-8") as f:
            json.dump(rec, f, indent=2, ensure_ascii=False)
    log.info(f"{len(specs)} pages, {problems} with a number check to look at" + ("" if a.post else "  (dry run: nothing posted)"))


if __name__ == "__main__":
    main()
