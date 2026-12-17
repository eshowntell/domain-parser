#!/usr/bin/env python3
"""
page_fidelity.py - did the rewrite keep to the text it was given?  (WARN-ONLY gate for PAGES)

Pages are meant to be EDITED, not written: the only changes allowed are the approved ones (money edits, text edits,
button swaps, link removal). Those are already applied to the text the model is given, so the model's output should
say the same things as that text. This compares the two and reports what moved:

  facts      numbers / $ amounts / phone numbers / e-mail addresses that appear in only one of the two,
             and capitalised words (names, places) in the output that never occur in the source
  omitted    source sentences whose wording is not found in the output (content dropped)
  new prose  output sentences (paragraphs, list items, table cells) not found in the source (content added)
  reworded   output sentences that match the source only partly (wording changed)
  new headings / new buttons   listed, but only informational (layout text)

Severity:  HIGH    a number, phone or e-mail added or lost
           MEDIUM  prose added or omitted, or new names
           LOW     only rewording / new headings / buttons
           PASS    nothing moved
Nothing is blocked: the result is logged, saved in the page JSON ("fidelity") and written to data/06_fidelity/<slug>.json.
(Blogs are not checked: they may be rewritten freely.)

Usage
  python page_fidelity.py                  # re-check every saved page in data/06_pages (source rebuilt from 02_content + money edits)
  python page_fidelity.py --slug faq -v    # one page, list the sentences
  from page_fidelity import check          # check(source_text, output_html) -> dict
"""
import argparse
import glob
import html as _html
import json
import os
import re
from urllib.parse import urlsplit

import config

NEW_NGRAM = 0.5       # an output/source sentence with less than this share of its word n-grams on the other side = new / omitted
SAME_NGRAM = 0.85     # at least this share = the same sentence (maybe merged/split); in between = reworded
MIN_WORDS = 4         # shorter fragments (labels, one-word cells) are not judged as sentences


def _norm(t: str) -> str:
    t = _html.unescape(t or "")
    t = t.replace(" ", " ").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    t = re.sub(r"[–—]", "-", t)
    return re.sub(r"\s+", " ", t).strip()


def _words(t: str) -> list:
    return re.findall(r"[a-z0-9$][a-z0-9$,.'/%-]*", _norm(t).lower())


def _ngrams(words: list) -> set:
    n = 3 if len(words) >= 5 else 2 if len(words) >= 3 else 1
    return {tuple(words[i:i + n]) for i in range(max(1, len(words) - n + 1))}


def _cover(a_words: list, b_grams_by_n: dict) -> float:
    """share of a's n-grams (n chosen by a's length) that occur in b"""
    n = 3 if len(a_words) >= 5 else 2 if len(a_words) >= 3 else 1
    grams = [tuple(a_words[i:i + n]) for i in range(max(1, len(a_words) - n + 1))]
    if not grams:
        return 1.0
    have = b_grams_by_n[n]
    return sum(1 for g in grams if g in have) / len(grams)


def _gram_sets(words: list) -> dict:
    return {n: {tuple(words[i:i + n]) for i in range(max(1, len(words) - n + 1))} for n in (1, 2, 3)}


def _sentences(text: str) -> list:
    out = []
    for chunk in re.split(r"\n+", text):
        for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\"'(\[])", chunk):
            s = _norm(s)
            if s:
                out.append(s)
    return out


# ── the two texts ────────────────────────────────────────────────────────────
_NOISE = re.compile(r"(namespace error|parser error|xmlParse|Entity '|StartTag:|Premature end|^\s*\^\s*$|\.php on line)", re.I)


def clean_source(text: str) -> tuple:
    """The source as plain words: tokens, link addresses and pasted error output removed. -> (text, noise_lines)"""
    t = re.sub(r"\[\[FTJ_[A-Z]+\|[^\]]*\]\]", " ", text or "")           # button / widget tokens
    t = re.sub(r"\{\{[^}]*\}\}", " ", t)
    t = re.sub(r"<[^>]+>", " ", t)                                          # raw html in an edit's replacement text
    t = re.sub(r"\b\w*_shortcode_\d+_placeholder\b", " ", t)                # gallery/shortcode placeholders from the extract
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)                         # [text](href) -> text
    t = re.sub(r"\[image link:[^\]]*\]", " ", t)
    php = re.findall(r"(?:Warning|Notice|Deprecated|Fatal error)\s*:.{0,600}?on line \d+", t, re.S)   # PHP warnings the old site printed into the page
    t = re.sub(r"(?:Warning|Notice|Deprecated|Fatal error)\s*:.{0,600}?on line \d+", " ", t, flags=re.S)
    noise = php + [l.strip() for l in re.split(r"(?<=[.!?:])\s+|\n+", t) if _NOISE.search(l)]
    for l in noise:
        t = t.replace(l, " ")
    return t, noise


def source_units(text: str) -> list:
    return _sentences(clean_source(text)[0])


def output_units(html_in: str) -> dict:
    """{'text': [...sentences in paragraphs/lists/cells], 'headings': [...], 'buttons': [...]}"""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(re.sub(r"<!--.*?-->", "", html_in or "", flags=re.S), "lxml")
    for s in soup(["script", "style"]):
        s.decompose()
    buttons = []
    for a in soup.select("a.wp-block-button__link, .wp-block-button a"):
        buttons.append(_norm(a.get_text(" ", strip=True)))
        a.decompose()
    headings = []
    for h in soup.find_all(re.compile(r"^h[1-6]$")):
        headings.append(_norm(h.get_text(" ", strip=True)))
        h.decompose()
    text = []
    for el in soup.find_all(["p", "li", "td", "th", "figcaption", "blockquote", "summary", "dt", "dd"]):
        if el.find(["p", "li", "td", "th"]):          # container: its children are counted
            continue
        text.extend(_sentences(el.get_text(" ", strip=True)))
    return {"text": text, "headings": headings, "buttons": buttons}


def facts(text: str) -> dict:
    t = _norm(text)
    money = {m.replace(",", "") for m in re.findall(r"\$\s?\d[\d,]*(?:\.\d+)?", t)}
    phones = {re.sub(r"\D", "", m) for m in re.findall(r"\(?\b\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b", t)}
    emails = {m.lower() for m in re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", t)}
    scrub = re.sub(r"\$\s?\d[\d,]*(?:\.\d+)?|\(?\b\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b|[\w.+-]+@[\w-]+\.[\w.-]+", " ", t)
    nums = {m.replace(",", "") for m in re.findall(r"\d[\d,]*(?:\.\d+)?", scrub)}
    return {"money": money, "phones": phones, "emails": emails, "numbers": nums}


def _caps(sentences: list) -> set:
    """capitalised words that are not the first word of a sentence (names, places, products)"""
    out = set()
    for sent in sentences:
        toks = re.findall(r"[A-Za-z']+", _norm(sent))
        for w in toks[1:]:
            w = w.strip("'")
            if len(w) > 2 and w[0].isupper():
                out.add(w)
    return out


# ── the check ────────────────────────────────────────────────────────────────
def check(source_text: str, output_html: str) -> dict:
    source_text, noise = clean_source(source_text)
    src_s = _sentences(source_text)
    out = output_units(output_html)
    out_text = out["text"] + out["headings"]
    src_words_all = [w for s in src_s for w in _words(s)]
    out_words_all = [w for s in out_text for w in _words(s)]
    src_g, out_g = _gram_sets(src_words_all), _gram_sets(out_words_all)

    new_prose, reworded, verbatim = [], [], 0
    for s in out["text"]:
        w = _words(s)
        if len(w) < MIN_WORDS:
            continue
        c = _cover(w, src_g)
        if c >= SAME_NGRAM:
            verbatim += 1
        elif c >= NEW_NGRAM:
            reworded.append(s)
        else:
            new_prose.append(s)
    new_headings = [h for h in out["headings"] if len(_words(h)) >= 2 and _cover(_words(h), src_g) < NEW_NGRAM]

    omitted = []
    for s in src_s:
        w = _words(s)
        if len(w) < MIN_WORDS:
            continue
        if _cover(w, out_g) < NEW_NGRAM:
            omitted.append(s)

    fs, fo = facts(source_text), facts(" ".join(out_text + out["buttons"]))
    delta = {}
    for k in ("money", "phones", "emails", "numbers"):
        delta[f"new_{k}"] = sorted(fo[k] - fs[k])
        delta[f"lost_{k}"] = sorted(fs[k] - fo[k])
    src_caps_l = {w.strip("'").lower() for w in re.findall(r"[A-Za-z']+", _norm(source_text))}
    new_names = sorted(w for w in _caps(out_text) if w.lower() not in src_caps_l)

    high = any(delta[k] for k in delta)
    medium = bool(new_prose or omitted or new_names)
    sev = "HIGH" if high else "MEDIUM" if medium else "LOW" if (reworded or new_headings) else "PASS"
    return {
        "severity": sev,
        "sentences_out": len(out["text"]),
        "verbatim": verbatim, "reworded": len(reworded),
        "new_prose": len(new_prose), "omitted": len(omitted),
        "words_source": len(src_words_all), "words_output": len(out_words_all),
        **{k: v for k, v in delta.items() if v},
        "new_names": new_names,
        "source_noise_lines": len(noise),
        "detail": {"new_prose": new_prose, "omitted": omitted, "reworded": reworded,
                   "new_headings": new_headings, "new_buttons": out["buttons"]},
    }


def summary_line(r: dict) -> str:
    bits = [f"{r['verbatim']} verbatim", f"{r['reworded']} reworded", f"{r['new_prose']} new prose", f"{r['omitted']} omitted"]
    extra = [f"{k.replace('_', ' ')} {v}" for k, v in r.items() if (k.startswith("new_") or k.startswith("lost_")) and v and k not in ("new_prose", "new_names")]
    if r.get("source_noise_lines"):
        extra.append(f"{r['source_noise_lines']} pasted-error line(s) in the SOURCE ignored")
    if r.get("new_names"):
        extra.append(f"new names {r['new_names'][:6]}")
    return f"{r['severity']}: " + ", ".join(bits) + (" | " + "; ".join(extra) if extra else "")


def save(slug: str, result: dict) -> None:
    d = os.path.join(config.DATA_DIR, "06_fidelity")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, slug + ".json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)


# ── re-check saved pages ─────────────────────────────────────────────────────
def main():
    ap = argparse.ArgumentParser(description="Warn-only fidelity check of rewritten pages")
    ap.add_argument("--slug", default=None)
    ap.add_argument("-v", "--verbose", action="store_true", help="list the sentences")
    a = ap.parse_args()
    import money_edits
    content = {urlsplit(p["url"]).path.rstrip("/").lower(): p
               for p in json.load(open(os.path.join(config.DATA_DIR, "02_content.json"), encoding="utf-8"))}
    edits = money_edits.load_edits()
    rows = []
    for f in sorted(glob.glob(os.path.join(config.DATA_DIR, "06_pages", "*.json"))):
        if f.endswith(".prev.json"):
            continue
        d = json.load(open(f, encoding="utf-8"))
        slug = os.path.basename(f)[:-5]
        if a.slug and slug != a.slug:
            continue
        src = content.get(urlsplit(d.get("url", "")).path.rstrip("/").lower())
        if not src:
            print(f"{slug}: source page not found")
            continue
        text, _, _ = money_edits.apply_edits(d["url"], src.get("body_text", ""), edits)
        r = check(text, d.get("rewritten_content", ""))
        save(slug, r)
        rows.append((slug, r))
        print(f"{slug:28} {summary_line(r)}")
        if a.verbose:
            for k in ("new_prose", "omitted", "reworded", "new_headings"):
                for s in r["detail"][k][:15]:
                    print(f"      {k:12} {s[:140]}")
    if rows:
        from collections import Counter
        print("\n" + ", ".join(f"{k} {v}" for k, v in Counter(r['severity'] for _, r in rows).items()))


if __name__ == "__main__":
    main()
