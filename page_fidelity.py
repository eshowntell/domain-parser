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
    t = re.sub(r"https?://\S+", " ", _norm(t))                              # addresses are not words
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


def strip_chrome_prefix(text: str) -> str:
    """The extract of an old page starts with its <title>, the skip link and the hero slider captions, up to the first
       'Schedule a Tour' button label. None of that is page content: drop it."""
    m = re.search(r"Skip to content\s+Accessibility tools", (text or "")[:700])
    if not m:
        return text or ""
    j = text.find("Schedule a Tour", m.end())
    return text[(j + len("Schedule a Tour")) if 0 <= j - m.end() <= 900 else m.end():].lstrip()


def clean_source(text: str, drop_link_runs: bool = True, strip_http_links: bool = False) -> tuple:
    """The source as plain words: tokens, link addresses and pasted error output removed. -> (text, noise_lines)"""
    t = strip_chrome_prefix(text or "")
    if strip_http_links:                                                    # for the fact check: a web link's label is not a fact (the link check covers links)
        t = re.sub(r"\[\[image link:[^\]]*\]\]\(https?://[^)]*\)|\[[^\]]*\]\(https?://[^)]*\)", " ", t)
    if drop_link_runs:
        t = re.sub(r"(?:\[[^\]]+\]\([^)]*\)\s*){3,}", "\n", t)                 # a run of 3+ links (a related-posts roll, a resource list): the link check covers those
    t = re.sub(r"\bImage \d+ of \d+\b", " ", t)                              # slider counters
    t = re.sub(r"\bSchedule a Tour\b(?=\s+[A-Z]|\s*$)", "\n", t)               # the button label, not a sentence
    t = re.sub(r"\[\[FTJ_[A-Z]+\|[^\]]*\]\]", " ", t)           # button / widget tokens
    t = re.sub(r"\{\{[^}]*\}\}", " ", t)
    t = re.sub(r"<[^>]+>", " ", t)                                          # raw html in an edit's replacement text
    t = re.sub(r"\b\w*_shortcode_\d+_placeholder\b", " ", t)                # gallery/shortcode placeholders from the extract
    t = re.sub(r"\[\[image link:[^\]]*\]\]\([^)]*\)", " ", t)                 # an image wrapped in a link: [[image link: alt]](href)
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)                         # [text](href) -> text
    t = re.sub(r"https?://\S+", " ", t)                                    # leftover addresses: their digits are not facts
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
    text, linktext = [], []
    for el in soup.find_all(["p", "li", "td", "th", "figcaption", "blockquote", "summary", "dt", "dd"]):
        if el.find(["p", "li", "td", "th"]):          # container: its children are counted
            continue
        if el.find("a"):                               # an item that is only links (related posts, resources): the link check covers it
            rest = el.get_text(" ", strip=True)
            for a in el.find_all("a"):
                rest = rest.replace(a.get_text(" ", strip=True), " ")
            if len(_words(rest)) < 2:
                linktext.append(el.get_text(" ", strip=True))      # still counted for numbers / e-mails / phones
                continue
        text.extend(_sentences(el.get_text(" ", strip=True)))
    return {"text": text, "headings": headings, "buttons": buttons, "linktext": linktext}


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


def _ignorable(s: str, w: list) -> bool:
    """A source line that is not a sentence to keep: a run of captions / labels (12+ words, no closing punctuation)."""
    if re.search(r"\s[xX]$", s) or re.search(r"\bRelated Articles\b", s):                                # the old blog-roll widget's heading + titles
        return True
    return len(w) >= 12 and not re.search(r"[.!?][\"')]*$", s)


# ── the check ────────────────────────────────────────────────────────────────
def check(source_text: str, output_html: str) -> dict:
    facts_text = clean_source(source_text, drop_link_runs=False, strip_http_links=True)[0]   # facts: numbers, phones, e-mails (not web-link labels)
    facts_all = clean_source(source_text, drop_link_runs=False)[0]   # a number anywhere in the source (link labels too, e.g. "Web Code #220960") is not "new" if the page keeps it
    facts_text = " ".join(u for u in _sentences(facts_text) if not _ignorable(u, _words(u)))   # but caption runs / widget lists the page may drop are not "lost"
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
        if _ignorable(s, w):
            continue
        if _cover(w, out_g) < NEW_NGRAM:
            omitted.append(s)

    no_web_links = re.sub(r'<a\s[^>]*href="https?://[^"]*"[^>]*>.*?</a>', " ", output_html or "", flags=re.S)
    nw = output_units(no_web_links)
    out_fact_text = " ".join(nw["text"] + nw["headings"] + nw["linktext"])      # mailto:/tel: link-only items stay in (staff e-mails, phones)
    fs, fo, fa = facts(facts_text), facts(out_fact_text), facts(facts_all)
    delta = {}
    for k in ("money", "phones", "emails", "numbers"):
        delta[f"new_{k}"] = sorted(fo[k] - fa[k])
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


# ── repair: put the source's own words back ──────────────────────────────────
def _raw_sentences(text: str) -> list:
    out = []
    for chunk in re.split(r"\n+", text):
        for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\"'(\[])", chunk):
            s = re.sub(r"[ \t\u00a0]+", " ", _html.unescape(s)).strip()
            if s:
                out.append(s)
    return out


_LEAF = re.compile(r"(<(p|li|td|th)(?:\s[^>]*)?>)(.*?)(</\2>)", re.S)
_MARKUP = re.compile(r"<(?!/?br\b)[a-zA-Z/]")


def repair(source_text: str, html_in: str) -> tuple:
    """Make the model's text the source's text. In every plain paragraph / list item / table cell:
         a sentence that matches the source        -> kept
         a sentence that is the source reworded    -> replaced by the source sentence, word for word
         a sentence that is not in the source      -> removed (a paragraph left empty is removed with its block)
       Elements that contain inline markup (links, bold) are left alone and left to the gate.
       Returns (html, {"restored": n, "removed": n, "blocks_removed": n, "skipped_markup": n})."""
    st, _ = clean_source(source_text)
    src = []
    for r in _raw_sentences(st):
        w = _words(r)
        if w:
            src.append({"raw": r, "w": w, "g": _gram_sets(w)})
    all_g = _gram_sets([w for s in src for w in s["w"]])
    used, stats = set(), {"restored": 0, "removed": 0, "blocks_removed": 0, "skipped_markup": 0}

    def best(w):
        g = _gram_sets(w)
        top, ti = 0.0, -1
        for i, s in enumerate(src):
            sc = (_cover(w, s["g"]) + _cover(s["w"], g)) / 2
            if sc > top:
                top, ti = sc, i
        return ti, top

    def fix_line(line):
        parts = []
        for s in _raw_sentences(line):
            w = _words(s)
            if len(w) < MIN_WORDS:
                parts.append(s)
                continue
            if _cover(w, all_g) >= SAME_NGRAM:
                i, sc = best(w)
                if i >= 0 and sc >= SAME_NGRAM:
                    used.add(i)
                parts.append(s)
                continue
            i, sc = best(w)
            if i >= 0 and sc >= 0.55 and i not in used:
                used.add(i)
                parts.append(src[i]["raw"])
                stats["restored"] += 1
            else:
                stats["removed"] += 1
        return " ".join(parts)

    def fix(m):
        open_t, tag, inner, close_t = m.group(1), m.group(2), m.group(3), m.group(4)
        if _MARKUP.search(inner):
            stats["skipped_markup"] += 1
            return m.group(0)
        text = _html.unescape(re.sub(r"<br\s*/?>", "\n", inner))
        lines = [fix_line(l) for l in text.split("\n") if l.strip()]
        lines = [l for l in lines if l]
        if not lines:
            stats["blocks_removed"] += 1
            return "<!--ftj-remove-->" if tag == "p" else (open_t + close_t if tag in ("td", "th") else "")
        return open_t + "<br>".join(_html.escape(l, quote=False) for l in lines) + close_t

    def fix_heading(m):
        txt = _plain(m.group(2))
        w = _words(txt)
        if len(w) >= 2 and not _MARKUP.search(m.group(2)) and _cover(w, all_g) < NEW_NGRAM:
            stats["headings_removed"] = stats.get("headings_removed", 0) + 1
            return "<!--ftj-remove-h-->"
        return m.group(0)

    out = re.sub(r"<(h[1-6])(?:\s[^>]*)?>(.*?)</\1>", lambda m: fix_heading(m) if m.lastindex else m.group(0), html_in, flags=re.S)
    out = _LEAF.sub(fix, out)
    out = re.sub(r"<!-- wp:heading[^>]*-->\s*<!--ftj-remove-h-->\s*<!-- /wp:heading -->\s*", "", out)
    out = out.replace("<!--ftj-remove-h-->", "")
    out = re.sub(r"<!-- wp:paragraph[^>]*-->\s*<!--ftj-remove-->\s*<!-- /wp:paragraph -->\s*", "", out)
    out = out.replace("<!--ftj-remove-->", "")
    return out, stats


_ELEM = re.compile(r"<(p|li|td|th|summary|h[1-6])(?:\s[^>]*)?>(.*?)</\1>", re.S)
_CLOSER = re.compile(r"<!-- /wp:([\w/-]+) -->")
_OWN_BLOCK = {"paragraph", "heading", "list", "table", "details", "quote", "pullquote", "verse", "preformatted"}


def _plain(inner: str) -> str:
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", inner))).strip()


def restore_omitted(source_text: str, html_in: str, force: list | None = None) -> tuple:
    """Put back, word for word, every source sentence the page left out: after the sentence that precedes it in the source
       (a left-out question with its answers becomes a details block when the page uses them). -> (html, [restored sentences])"""
    st, _ = clean_source(source_text)
    src = []
    for r in _raw_sentences(st):
        w = _words(r)
        if len(w) >= MIN_WORDS and not _ignorable(r, w):
            src.append({"raw": r, "w": w, "g": _gram_sets(w)})
    restored, html_cur = [], html_in
    force_set = {" ".join(_words(x)) for x in (force or [])}     # sentences the check says are gone even though their words appear elsewhere
    done: set = set()
    for _ in range(80):
        out_units, every_word = [], []                  # (end_pos, tag, start_pos, words, grams)
        for m in _ELEM.finditer(html_cur):
            for sent in _sentences(_plain(m.group(2))):
                w = _words(sent)
                every_word.extend(w)
                if len(w) >= MIN_WORDS:
                    out_units.append((m.end(), m.group(1), m.start(), w, _gram_sets(w)))
        out_all = _gram_sets(every_word)
        present = {}
        missing = []
        for i, s in enumerate(src):
            if _cover(s["w"], out_all) >= NEW_NGRAM and not (i not in done and " ".join(s["w"]) in force_set):
                top, pos = 0.0, None
                for u in out_units:
                    sc = (_cover(s["w"], u[4]) + _cover(u[3], s["g"])) / 2
                    if sc > top:
                        top, pos = sc, u
                if pos is not None and top >= 0.5:
                    present[i] = pos
            else:
                missing.append(i)
        if not missing:
            break
        i0 = missing[0]
        group = [i0]
        while group[-1] + 1 in missing:
            group.append(group[-1] + 1)
        done.update(group)
        prev = [j for j in present if j < i0]
        anchor = present[max(prev)] if prev else None
        uses_details = "<summary" in html_cur
        blocks, k = [], 0
        starts_q = src[group[0]]["raw"].rstrip().endswith("?") and len(src[group[0]]["w"]) <= 30 and uses_details
        while k < len(group):
            r = src[group[k]]["raw"]
            if r.rstrip().endswith("?") and uses_details and len(src[group[k]]["w"]) <= 30:
                answers = []
                k += 1
                while k < len(group) and not src[group[k]]["raw"].rstrip().endswith("?"):
                    answers.append(src[group[k]]["raw"])
                    k += 1
                inner = "\n".join(f"<!-- wp:paragraph -->\n<p>{_html.escape(a, quote=False)}</p>\n<!-- /wp:paragraph -->" for a in answers)
                blocks.append(f'<!-- wp:details -->\n<details class="wp-block-details"><summary>{_html.escape(r, quote=False)}</summary>\n{inner}\n</details>\n<!-- /wp:details -->')
            else:
                blocks.append(f"<!-- wp:paragraph -->\n<p>{_html.escape(r, quote=False)}</p>\n<!-- /wp:paragraph -->")
                k += 1
        text = "\n\n".join(blocks)
        if anchor is None:
            pos = 0
            ins = text + "\n\n"
        else:
            end, tag = anchor[0], anchor[1]
            if tag == "summary":
                lo = html_cur.rfind("<!-- wp:details", 0, end)
                lc = html_cur.find("<!-- /wp:details -->", lo) if lo >= 0 else -1
                if starts_q and lc >= end:              # the left-out thing is a new question: it goes after this item, not inside it
                    pos, ins = lc + len("<!-- /wp:details -->"), "\n\n" + text
                else:                                    # left-out answers belong right under their question
                    pos, ins = end, "\n" + text
            else:
                lo = html_cur.rfind("<!-- wp:details", 0, end)
                lc = html_cur.find("<!-- /wp:details -->", lo) if lo >= 0 else -1
                inside = lo >= 0 and lc >= end
                if starts_q and inside:                 # a new question goes after the details block it would otherwise land in
                    pos = lc + len("<!-- /wp:details -->")
                else:
                    c = _CLOSER.search(html_cur, end)
                    if c and c.group(1) == "list-item":
                        c = _CLOSER.search(html_cur, c.end())
                    pos = c.end() if c and c.group(1) in _OWN_BLOCK else end
                ins = "\n\n" + text
        html_cur = html_cur[:pos] + ins + html_cur[pos:]
        restored.extend(src[g]["raw"] for g in group)
    return html_cur, restored


def _lost_fact_sentences(source_text: str, r: dict) -> list:
    """Source sentences that carry a number / price / phone / e-mail the page lost (e.g. a "April 23 - 29, 2027" date line)."""
    lost = [v for k, vals in r.items() if k.startswith("lost_") for v in vals]
    if not lost:
        return []
    st = clean_source(source_text, drop_link_runs=False, strip_http_links=True)[0]
    out = []
    for sent in _raw_sentences(st):
        if any(re.search(r"(?<![\d$,.])" + re.escape(v) + r"(?![\d,])", sent) for v in lost) and sent not in out:
            out.append(sent)
    return out


def enforce(system: str, prompt: str, html_out: str, source_text: str, llm, retries: int = 1, log=None) -> tuple:
    """Edit-mode gate: repair the output, ask the model to restore left-out sentences (up to `retries` times), repair again.
       llm(system, prompt) -> (html, slug).  Returns (html, result, held, info)."""
    say = (lambda m: log.info(m)) if log else (lambda m: None)
    cur, stats = repair(source_text, html_out)
    cur, put_back = restore_omitted(source_text, cur)
    stats["omitted_restored"] = len(put_back)
    r = check(source_text, cur)
    need = list(r["detail"]["omitted"]) + _lost_fact_sentences(source_text, r)
    if need:                                                                # their words are on the page, but not as that sentence: put them back as written
        cur, put2 = restore_omitted(source_text, cur, force=need)
        if put2:
            put_back = put_back + put2
            stats["omitted_restored"] = len(put_back)
            r = check(source_text, cur)
    info = {"repair": stats, "retries": 0, "restored_omitted": put_back}
    say(f"  edit mode: repaired {stats['restored']} reworded, removed {stats['removed']} invented sentence(s), "
        f"{stats['blocks_removed']} block(s), put back {stats['omitted_restored']} left-out sentence(s); {r['omitted']} omitted, {r['new_prose']} new prose left")
    tries = 0
    while r["omitted"] and tries < retries:
        tries += 1
        miss = "\n".join("- " + s for s in r["detail"]["omitted"][:25])
        p2 = (prompt + "\n\nYOUR PREVIOUS ANSWER (a page built from the source above):\n" + cur +
              "\n\nPROBLEM: it left out these sentences that are in the SOURCE CONTENT:\n" + miss +
              "\n\nReturn the complete corrected page. Put each missing sentence back word for word, in the place where it belongs in "
              "the source order. Change nothing else, and add no new sentences. First line SLUG: ..., then the Gutenberg HTML.")
        out2, _ = llm(system, p2)
        if not out2:
            break
        cand, st2 = repair(source_text, out2)
        r2 = check(source_text, cand)
        info["retries"] = tries
        say(f"  edit mode retry {tries}: omitted {r['omitted']} -> {r2['omitted']}, new prose {r['new_prose']} -> {r2['new_prose']}")
        if (r2["omitted"] + r2["new_prose"]) <= (r["omitted"] + r["new_prose"]):
            cur, r, info["repair"] = cand, r2, st2
    held = r["severity"] == "HIGH" or r["omitted"] > 0 or r["new_prose"] > 0
    return cur, r, held, info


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


def balance_problems(html: str) -> list:
    """A model answer that was cut off (output limit) or broke its markup: block comments or tags that do not pair up.
       Returns a list of short problem descriptions (empty = fine)."""
    out = []
    opens = len(re.findall(r"<!-- wp:[\w/-]+(?:\s+\{.*?\})?\s*-->", html or "", flags=re.S))
    closes = len(re.findall(r"<!-- /wp:", html or ""))
    selfc = len(re.findall(r"<!-- wp:[\w/-]+(?:\s+\{.*?\})?\s*/-->", html or "", flags=re.S))
    if opens - selfc != closes:
        out.append(f"blocks: {opens - selfc} opened, {closes} closed")
    for t in ("div", "figure", "ul", "ol", "li", "a", "blockquote", "details", "table", "p"):
        o, c = len(re.findall(rf"<{t}[\s>]", html or "")), len(re.findall(rf"</{t}>", html or ""))
        if o != c:
            out.append(f"<{t}>: {o} opened, {c} closed")
    return out
