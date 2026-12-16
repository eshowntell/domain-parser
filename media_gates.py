"""
media_gates.py  --  Quality gates for image alt text (used by phoso_bridge.py --reconcile).

1. ALT-TEXT GATE   alt_ok(alt, filename)
   An existing alt text / caption from the old site is KEPT only if it is real prose:
     - more than 3 words (config.ALT_MIN_WORDS = 4),
     - does not end in an image extension (.jpg .jpeg .png .webp .gif .avif ...), and
     - is not just the file name (stem with dashes / underscores turned into spaces, or IMG_1234 / DSC01234 style).
   Anything else is a default and is replaced by Phoso's generated caption.

2. NAME-SPELLING GATE   fix_names(text)
   Corrects known misspellings of proper names using config.NAME_FIXES, e.g. "Lilian Pratt" -> "Lillian Pratt".
   Case-insensitive, whole-word, and the replacement keeps a leading capital. Returns the fixed text and what changed,
   so the reconcile report can show every correction.
"""

import os
import re

import config

IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".bmp", ".tif", ".tiff", ".heic", ".svg")
# Text that gallery/lightbox plugins and CMSes leave in alt fields; never real descriptions.
_JUNK = re.compile(r"retrieving data|wait a few seconds|loading\b|click here|click to (?:enlarge|view|zoom)|read more|"
                   r"image \d+ of \d+|placeholder|lorem ipsum|undefined|\bnull\b|^photo of$|^image$|^picture$", re.I)
_CAMERA = re.compile(r"^(img|dsc|dscn|pxl|image|photo|screenshot|untitled|scan)[\s_-]*\d*[\s_-]*\d*$", re.I)


def _words(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9][A-Za-z0-9'’&.-]*", text or "")


def alt_ok(alt: str, filename: str = "") -> tuple[bool, str]:
    """(passes, reason). reason is '' when it passes."""
    a = (alt or "").strip()
    if not a:
        return False, "empty"
    if a.lower().endswith(IMAGE_EXTS):
        return False, "ends in a file extension"
    stem = os.path.splitext(os.path.basename(filename or ""))[0]
    norm = lambda s: re.sub(r"[\s_.-]+", " ", s).strip().lower()
    if stem and norm(a) == norm(stem):
        return False, "same as the file name"
    if _CAMERA.match(norm(a).replace(" ", "")) or _CAMERA.match(a):
        return False, "camera/default name"
    if _JUNK.search(a):
        return False, "plugin/placeholder text"
    minw = getattr(config, "ALT_MIN_WORDS", 4)
    if len(_words(a)) < minw:
        return False, f"fewer than {minw} words"
    return True, ""


def trim_alt(text: str, limit: int = 125) -> str:
    """Trim to `limit` characters on a word boundary (no mid-word cut)."""
    t = (text or "").strip()
    if len(t) <= limit:
        return t
    cut = t[:limit].rsplit(" ", 1)[0].rstrip(",;:-")
    return cut or t[:limit]


def fix_names(text: str) -> tuple[str, list[str]]:
    """Apply config.NAME_FIXES {wrong: right}. Returns (fixed text, ['Lilian Pratt -> Lillian Pratt', ...])."""
    fixes = getattr(config, "NAME_FIXES", {}) or {}
    changed: list[str] = []
    out = text or ""
    for wrong, right in fixes.items():
        pat = re.compile(r"(?<![A-Za-z])" + re.escape(wrong).replace(r"\ ", r"\s+") + r"(?![A-Za-z])", re.I)
        if pat.search(out):
            out = pat.sub(right, out)
            changed.append(f"{wrong} -> {right}")
    return out, changed


FUSE_SYSTEM = """You write alt text for images on a senior-living community website.
You are given a machine caption of ONE photo and some text from the page it appears on.
Rules:
- One sentence, 8 to 18 words, at most 125 characters.
- Describe only what the machine caption says is visible. Never add objects, people or details it does not mention.
- Use the page text ONLY for the correct proper name or place (for example the building name). Mention it at most
  once, and only if the photo shows the building, grounds or an interior of the community; leave it out for logos,
  badges, icons and close-ups. Spell names exactly as they appear in the page text.
- No "image of", "photo of", "picture of". No keyword lists. No quotation marks.
- A STAFF LABEL may be given. It is a short name staff wrote for the photo and is sometimes generic or wrong.
  Use it only for the kind of room or space (dining room, recreation room, hall, bedroom...), and only when
  the machine caption's contents do not contradict it. If the label names a different kind of thing than the
  caption describes (for example a campus or aerial view for an interior), ignore the label.
  Do not copy words like "Design", "Style", "Structure" or "Facilities" from it.
- Output the alt text only."""


def staff_label(existing_alt: str) -> str:
    """Reduce an old-site alt text to just the staff's own label: drop the repeated place suffix and file-name-like text."""
    t = fix_names(existing_alt or "")[0]
    t = re.split(r"\s+(?:in|at|of)?\s*Lillian Pratt|\s+Assisted Living Facilities", t, maxsplit=1)[0]
    t = re.sub(r"\s+\d+$", "", t).strip(" -,.")
    if not t or t.lower().endswith(IMAGE_EXTS) or _JUNK.search(t):
        return ""
    return t


def fuse_alt(caption: str, title: str, page_text: str, ocr: str = "", label: str = "", limit: int = 125, words: str = "8 to 18", allow_name: bool = True, extra: str = "") -> str:
    """Alt text from a Florence caption + the page's title/text, written by the configured LLM (config.LLM_TASKS['rewrite']).
    The model never sees the image. Returns '' if the call fails (caller falls back to the plain caption)."""
    from rewrite_utils import llm_complete
    prompt = (f"PAGE TITLE: {title}\nPAGE TEXT (excerpt): {page_text[:1500]}\n\nMACHINE CAPTION OF THE PHOTO: {caption}\n"
              f"{('STAFF LABEL: ' + label + chr(10)) if label else ''}"
              f"{('TEXT FOUND IN THE PHOTO: ' + ocr) if ocr else ''}\n"
              + ("NAME POLICY: you may name the community/place once.\n" if allow_name else
                 "NAME POLICY: do NOT name the community or place in this alt text; describe only the photo.\n")
              + "\nAlt text:")
    system = FUSE_SYSTEM.replace("8 to 18 words, at most 125 characters", f"{words} words, at most {limit} characters")
    system += ("\n" + extra) if extra else ""
    out, _ = llm_complete(system, prompt, task="rewrite", max_tokens=120, temperature=0.2)
    out = fix_names((out or "").strip().strip('"').strip())[0]
    return trim_alt(out, limit + 25)
