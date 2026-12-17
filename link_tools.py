"""
link_tools.py - hyperlink inventory + 1:1 link check for the page rewrite.

Every <a href> in a page's content area is recorded in order with its text, target and kind:
  page      link to another page on the old site          (remap list decides: keep / remap / dead)
  file      link to an uploaded file (pdf, doc, xls, ...)  (the PDF stage turns PDFs into pages)
  external  another website (includes video sites)
  mail / tel / anchor (#fragment on the same page)

The same inventory feeds (a) the text the model sees (links are kept inline as [text](href)) and (b) a check after the
rewrite that every source link is in the output and nothing was invented. The remap step later reads the same lists.
"""
import os
import re
from urllib.parse import urljoin, urlparse, urldefrag, unquote

import config

IMG_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".avif"}   # links to an image file: gallery / lightbox targets
FILE_EXT = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".zip", ".csv", ".txt", ".rtf", ".mp3", ".mp4", ".mov"}
_SITE_HOSTS = None


def _hosts() -> set:
    global _SITE_HOSTS
    if _SITE_HOSTS is None:
        hs = set()
        for u in (config.SITE_URL, getattr(config, "OLD_SITE_PUBLIC_URL", "")):
            h = urlparse(u or "").netloc.lower().removeprefix("www.")
            if h:
                hs.add(h)
        _SITE_HOSTS = hs
    return _SITE_HOSTS


def unwrap_tracker(u: str) -> str:
    """Proofpoint 'urldefense' wrapped links (pasted in from email) back to the real address."""
    p = urlparse(u)
    if "urldefense" in p.netloc.lower() and "u=" in p.query:
        from urllib.parse import parse_qs
        raw = parse_qs(p.query).get("u", [""])[0]
        if raw:
            return raw.replace("_", "/").replace("-3A", ":").replace("-2D", "-").replace("-2E", ".").replace("-3F", "?").replace("-3D", "=").replace("-26", "&").replace("-25", "%").replace("-2F", "/")
    return u


def classify(href: str, page_url: str) -> tuple[str, str]:
    """(kind, absolute_href)."""
    h = (href or "").strip()
    low = h.lower()
    if low.startswith("mailto:"):
        return "mail", h
    if low.startswith("tel:"):
        return "tel", h
    if low.startswith("#") or not h:
        return "anchor", h
    if low.startswith(("javascript:", "data:")):
        return "other", h
    absu = urljoin(page_url, h)
    p = urlparse(absu)
    host = p.netloc.lower().removeprefix("www.")
    if host in _hosts():
        ext = "." + p.path.rsplit(".", 1)[-1].lower() if "." in p.path.rsplit("/", 1)[-1] else ""
        return ("file" if ext in FILE_EXT else "image" if ext in IMG_EXT else "page"), absu
    return "external", unwrap_tracker(absu)


def norm(href: str, page_url: str = "") -> str:
    """Comparison key: absolute, no fragment (except same-page anchors), no trailing slash, host lowercase, www dropped,
    http/https and alpha vs live host treated as the same site."""
    h = (href or "").strip()
    if not h or h.lower().startswith(("mailto:", "tel:")):
        return h.lower()
    if h.startswith("#"):
        return h
    absu, _ = urldefrag(urljoin(page_url or config.SITE_URL, h))
    p = urlparse(absu)
    host = p.netloc.lower().removeprefix("www.")
    if host in _hosts():
        host = "SITE"
    return f"{host}{p.path.rstrip('/')}" + (f"?{p.query}" if p.query else "")


_DROPPED = None


def dropped_pdfs() -> set:
    """Lower-cased file names of the PDFs the prep phase decided to drop (ftj_pdf_decisions.csv, decision Drop)."""
    global _DROPPED
    if _DROPPED is None:
        import csv
        _DROPPED = set()
        path = config.prep_file("ftj_pdf_decisions.csv")
        if os.path.exists(path) and getattr(config, "LINK_STRIP_DROPPED_PDFS", True):
            with open(path, encoding="utf-8-sig", newline="") as f:
                for r in csv.DictReader(f):
                    if (r.get("decision") or "").strip().lower() == "drop":
                        _DROPPED.add(unquote((r.get("file") or "").strip()).lower())
    return _DROPPED


def is_dropped_pdf(href: str) -> bool:
    p = urlparse((href or "").strip())
    return p.path.lower().endswith(".pdf") and unquote(p.path.split("/")[-1]).lower() in dropped_pdfs()


def is_stripped(href: str) -> bool:
    """A link we remove (keeping its words): a dropped PDF, or an internal path listed in config.LINK_STRIP_PATHS."""
    if is_dropped_pdf(href):
        return True
    paths = [x.rstrip("/").lower() for x in getattr(config, "LINK_STRIP_PATHS", [])]
    if not paths:
        return False
    p = urlparse((href or "").strip())
    host = p.netloc.lower()
    if host and not any(h in host for h in ("alpha.local", "franketobeyjones.com", "ftj2027.local")):
        return False
    return (p.path.rstrip("/").lower() or "/") in paths


def page_links(soup, page_url: str) -> list[dict]:
    """All links in an (already chrome-stripped) soup, in document order."""
    out = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        kind, absu = classify(href, page_url)
        img = a.find("img")
        text = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        out.append({
            "text": text or (("[image] " + (img.get("alt") or "").strip()).strip() if img else ""),
            "href": href, "abs": absu, "kind": kind,
            "visible": bool(text or img),
            "img_src": (img.get("src") or img.get("data-src") or "") if img else "",
            "dropped": is_stripped(absu),
        })
    return out


def inline_links(soup, page_url: str) -> None:
    """Rewrite each <a> in the soup as the text '[text](absolute-href)' so get_text() keeps the targets."""
    for a in soup.find_all("a", href=True):
        kind, absu = classify(a["href"], page_url)
        if kind in ("anchor", "other"):
            continue
        img = a.find("img")
        text = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        if is_stripped(absu):                       # the PDF is not coming over / the page is dead: keep the words, lose the link
            a.replace_with(text)
            continue
        if not text and img:
            text = "[image link: " + ((img.get("alt") or "").strip() or "no alt") + "]"
        if not text:
            continue
        a.replace_with(f"[{text}]({absu})")


def check(source_links: list[dict], html_out: str, page_url: str) -> dict:
    """1:1 check of a page's source links against hrefs in the rewritten content (sidebar blocks included)."""
    want = {}
    for l in source_links:
        if l["kind"] in ("anchor", "image", "other") or not l.get("visible", True) or l.get("dropped"):
            continue
        want.setdefault(norm(l["abs"], page_url), l)
    got = {}
    for h in re.findall(r'href="([^"]*)"', html_out):
        if h.startswith("#") or re.search(r"\.(jpe?g|png|gif|webp|svg|avif)(\?|$)", h, re.I):
            continue
        got.setdefault(norm(h, page_url), h)
    missing = [want[k] for k in want if k not in got]
    extra = [got[k] for k in got if k not in want]
    return {"source": len(want), "output": len(got), "missing": missing, "extra": extra}


# ── Edits that span a link: the source text carries [text](href), the edit text does not ───────────────────────
_MD_LINK = re.compile(r"\[([^\]]*)\]\(([^)\s]*)\)")


def apply_edit_through_links(text: str, original: str, replacement: str, flex) -> tuple[str, bool]:
    """Replace `original` (plain text) in `text` even where it overlaps [link text](href) markup. The replaced span
    is swapped for `replacement`, so a link inside the replaced sentence goes with it (that is what the edit is for)."""
    plain, idx, pos = [], [], 0
    for m in _MD_LINK.finditer(text):
        for i in range(pos, m.start()):
            plain.append(text[i]); idx.append(i)
        for k, ch in enumerate(m.group(1)):
            plain.append(ch); idx.append(m.start() + 1 + k)
        pos = m.end()
    for i in range(pos, len(text)):
        plain.append(text[i]); idx.append(i)
    plain_s = "".join(plain)
    m = re.search(flex(original), plain_s)
    if not m or m.end() <= m.start():
        return text, False
    start, end = idx[m.start()], idx[m.end() - 1] + 1
    if start > 0 and text[start - 1] == "[":                    # span starts inside a link: take the whole link
        start -= 1
    # span ends inside a link's text: extend to the end of that link
    for lk in _MD_LINK.finditer(text, max(0, start - 1)):
        if lk.start() < end <= lk.end():
            end = lk.end()
            break
    return text[:start] + replacement + text[end:], True


def repair_missing(markup: str, missing: list[dict], heading: str = "Related links") -> str:
    """Nothing is lost silently: links the rewrite left out go back as a row of buttons after the last body block."""
    import sidebar_layout as sl
    from html import escape
    items = [l for l in missing if l.get("text") and l["kind"] != "image"]
    if not items:
        return markup
    seen, btns = set(), []
    for l in items:
        if l["abs"] in seen:
            continue
        seen.add(l["abs"])
        ext = ' target="_blank" rel="noopener"' if l["kind"] == "external" else ""
        label = l["text"][:1].upper() + l["text"][1:]
        btns.append('<!-- wp:button --><div class="wp-block-button">'
                    f'<a class="wp-block-button__link wp-element-button" href="{escape(l["abs"], quote=True)}"{ext}>{escape(label)}</a>'
                    '</div><!-- /wp:button -->')
    block = (f'\n\n<!-- wp:heading {{"level":3}} -->\n<h3 class="wp-block-heading">{heading}</h3>\n<!-- /wp:heading -->\n\n'
             '<!-- wp:buttons --><div class="wp-block-buttons">\n' + "\n".join(btns) + "\n</div><!-- /wp:buttons -->\n")
    body = [b for b in sl._top_level(markup) if b["name"] != "ftj/sidebar-content"]
    at = body[-1]["end"] if body else len(markup)
    return markup[:at] + block + markup[at:]
