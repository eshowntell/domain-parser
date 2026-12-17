"""
money_edits.py  --  Apply the hand-made money edits (data/06e_money_edits.json) during the page rewrite.

Made by 6e_money_worklist.py (--compile / --compile-pairs). Used by 6_rewrite_pages.py:

  1. apply_edits(url, source_text)    BEFORE the model sees the page: each original sentence/chunk is
                                      swapped for its replacement (an empty replacement removes it).
                                      Pricing buttons arrive as [[FTJ_BUTTON|/path|Text]] tokens.
  2. expand_buttons(model_output)     AFTER the model answers: each token becomes a core WordPress
                                      button block. The model never has to write block markup for it.

If data/06e_money_edits.json does not exist, nothing changes.
"""

import html
import json
import os
import re

import config

EDITS_JSON = os.path.join(config.DATA_DIR, "06e_money_edits.json")

_BTN_TOKEN = re.compile(r"\[\[FTJ_BUTTON\|([^|\]]+)\|([^\]]+)\]\]")
# a token the model wrapped in its own paragraph block: unwrap it so the button is not inside a <p>
_P_WRAPPED = re.compile(
    r"<!--\s*wp:paragraph\s*-->\s*<p[^>]*>\s*(\[\[FTJ_BUTTON\|[^\]]+\]\])\s*</p>\s*<!--\s*/wp:paragraph\s*-->")


def norm(u: str) -> str:
    return (u or "").strip().rstrip("/")


_PHONE = r"\(?\d{3}\)?[\s.-]*\d{3}[\s.-]*\d{4}"


def flex(find: str) -> str:
    """Regex for `find` that tolerates whitespace, curly-quote and dash differences, a stray space
    before sentence punctuation (the scrape gives 'today !' where the page says 'today!'), and a
    different phone number (the dashboard can show the corrected number, the page still holds the old one)."""
    def tok(w: str) -> str:
        if "PHONENUM" in w:
            head, _, tail = w.partition("PHONENUM")
            return re.escape(head) + _PHONE + ((r"\s*" + tok(tail)) if tail else "")
        out = ""
        for k, ch in enumerate(w):
            if ch in "'’‘":
                out += "['’‘]"
            elif ch in '"“”':
                out += '["“”]'
            elif ch in "-–—":
                out += r"\s*[-–—]\s*" if (k == 0 or k == len(w) - 1 or ch in "–—") else "[-–—]"
            elif ch in "!?.,;:" and k > 0:
                out += r"\s*" + re.escape(ch)
            else:
                out += re.escape(ch)
        return out
    find = re.sub(_PHONE, "PHONENUM", find)
    return r"\s+".join(tok(w) for w in re.split(r"\s+", find.strip()) if w)


def load_edits() -> dict:
    if not os.path.exists(EDITS_JSON):
        return {}
    try:
        with open(EDITS_JSON, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def apply_edits(url: str, text: str, edits: dict | None = None) -> tuple[str, int, list]:
    """Returns (new_text, applied_count, missed_originals)."""
    edits = load_edits() if edits is None else edits
    items = edits.get(norm(url), [])
    applied, missed = 0, []
    for it in items:
        orig, repl = it.get("original", ""), it.get("replacement", "")
        if not orig:
            continue
        if orig in text:
            text = text.replace(orig, repl)
            applied += 1
        else:
            new, n = re.subn(flex(orig), lambda m: repl, text)
            if n:
                text, applied = new, applied + 1
            else:
                missed.append(orig[:80])
    return text, applied, missed


def button_block(href: str, text: str) -> str:
    """A core WordPress (Gutenberg) button: works under any block theme."""
    return ('<!-- wp:buttons --><div class="wp-block-buttons"><!-- wp:button --><div class="wp-block-button">'
            f'<a class="wp-block-button__link wp-element-button" href="{html.escape(href, quote=True)}">'
            f'{html.escape(text)}</a></div><!-- /wp:button --></div><!-- /wp:buttons -->')


def expand_buttons(markup: str) -> str:
    markup = _P_WRAPPED.sub(r"\1", markup)
    return _BTN_TOKEN.sub(lambda m: button_block(m.group(1).strip(), m.group(2).strip()), markup)


def leftover_tokens(markup: str) -> int:
    return len(_BTN_TOKEN.findall(markup))
