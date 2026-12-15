#!/usr/bin/env python3
"""
6e_money_worklist.py  --  Per-page edit sheet for pages with $ mentions.   (read-only on the site)

Fed by the dashboard's Remap Helper: every KEPT page that has $ mentions gets a plan
(Edit the text / Link to pricing / Keep as is). "Export money plan CSV" writes
ftj_money_plan.csv (project root). This script turns that plan into something you can
edit in Excel, then compiles your edits into a file the rewrite step can apply later.

STEP 1  build the sheet
    python 6e_money_worklist.py
        reads  ftj_money_plan.csv, data/02_content.json, data/02_price_scan.json
        writes output/06e_money_edits.csv        (the sheet you edit)
               data/06e_money_originals.json     (exact source text for each snippet)
    One row per SNIPPET (the sentence(s) around the $ mentions; mentions that sit close
    together share a row). Edit ONLY the `edit_text` column. Delete the text to remove
    the sentence. Leave it as it is to change nothing.

STEP 2  compile your edits (after you have saved the sheet)
    python 6e_money_worklist.py --compile [sheet.csv]
        writes data/06e_money_edits.json   {url: [{id, original, replacement}]}
        reports changed / removed rows and any $ still left in what you wrote.

HYPERLINK CODES inside edit_text
    {{link|See our pricing}}              -> <a href="LINK_TO">See our pricing</a>
                                             (LINK_TO = the row's link_to column; the plan's
                                             pricing page by default, edit per row if needed)
    {{link:/living-options/pricing|Pricing}}  -> <a href="/living-options/pricing">Pricing</a>

PRICING BUTTONS (dashboard Text edits tab: click into a "With this" box, then a button chip)
    {{button:/pricing/memory-care-2027|Memory Care Pricing}}
    compiles to a token  [[FTJ_BUTTON|/pricing/memory-care-2027|Memory Care Pricing]]  inside the
    replacement. When the rewrite step is wired, call expand_buttons(html) from this file on the
    model's OUTPUT to swap each token for a core WordPress button block (the model never sees block
    markup, so it cannot mangle it).

SECOND ROUTE: the dashboard's "Text edits" tab (up to 12 find / replace pairs per page)
    python 6e_money_worklist.py --compile-pairs [ftj_text_edits.csv]
        Each find text is matched against the page's extracted text (ignoring line-break /
        spacing / curly-quote differences) and the exact original is stored. An EMPTY replace
        means the found text is removed. A find that is not located is reported, not guessed.
        Writes the same data/06e_money_edits.json; each route keeps the other's entries
        (pair ids start with "P").

Pages planned "Keep as is" are left out. Pages with no plan are left out too, and counted
at the end (use --include-unset to put them in the sheet).

NOT wired into the rewrite step yet: nothing in the pipeline reads data/06e_money_edits.json.
"""

import argparse
import csv
import html
import importlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(__file__))
import config
from utils import setup_logging

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

log = setup_logging("6e_money_worklist")

ROOT      = os.path.dirname(os.path.abspath(__file__))
PLAN_CSV  = os.path.join(ROOT, "ftj_money_plan.csv")
CONTENT   = os.path.join(config.DATA_DIR, "02_content.json")
SCAN      = os.path.join(config.DATA_DIR, "02_price_scan.json")
SHEET_CSV = os.path.join(config.OUTPUT_DIR, "06e_money_edits.csv")
ORIG_JSON = os.path.join(config.DATA_DIR, "06e_money_originals.json")
EDITS_JSON = os.path.join(config.DATA_DIR, "06e_money_edits.json")

REACH = 220          # max chars to grow a snippet either side to reach a sentence edge
_SENT_END = re.compile(r"(?<=[.!?])\s|\n")


def norm(u: str) -> str:
    return (u or "").strip().rstrip("/")


def clean(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def snippet_span(text: str, s: int, e: int) -> tuple[int, int]:
    """Grow [s,e) to the start/end of its sentence, never more than REACH chars."""
    lo = max(0, s - REACH)
    a = lo
    for m in _SENT_END.finditer(text, lo, s):
        a = m.end()
    hi = min(len(text), e + REACH)
    b = hi
    m = _SENT_END.search(text, e, hi)
    if m:
        b = m.start()          # the whitespace after the full stop: the stop itself stays in
    return a, max(b, e)


def build_snippets(text: str, matches: list[dict]) -> list[dict]:
    spans = []
    for m in matches:
        s = m["offset_chars"]
        e = s + len(m["text"])           # cleaned text can be shorter than raw; widen a little
        e = min(len(text), max(e, s + 1))
        a, b = snippet_span(text, s, e)
        spans.append([a, b, [m]])
    spans.sort(key=lambda x: x[0])
    merged = []
    for a, b, ms in spans:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
            merged[-1][2].extend(ms)
        else:
            merged.append([a, b, list(ms)])
    return [{"raw": text[a:b], "matches": ms} for a, b, ms in merged]


def read_plan(path: str):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


# ── STEP 1 ───────────────────────────────────────────────────────────────────
def build(args):
    if not os.path.exists(args.plan):
        log.error(f"  Plan file not found: {args.plan}\n  In the dashboard: Remap Helper > Export money plan CSV, "
                  f"then save it in the project root.")
        sys.exit(1)
    plan = read_plan(args.plan)
    content = {norm(p.get("url", "")): p for p in load_json(CONTENT)}
    scan = {norm(p.get("url", "")): p for p in load_json(SCAN)["pages"]}

    sheet, originals = [], {}
    counts = {"edit": 0, "link": 0, "keep": 0, "unset": 0}
    n_id = 0
    for row in plan:
        url = norm(row.get("url", ""))
        pl = (row.get("plan") or "").strip().lower() or "unset"
        counts[pl if pl in counts else "unset"] += 1
        if pl == "keep" or (pl == "unset" and not args.include_unset):
            continue
        page, sc = content.get(url), scan.get(url)
        if not page or not sc or not sc.get("matches"):
            log.warning(f"  No text or mentions found for {url} - skipped")
            continue
        n_id += 1
        link_to = (row.get("link_to") or "").strip()
        snips = build_snippets(page.get("body_text", "") or "", sc["matches"])
        originals[url] = []
        for k, sn in enumerate(snips, 1):
            sid = f"{n_id:03d}-{k:02d}"
            originals[url].append({"id": sid, "raw": sn["raw"]})
            sheet.append({
                "id": sid, "url": url, "title": row.get("title", ""), "new_path": row.get("new_path", ""),
                "plan": pl, "tags": ", ".join(sorted({m["tag"] for m in sn["matches"]})),
                "mentions": " | ".join(m["text"] for m in sn["matches"]),
                "original_text": clean(sn["raw"]), "edit_text": clean(sn["raw"]),
                "link_to": link_to, "note": "",
            })

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    cols = ["id", "url", "title", "new_path", "plan", "tags", "mentions",
            "original_text", "edit_text", "link_to", "note"]
    with open(args.out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(sheet)
    with open(ORIG_JSON, "w", encoding="utf-8") as f:
        json.dump(originals, f, indent=2, ensure_ascii=False)

    log.info(f"  Plan: edit={counts['edit']}  link={counts['link']}  keep={counts['keep']}  no plan yet={counts['unset']}")
    log.info(f"  Pages in sheet: {len(originals)}   snippets to review: {len(sheet)}")
    log.info(f"  Sheet  -> {args.out}   (edit only the edit_text column)")
    if counts["unset"] and not args.include_unset:
        log.info(f"  {counts['unset']} money page(s) have no plan yet and are not in the sheet (--include-unset adds them)")


# ── STEP 2 ───────────────────────────────────────────────────────────────────
_LINK = re.compile(r"\{\{link(?::([^|{}]+))?\|([^{}]+)\}\}")


_BUTTON = re.compile(r"\{\{button:([^|{}]+)\|([^{}]+)\}\}")
_BTN_TOKEN = re.compile(r"\[\[FTJ_BUTTON\|([^|\]]+)\|([^\]]+)\]\]")


def button_block(href: str, text: str) -> str:
    """A core WordPress (Gutenberg) button: works under any block theme."""
    return ('<!-- wp:buttons --><div class="wp-block-buttons"><!-- wp:button --><div class="wp-block-button">'
            f'<a class="wp-block-button__link wp-element-button" href="{html.escape(href, quote=True)}">'
            f'{html.escape(text)}</a></div><!-- /wp:button --></div><!-- /wp:buttons -->')


def expand_buttons(markup: str) -> str:
    """Turn [[FTJ_BUTTON|/path|Text]] tokens into button blocks. The rewrite step should call this
    on the model's OUTPUT (not its input), so the model never sees or mangles block markup."""
    return _BTN_TOKEN.sub(lambda m: button_block(m.group(1).strip(), m.group(2).strip()), markup)


def plain_text(s: str) -> str:
    """edit text with link / button codes reduced to their visible words (for the $ re-check)."""
    return _BUTTON.sub(lambda m: m.group(2), _LINK.sub(lambda m: m.group(2), s))


def apply_links(text: str, link_to: str, problems: list, sid: str) -> str:
    # buttons become a token the model cannot mangle; expand_buttons() builds the real block later
    text = _BUTTON.sub(lambda m: f"[[FTJ_BUTTON|{m.group(1).strip()}|{m.group(2).strip()}]]", text)

    def sub(m):
        href = (m.group(1) or link_to or "").strip()
        if not href:
            problems.append(f"{sid}: {{{{link|...}}}} used but link_to is empty")
            return m.group(2)
        return f'<a href="{html.escape(href, quote=True)}">{m.group(2).strip()}</a>'
    return _LINK.sub(sub, text)


def write_merged(new_by_url: dict, keep_pairs: bool):
    """Write EDITS_JSON, keeping the OTHER route's entries (pair ids start with 'P')."""
    merged: dict = {}
    if os.path.exists(EDITS_JSON):
        try:
            for url, items in load_json(EDITS_JSON).items():
                kept = [i for i in items if str(i.get("id", "")).startswith("P") == keep_pairs]
                if kept:
                    merged[url] = kept
        except Exception:
            pass
    for url, items in new_by_url.items():
        merged.setdefault(url, []).extend(items)
    with open(EDITS_JSON, "w", encoding="utf-8") as f:
        json.dump(merged, f, indent=2, ensure_ascii=False)


def _flex(find: str) -> str:
    """Regex for `find` that tolerates whitespace, curly-quote and dash differences."""
    def tok(w: str) -> str:
        out = ""
        for ch in w:
            if ch in "'’‘":
                out += "['’‘]"
            elif ch in '"“”':
                out += '["“”]'
            elif ch in "-–—":
                out += "[-–—]"
            else:
                out += re.escape(ch)
        return out
    return r"\s+".join(tok(w) for w in re.split(r"\s+", find.strip()) if w)


def compile_pairs(args):
    path = args.compile_pairs if isinstance(args.compile_pairs, str) else os.path.join(ROOT, "ftj_text_edits.csv")
    if not os.path.exists(path):
        log.error(f"  Text edits CSV not found: {path}\n  In the dashboard: Text edits tab > Export text edits CSV, "
                  f"then save it in the project root.")
        sys.exit(1)
    content = {norm(p.get("url", "")): p for p in load_json(CONTENT)}
    scanmod = None
    try:
        scanmod = importlib.import_module("2b_price_scan")
    except Exception:
        pass
    out, problems, leftovers = {}, [], []
    n_pairs = n_removed = 0
    with open(path, encoding="utf-8-sig", newline="") as f:
        for pn, row in enumerate(csv.DictReader(f), 1):
            url = norm(row.get("url", ""))
            page = content.get(url)
            if not page:
                problems.append(f"{url}: page not in data/02_content.json")
                continue
            text = page.get("body_text", "") or ""
            link_to = (row.get("link_to") or "").strip()
            for i in range(1, 13):
                find = (row.get(f"find_{i}") or "").strip()
                if not find:
                    continue
                sid = f"P{pn:03d}-{i:02d}"
                repl_in = (row.get(f"replace_{i}") or "").strip()
                found = {m.group(0) for m in re.finditer(_flex(find), text)}
                if not found:
                    problems.append(f"{sid} {url}: text not found in the extracted page: '{find[:70]}'"
                                    f" (copy a shorter chunk, or check it is in the page body and not a menu/widget)")
                    continue
                repl = apply_links(repl_in, link_to, problems, sid)
                if len(found) > 1 or len(re.findall(_flex(find), text)) > 1:
                    log.info(f"  note {sid}: the text appears more than once on the page; every copy will be replaced")
                for k, raw in enumerate(sorted(found)):
                    out.setdefault(url, []).append(
                        {"id": sid if k == 0 else f"{sid}.{k}", "original": raw, "replacement": repl})
                n_pairs += 1
                n_removed += 0 if repl else 1
                if scanmod and repl_in:
                    left = scanmod.find_matches(plain_text(repl_in), 40)
                    if left:
                        leftovers.append(f"{sid}: still mentions {', '.join(m['text'] for m in left)}")
    write_merged(out, keep_pairs=False)
    log.info(f"  Pairs compiled: {n_pairs}   of which removals: {n_removed}   Pages: {len(out)}")
    log.info(f"  Edits  -> {EDITS_JSON}")
    for x in problems:
        log.warning(f"  PROBLEM  {x}")
    for x in leftovers[:40]:
        log.warning(f"  LEFTOVER $ (check you meant to keep it)  {x}")


def compile_edits(args):
    sheet_path = args.compile if isinstance(args.compile, str) else args.out
    if not os.path.exists(sheet_path) or not os.path.exists(ORIG_JSON):
        log.error(f"  Need both the edited sheet ({sheet_path}) and {ORIG_JSON} (run step 1 first).")
        sys.exit(1)
    originals = load_json(ORIG_JSON)
    raw_by_id = {o["id"]: o["raw"] for lst in originals.values() for o in lst}
    scanmod = None
    try:
        scanmod = importlib.import_module("2b_price_scan")
    except Exception as e:
        log.warning(f"  (could not load the price scanner to re-check leftovers: {e})")

    out, changed, removed, same, problems, leftovers = {}, 0, 0, 0, [], []
    with open(sheet_path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            sid = row.get("id", "")
            if sid not in raw_by_id:
                problems.append(f"{sid}: id not in the originals file (sheet and originals out of step)")
                continue
            if clean(row.get("edit_text")) == clean(row.get("original_text")):
                same += 1
                continue
            edit = (row.get("edit_text") or "").strip()
            link_to = (row.get("link_to") or "").strip()
            repl = apply_links(edit, link_to, problems, sid)
            if not repl:
                removed += 1
            else:
                changed += 1
            if scanmod and edit:
                plain = plain_text(edit)
                left = scanmod.find_matches(plain, 40)
                if left:
                    leftovers.append(f"{sid}: still mentions {', '.join(m['text'] for m in left)}")
            out.setdefault(norm(row.get("url", "")), []).append(
                {"id": sid, "original": raw_by_id[sid], "replacement": repl})

    write_merged(out, keep_pairs=True)
    log.info(f"  Edited: {changed}   Removed (emptied): {removed}   Unchanged: {same}   Pages: {len(out)}")
    log.info(f"  Edits  -> {EDITS_JSON}")
    for x in problems:
        log.warning(f"  PROBLEM  {x}")
    for x in leftovers[:40]:
        log.warning(f"  LEFTOVER $ (check you meant to keep it)  {x}")


def main():
    ap = argparse.ArgumentParser(description="Build / compile the per-snippet money edit sheet")
    ap.add_argument("--plan", default=PLAN_CSV, help="money plan CSV exported from the dashboard")
    ap.add_argument("--out", default=SHEET_CSV, help="edit sheet to write (step 1) or read (step 2)")
    ap.add_argument("--include-unset", action="store_true", help="also include money pages with no plan")
    ap.add_argument("--compile", nargs="?", const=True, default=False, metavar="SHEET",
                    help="step 2: compile the edited sheet into data/06e_money_edits.json")
    ap.add_argument("--compile-pairs", nargs="?", const=True, default=False, metavar="CSV",
                    help="compile the dashboard's Text edits CSV (find_N / replace_N pairs)")
    args = ap.parse_args()
    if args.compile_pairs:
        compile_pairs(args)
    elif args.compile:
        compile_edits(args)
    else:
        build(args)


if __name__ == "__main__":
    main()
