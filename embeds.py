"""
embeds.py  --  Third-party embeds the text extract cannot carry (currently: Roobrik survey widgets).

The extract keeps only text, so the old pages' <script> embeds are lost. roobrik_capture.py scans the old
site once and writes data/roobrik_widgets.json (the table):

    {"widgets": {"sidebar_seniorliving": {"id": "61bf...", "loader": "https://tools.roobrik.com/..."}, ...},
     "pages":   {"http://alpha.local/living-options/...": "sidebar_seniorliving", ...}}

Rewrite flow (used by 6_rewrite_pages.py):
  1. add_roobrik_token(url, text)   BEFORE the model: puts [[FTJ_ROOBRIK|key]] into the source text of every
                                    page that had a widget.
  2. expand_roobrik(markup)         AFTER the model: the token becomes a Custom HTML block with that widget's
                                    script from the table, or, if the key is not in the table or
                                    config.ROOBRIK_MODE == "placeholder", a visible placeholder block (class
                                    ftj-embed-placeholder) so it can be found and fixed later.
"""

import html
import json
import os
import re

import config

TABLE_JSON = os.path.join(config.DATA_DIR, "roobrik_widgets.json")
_TOKEN = re.compile(r"\[\[FTJ_ROOBRIK\|([\w]+)\]\]")
_P_WRAPPED = re.compile(
    r"<!--\s*wp:paragraph\s*-->\s*<p[^>]*>\s*(\[\[FTJ_ROOBRIK\|\w+\]\])\s*</p>\s*<!--\s*/wp:paragraph\s*-->")


def norm(u: str) -> str:
    return (u or "").strip().rstrip("/")


def load_table() -> dict:
    if not os.path.exists(TABLE_JSON):
        return {"widgets": {}, "pages": {}}
    with open(TABLE_JSON, encoding="utf-8") as f:
        return json.load(f)


def add_roobrik_token(url: str, text: str, table: dict | None = None) -> tuple[str, str]:
    """Returns (text, key). Adds the token on its own line after the first line of the text."""
    table = load_table() if table is None else table
    key = table.get("pages", {}).get(norm(url))
    if not key:
        return text, ""
    head, sep, tail = text.partition("\n")
    return f"{head}\n[[FTJ_ROOBRIK|{key}]]\n{tail}" if sep else f"{text}\n[[FTJ_ROOBRIK|{key}]]", key


def _embed(key: str, w: dict) -> str:
    div = f"rb_widget_{key}_content"
    code = (f'<script src="{html.escape(w["loader"], quote=True)}"></script>\n'
            f'<div id="{div}"></div>\n'
            f'<script>rbWidget_{key}.Show("{div}");</script>')
    return f'<!-- wp:html -->\n<div class="ftj-roobrik">\n{code}\n</div>\n<!-- /wp:html -->'


def _placeholder(key: str) -> str:
    return ('<!-- wp:group {"className":"ftj-embed-placeholder"} -->\n<div class="wp-block-group ftj-embed-placeholder">'
            f'<!-- wp:paragraph --><p><strong>Roobrik survey widget needed:</strong> {html.escape(key)}</p><!-- /wp:paragraph -->'
            '</div>\n<!-- /wp:group -->')


def expand_roobrik(markup: str, table: dict | None = None) -> tuple[str, list]:
    """Returns (markup, [keys that got a placeholder instead of the real embed])."""
    table = load_table() if table is None else table
    widgets = table.get("widgets", {})
    mode = getattr(config, "ROOBRIK_MODE", "embed")
    fell_back = []

    def sub(m):
        key = m.group(1)
        if mode == "embed" and key in widgets:
            return _embed(key, widgets[key])
        fell_back.append(key)
        return _placeholder(key)

    markup = _P_WRAPPED.sub(r"\1", markup)
    markup = _TOKEN.sub(sub, _wrap_in_sidebar(markup))
    return markup, fell_back


_SB_OPEN, _SB_CLOSE = '<!-- wp:ftj/sidebar-content {"position":"top"} -->', "<!-- /wp:ftj/sidebar-content -->"
_SB_OPEN_RE = re.compile(r"<!--\s*wp:ftj/sidebar-content\b")


def _wrap_in_sidebar(markup: str) -> str:
    """Roobrik boxes belong in the page's right-hand sidebar (the FTJ Sidebar Bridge plugin's block).
    Wrap any token the model left outside a sidebar block; leave ones already inside one alone."""
    if not getattr(config, "ROOBRIK_IN_SIDEBAR", True):
        return markup
    out, pos = [], 0
    for m in _TOKEN.finditer(markup):
        if m.group(1).startswith("fullwidth_"):      # full-width surveys (the quiz pages) stay in the page body
            continue
        before = markup[:m.start()]
        inside = len(_SB_OPEN_RE.findall(before)) > before.count(_SB_CLOSE)
        out.append(markup[pos:m.start()])
        out.append(m.group(0) if inside else f"{_SB_OPEN}{m.group(0)}{_SB_CLOSE}")
        pos = m.end()
    out.append(markup[pos:])
    return "".join(out)


def leftover_tokens(markup: str) -> int:
    return len(_TOKEN.findall(markup))
