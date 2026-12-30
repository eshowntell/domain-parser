#!/usr/bin/env python3
"""
6d_pdf_pages.py  —  Phase 2: Convert linked PDFs into searchable WordPress pages.

For each PDF linked from the old site:
  1. Collects PDF URLs from the content inventory (02_content.json)
  2. Downloads PDFs to data/06d_pdfs/
  3. Extracts text via pdfplumber (falls back to OCR via pytesseract for scans)
  4. Extracts embedded images via PyMuPDF (fitz)
  5. Uploads the PDF + extracted images to the new WP media library
  6. Calls Claude to generate a Gutenberg page from the extracted content
  7. Appends a wp:file download block linking to the uploaded PDF
  8. Optionally POSTs the page to the new site as a draft

Produces a searchable page that AI bots can parse, with the original PDF
still available as a download.

Dependencies (pip install):
  pdfplumber PyMuPDF pytesseract pdf2image Pillow requests tqdm

System deps for OCR fallback:
  tesseract-ocr  (apt install / choco install / brew install)
  poppler-utils   (for pdf2image)

Usage
─────
  python 6d_pdf_pages.py                     # dry-run: extract + generate only
  python 6d_pdf_pages.py --post              # extract, generate, upload, post
  python 6d_pdf_pages.py --post --limit 5    # smoke test
  python 6d_pdf_pages.py --force             # redo already-processed PDFs
  python 6d_pdf_pages.py --url /path/to.pdf  # single PDF by URL path
  python 6d_pdf_pages.py --skip-upload       # generate pages but don't upload media
  python 6d_pdf_pages.py --collect-only      # just build the PDF list, download nothing

Outputs
───────
  data/06d_pdfs/<slug>.pdf              — downloaded PDF files
  data/06d_pdfs/<slug>/                 — extracted images per PDF
  data/06d_pdf_pages/<slug>.json        — one record per generated page
  data/06d_pdf_inventory.json           — master list of discovered PDF URLs
"""

import argparse
import csv
import shutil
import json
import logging
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse, unquote

import requests
from tqdm import tqdm

sys.path.insert(0, os.path.dirname(__file__))
import config
import wp_paths
from utils import setup_logging, scrape_get
from rewrite_utils import (
    active_llm, active_model_label,
    call_anthropic, validate_content, slug_from_url,
    core_block_reference, BLOCK_TEMPLATES,
)

log = setup_logging("6d_pdf_pages")

# ── Paths ─────────────────────────────────────────────────────
PDF_DIR       = os.path.join(config.DATA_DIR, "06d_pdfs")
PAGES_DIR     = os.path.join(config.DATA_DIR, "06d_pdf_pages")
PDF_FILES     = os.path.join(config.DATA_DIR, "06d_pdf_files.json")   # download-only PDFs: old address -> new path, library address
INVENTORY     = os.path.join(config.DATA_DIR, "06d_pdf_inventory.json")
PAGE_COUNTS   = os.path.join(config.DATA_DIR, "06d_pdf_page_counts.json")
MEDIA_MAP     = os.path.join(config.DATA_DIR, "06_media_map.json")

CONTENT_FILE  = os.path.join(config.DATA_DIR, "02_content.json")
MERGED_FILE   = os.path.join(config.DATA_DIR, "03_merged.json")
REWRITE_DIR   = config.PHASE2_REWRITE_DIR

# ── Limits ────────────────────────────────────────────────────
MAX_PDF_PAGES     = 50      # skip PDFs longer than this (likely not a brochure)
MAX_TEXT_WORDS     = 8000    # cap text sent to Claude
MIN_TEXT_WORDS     = 20      # below this → treat as scanned, try OCR
MAX_IMAGES_PER_PDF = 20      # cap extracted images
MIN_IMAGE_BYTES    = 5000    # skip tiny images (icons, spacers, masks)
OCR_DPI            = 200     # resolution for OCR rasterization


# ══════════════════════════════════════════════════════════════════════════════
#  SYSTEM PROMPT
# ══════════════════════════════════════════════════════════════════════════════

SYSTEM_PROMPT = f"""You are a content writer for Franke Tobey Jones (FTJ), a nonprofit \
senior living community at 5340 N Bristol St, Tacoma, WA 98407. You are helping migrate \
their website to a clean new WordPress build.

Your task: given text extracted from a PDF document, create a well-structured WordPress \
page that makes this content searchable, accessible, and readable on the web.

TONE
- Warm, clear, welcoming — audience is seniors and adult children making housing decisions
- Confident but not salesy; informative but not clinical
- Clean up OCR artifacts, fix spacing issues, but preserve all factual content exactly

FORMAT
Begin your response with exactly one slug line, then the Gutenberg HTML.
The slug line must be the very first line, in this exact format:
  SLUG: your-short-slug-here

Then output ONLY WordPress Gutenberg block HTML — no preamble, no explanation, no markdown fences.
Use these blocks:
{core_block_reference()}

RULES
- Do NOT include navigation, header, or footer content
- DO preserve all factual details exactly: addresses, phone numbers, names, dates, pricing
- Clean up OCR noise (broken words, stray characters, misread punctuation) but NEVER \
  change factual content — if you're unsure about a number or name, keep the original
- Structure: organize the content logically with H2 for the first section, H3 for \
  subsequent sections. If the PDF had clear sections, mirror that structure.
- If the source text is very short or mostly boilerplate, produce a concise page — \
  don't pad it with filler
- If image URLs are provided, include them as wp:image blocks where they fit the content flow
- A download link for the original PDF will be added automatically — you don't need to \
  include one
- SLUG rules: 3-6 words, lowercase, hyphenated, descriptive of the content topic
- Output the SLUG line first, then ONLY the Gutenberg block HTML"""


# ══════════════════════════════════════════════════════════════════════════════
#  COLLECT PDF URLS
# ══════════════════════════════════════════════════════════════════════════════

def collect_pdf_urls() -> list[dict]:
    """Scan the content inventory for internal links ending in .pdf"""
    # Load page inventory
    src = MERGED_FILE if os.path.exists(MERGED_FILE) else CONTENT_FILE
    if not os.path.exists(src):
        log.error(f"No content inventory found. Run 2_extract.py first.")
        sys.exit(1)

    with open(src, encoding="utf-8") as f:
        pages = json.load(f)

    pdf_urls: dict[str, dict] = {}   # url → {url, found_on, title_hint}

    for page in pages:
        page_url = page.get("url", "")
        for link in page.get("internal_links", []):
            if link.lower().endswith(".pdf"):
                norm = link.rstrip("/")
                if norm not in pdf_urls:
                    # Derive a title hint from the filename
                    filename = unquote(urlparse(norm).path.split("/")[-1])
                    title_hint = re.sub(r"\.pdf$", "", filename, flags=re.IGNORECASE)
                    title_hint = re.sub(r"[-_]+", " ", title_hint).strip().title()
                    pdf_urls[norm] = {
                        "url": norm,
                        "found_on": [page_url],
                        "title_hint": title_hint,
                        "filename": filename,
                    }
                else:
                    pdf_urls[norm]["found_on"].append(page_url)

        # Also check external_links in case PDFs are on a CDN or subdomain
        for link in page.get("external_links", []):
            if link.lower().endswith(".pdf") and "franketobeyjones" in link.lower():
                norm = link.rstrip("/")
                if norm not in pdf_urls:
                    filename = unquote(urlparse(norm).path.split("/")[-1])
                    title_hint = re.sub(r"\.pdf$", "", filename, flags=re.IGNORECASE)
                    title_hint = re.sub(r"[-_]+", " ", title_hint).strip().title()
                    pdf_urls[norm] = {
                        "url": norm,
                        "found_on": [page_url],
                        "title_hint": title_hint,
                        "filename": filename,
                    }

    # Also scan rewrite JSONs for PDF links in image_urls/video_urls that got miscategorized
    if os.path.isdir(REWRITE_DIR):
        for fn in os.listdir(REWRITE_DIR):
            if not fn.endswith(".json"):
                continue
            try:
                with open(os.path.join(REWRITE_DIR, fn), encoding="utf-8") as f:
                    rec = json.load(f)
                for field in ("image_urls", "video_urls"):
                    for link in rec.get(field, []):
                        if link.lower().endswith(".pdf"):
                            norm = link.rstrip("/")
                            if norm not in pdf_urls:
                                filename = unquote(urlparse(norm).path.split("/")[-1])
                                title_hint = re.sub(r"\.pdf$", "", filename, flags=re.IGNORECASE)
                                title_hint = re.sub(r"[-_]+", " ", title_hint).strip().title()
                                pdf_urls[norm] = {
                                    "url": norm,
                                    "found_on": [rec.get("url", fn)],
                                    "title_hint": title_hint,
                                    "filename": filename,
                                }
            except Exception:
                continue

    results = sorted(pdf_urls.values(), key=lambda x: x["url"])
    log.info(f"  Found {len(results)} unique PDF URLs across {len(pages)} pages")
    return results


# ══════════════════════════════════════════════════════════════════════════════
#  DECISIONS (prep phase)
# ══════════════════════════════════════════════════════════════════════════════

def _pdf_key(u: str) -> str:
    """Compare PDFs by lower-cased file name (hosts and folders differ between exports)."""
    u = (u or "").strip().strip('"').replace("\\", "/")
    return unquote(u.split("/")[-1]).lower()


def _clean_path(p: str) -> str:
    p = re.sub(r"/{2,}", "/", "/" + (p or "").strip().strip("/"))
    p = re.sub(r"\.pdf$", "", p).lower()
    return "" if p == "/" else p          # a blank cell is "no planned path", not the home page


def _is_file_target(p: str) -> bool:
    """A planned path that still ends in .pdf: a download (a form), moved as a file and not turned into a page."""
    return (p or "").strip().rstrip("/").lower().endswith(".pdf")


def move_pdf_file(entry: dict, local_pdf: str, dry_run: bool) -> bool:
    """Upload a download-only PDF under its planned file name and record old address -> planned path -> library address."""
    target = entry["target_path"]
    name = target.rstrip("/").split("/")[-1] + ".pdf"            # _clean_path dropped the extension
    if dry_run:
        log.info(f"  move only: {entry['url'].split('/')[-1]} -> {name} (no page)")
        return True
    item = upload_file(local_pdf, entry.get("title_hint", name), filename=name)
    if not item:
        return False
    try:
        with open(PDF_FILES, encoding="utf-8") as f:
            files = json.load(f)
    except Exception:
        files = {}
    files[entry["url"]] = {"target_path": target + ".pdf", "media_url": item["url"], "media_id": item["id"]}
    with open(PDF_FILES, "w", encoding="utf-8") as f:
        json.dump(files, f, indent=2, ensure_ascii=False)
    log.info(f"  move only: {name} in the library (no page)")
    return True


def load_decisions() -> tuple[dict, dict]:
    """
    ftj_pdf_decisions.csv  -> which PDFs become pages (decision 'Carry over'; Drop/drop = skip)
    ftj_remap_map.csv      -> where each carried PDF's page lives (rows with status 'pdf source')
    Returns ({file key: {url, target_path}}, {file key: local path of a PDF that is not on the old site}).
    """
    carry, local = {}, {}
    dec_csv = config.prep_file("ftj_pdf_decisions.csv")
    remap_csv = config.prep_file("ftj_remap_map.csv")
    if os.path.exists(dec_csv):
        with open(dec_csv, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if (r.get("decision") or "").strip().lower().startswith("carry"):
                    carry[_pdf_key(r.get("file") or r.get("url"))] = {
                        "url": (r.get("url") or "").strip(), "target_path": _clean_path(r.get("target_path", "")),
                        "move_only": _is_file_target(r.get("target_path", ""))}
    for r in config.read_remap(remap_csv):
        if (r.get("status") or "").strip().lower() != "pdf source":
            continue
        old = (r.get("old_url") or "").strip().strip('"')
        key, tp = _pdf_key(old), _clean_path(r.get("new_path", ""))
        if re.match(r"^[A-Za-z]:[\\/]", old):                 # a PDF on this PC (e.g. the 2027 price sheets)
            if os.path.exists(old):
                local[key] = {"local_path": old, "target_path": tp, "title_hint": r.get("title", "")}
            else:
                log.warning(f"  Local PDF not found, skipped: {old}")
        elif key in carry and tp:
            carry[key]["target_path"] = tp                       # the remap's path wins
            carry[key]["move_only"] = _is_file_target(r.get("new_path", ""))
    return carry, local


# ══════════════════════════════════════════════════════════════════════════════
#  DOWNLOAD
# ══════════════════════════════════════════════════════════════════════════════

def pdf_slug(url: str) -> str:
    """Derive a filesystem-safe slug from a PDF URL."""
    url = url.replace("\\", "/")                       # a local Windows path
    filename = unquote(urlparse(url).path.split("/")[-1])
    name = re.sub(r"\.pdf$", "", filename, flags=re.IGNORECASE)
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "document"


def download_pdf(url: str, dest_path: str) -> bool:
    """Download a PDF file. Returns True on success."""
    try:
        resp = scrape_get(url)
        if resp and resp.status_code == 200:
            ct = resp.headers.get("content-type", "").lower()
            if "pdf" in ct or url.lower().endswith(".pdf"):
                with open(dest_path, "wb") as f:
                    f.write(resp.content)
                log.info(f"    ↓ {os.path.basename(dest_path)}  "
                         f"({len(resp.content) / 1024:.0f} KB)")
                return True
            else:
                log.warning(f"    Not a PDF (content-type: {ct}): {url}")
        else:
            status = resp.status_code if resp else "no response"
            log.warning(f"    Download failed ({status}): {url}")
    except Exception as e:
        log.warning(f"    Download error: {url} — {e}")
    return False


# ══════════════════════════════════════════════════════════════════════════════
#  EXTRACT TEXT + IMAGES
# ══════════════════════════════════════════════════════════════════════════════

def placed_rotation(page, xref: int) -> int:
    """Clockwise degrees (0/90/180/270) the PDF applies to an embedded image when it draws it on the page."""
    try:
        placed = page.get_image_rects(xref, transform=True)
        if not placed:
            return 0
        a, b, c, d = list(placed[0][1])[:4]
        if abs(b) > abs(a):
            turn = 90 if b > 0 else 270
        else:
            turn = 180 if a < 0 and d < 0 else 0
        return (turn + page.rotation) % 360
    except Exception:
        return 0


def rotate_clockwise(path: str, degrees: int) -> None:
    from PIL import Image
    op = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_90}[degrees]
    with Image.open(path) as im:
        turned = im.transpose(op)
    turned.save(path)


def extract_pdf(pdf_path: str, images_dir: str) -> dict:
    """Extract text and images from a PDF file.

    Returns dict with:
        text:          extracted body text
        page_count:    number of pages
        image_paths:   list of extracted image file paths
        method:        'pdfplumber' | 'ocr' | 'empty'
        ocr_used:      bool
    """
    result = {
        "text": "",
        "page_count": 0,
        "image_paths": [],
        "method": "empty",
        "ocr_used": False,
    }

    # ── Text extraction via pdfplumber ────────────────────────
    try:
        import pdfplumber
    except ImportError:
        log.error("  pdfplumber not installed. Run: pip install pdfplumber")
        return result

    try:
        with pdfplumber.open(pdf_path) as pdf:
            result["page_count"] = len(pdf.pages)

            if len(pdf.pages) > MAX_PDF_PAGES:
                log.warning(f"    {len(pdf.pages)} pages — exceeds limit of {MAX_PDF_PAGES}, skipping")
                result["method"] = "too_long"
                return result

            text_parts = []
            for i, page in enumerate(pdf.pages):
                try:
                    page_text = page.extract_text() or ""
                    text_parts.append(page_text)
                except Exception as e:
                    log.warning(f"    Page {i+1} text extraction failed: {e}")
                    text_parts.append("")

            result["text"] = "\n\n".join(text_parts).strip()
    except Exception as e:
        log.warning(f"    pdfplumber failed: {e}")

    # ── OCR fallback for scanned PDFs ─────────────────────────
    word_count = len(result["text"].split())
    if word_count < MIN_TEXT_WORDS:
        log.info(f"    Only {word_count} words extracted — trying OCR fallback")
        try:
            from pdf2image import convert_from_path
            import pytesseract

            images = convert_from_path(pdf_path, dpi=OCR_DPI,
                                       first_page=1,
                                       last_page=min(MAX_PDF_PAGES, result["page_count"] or 99))
            ocr_parts = []
            for i, img in enumerate(images):
                try:
                    ocr_text = pytesseract.image_to_string(img)
                    ocr_parts.append(ocr_text)
                except Exception as e:
                    log.warning(f"    OCR page {i+1} failed: {e}")

            ocr_text = "\n\n".join(ocr_parts).strip()
            if len(ocr_text.split()) > word_count:
                result["text"] = ocr_text
                result["ocr_used"] = True
                result["method"] = "ocr"
                log.info(f"    OCR recovered {len(ocr_text.split())} words")
            else:
                log.info(f"    OCR produced {len(ocr_text.split())} words (not better)")

        except ImportError:
            log.warning("    pytesseract/pdf2image not installed — OCR skipped")
        except Exception as e:
            log.warning(f"    OCR failed: {e}")

    if result["method"] == "empty" and len(result["text"].split()) >= MIN_TEXT_WORDS:
        result["method"] = "pdfplumber"

    # ── Image extraction via PyMuPDF ──────────────────────────
    try:
        import fitz  # PyMuPDF
    except ImportError:
        log.warning("    PyMuPDF (fitz) not installed — image extraction skipped")
        return result

    try:
        os.makedirs(images_dir, exist_ok=True)
        doc = fitz.open(pdf_path)
        image_count = 0

        for page_idx in range(min(len(doc), MAX_PDF_PAGES)):
            page = doc[page_idx]
            for img_info in page.get_images():
                if image_count >= MAX_IMAGES_PER_PDF:
                    break

                xref = img_info[0]
                try:
                    pix = fitz.Pixmap(doc, xref)

                    # Skip tiny images (icons, masks, spacers)
                    if pix.width < 80 or pix.height < 80:
                        continue

                    # Convert CMYK → RGB
                    if pix.n - pix.alpha > 3:
                        pix = fitz.Pixmap(fitz.csRGB, pix)

                    img_path = os.path.join(images_dir, f"img_{page_idx+1}_{xref}.png")
                    pix.save(img_path)
                    turn = placed_rotation(page, xref)         # a photo can be stored sideways and turned by the PDF page
                    if turn:
                        rotate_clockwise(img_path, turn)
                        log.info(f"    Image xref={xref} turned {turn} degrees to match how the page shows it")

                    # Skip if file is too small (likely decorative)
                    if os.path.getsize(img_path) < MIN_IMAGE_BYTES:
                        os.remove(img_path)
                        continue

                    result["image_paths"].append(img_path)
                    image_count += 1
                except Exception as e:
                    log.warning(f"    Image xref={xref} extraction failed: {e}")

        doc.close()
        if result["image_paths"]:
            log.info(f"    Extracted {len(result['image_paths'])} images")
    except Exception as e:
        log.warning(f"    Image extraction failed: {e}")

    return result


# ══════════════════════════════════════════════════════════════════════════════
#  UPLOAD TO WP MEDIA LIBRARY
# ══════════════════════════════════════════════════════════════════════════════

AUTH     = (config.NEW_WP_USERNAME, config.NEW_WP_APP_PASSWORD)
MEDIA_EP = f"{config.NEW_SITE_URL.rstrip('/')}/wp-json/wp/v2/media"


UPLOADS = os.path.join(config.DATA_DIR, "06d_pdf_uploads.json")      # file content hash -> media item already uploaded


def _file_hash(path: str) -> str:
    import hashlib
    with open(path, "rb") as f:
        return hashlib.sha1(f.read()).hexdigest()


def _registry() -> dict:
    try:
        with open(UPLOADS, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def remember_upload(path: str, item: dict) -> None:
    reg = _registry()
    reg[_file_hash(path)] = {"id": item["id"], "url": item["url"]}
    os.makedirs(config.DATA_DIR, exist_ok=True)
    with open(UPLOADS, "w", encoding="utf-8") as f:
        json.dump(reg, f, indent=1)


def already_uploaded(path: str, filename: str) -> dict | None:
    """The media item for this exact file, if the library has it: by content hash from earlier runs, else a same-named item of
    the same byte size (covers a lost registry). Never uploads a second copy."""
    hit = _registry().get(_file_hash(path))
    try:
        if hit and requests.get(f"{MEDIA_EP}/{hit['id']}", auth=AUTH, timeout=30).status_code == 200:
            return hit
        stem = os.path.splitext(filename)[0]
        found = requests.get(MEDIA_EP, params={"search": stem, "per_page": 50}, auth=AUTH, timeout=30).json()
        for m in found if isinstance(found, list) else []:
            if (os.path.basename(m.get("source_url", "")).lower() == filename.lower()
                    and m.get("media_details", {}).get("filesize") == os.path.getsize(path)):
                return {"id": m["id"], "url": m["source_url"]}
    except Exception as e:
        log.warning(f"    duplicate check failed for {filename}: {e}")
    return None


def upload_file(filepath: str, title: str = "", filename: str = "") -> dict | None:
    """Upload a file to the WP media library. Returns {id, url} or None."""
    import mimetypes
    filename = filename or os.path.basename(filepath)
    existing = already_uploaded(filepath, filename)
    if existing:
        log.info(f"    = {filename} already in the library  →  ID {existing['id']}")
        remember_upload(filepath, existing)
        return existing
    mime, _ = mimetypes.guess_type(filepath)
    mime = mime or "application/octet-stream"

    try:
        with open(filepath, "rb") as f:
            resp = requests.post(
                MEDIA_EP,
                files={"file": (filename, f, mime)},
                data={"title": title or filename},
                auth=AUTH,
                timeout=60,
            )
        resp.raise_for_status()
        data = resp.json()
        result = {
            "id":  data.get("id"),
            "url": data.get("source_url", ""),
        }
        log.info(f"    ↑ {filename}  →  ID {result['id']}")
        remember_upload(filepath, result)
        return result
    except requests.exceptions.HTTPError as e:
        log.error(f"    Upload failed: {e} — {getattr(resp, 'text', '')[:200]}")
    except Exception as e:
        log.error(f"    Upload error for {filename}: {e}")
    return None


# ══════════════════════════════════════════════════════════════════════════════
#  BUILD PROMPT + GENERATE PAGE
# ══════════════════════════════════════════════════════════════════════════════

def build_prompt(entry: dict, extracted: dict, image_entries: list[dict]) -> str:
    """Build the user prompt for Claude from extracted PDF content."""
    title = entry.get("title_hint", "Document")
    url   = entry.get("url", "")

    text = extracted["text"]
    words = text.split()
    if len(words) > MAX_TEXT_WORDS:
        text = " ".join(words[:MAX_TEXT_WORDS]) + " […]"

    lines = [
        f"ORIGINAL PDF URL:    {url}",
        f"SUGGESTED TITLE:     {title}",
        f"PAGES IN PDF:        {extracted['page_count']}",
        f"EXTRACTION METHOD:   {extracted['method']}",
        f"WORD COUNT:          {len(words)}",
    ]

    if extracted["ocr_used"]:
        lines.append("\nNOTE: This text was extracted via OCR and may contain artifacts — "
                      "clean up broken words and stray characters but preserve all facts.")

    if image_entries:
        lines.append(f"\nIMAGE URLS — include the most relevant as wp:image blocks:")
        for img in image_entries[:10]:
            img_id = img.get("id", "")
            img_url = img.get("url", "")
            if img_id:
                lines.append(f"  URL: {img_url}  ID: {img_id}" + (f'  ALT: "{img["alt"]}"' if img.get("alt") else ""))
            else:
                lines.append(f"  URL: {img_url}  (no ID — omit id attribute)")

    lines.append(f"\nEXTRACTED TEXT ({len(text.split())} words):\n{text}")
    lines.append("\nRemember: first line must be SLUG: your-slug-here, then the Gutenberg HTML.")
    return "\n".join(lines)


def source_text_for_edit(text: str) -> str:
    """PDF text comes with hard line wraps and end-of-line hyphens: join them so sentences read (and compare) as sentences."""
    text = re.sub(r"(\w)-[ \t]*\n[ \t]*([a-z])", r"\1\2", text)
    return "\n\n".join(re.sub(r"\s+", " ", para).strip() for para in re.split(r"\n\s*\n", text) if para.strip())


def side_quote(pdf_path: str) -> tuple[str, list]:
    """A pull quote set in the right-hand column (a box under the photo): (quote text, the pieces it came from)."""
    try:
        import pymupdf
        with pymupdf.open(pdf_path) as doc:
            for page in doc:
                side = [b for b in page.get_text("blocks")
                        if b[6] == 0 and b[4].strip() and b[0] > page.rect.width * 0.55]
                text = re.sub(r"(\w)-\s*\n\s*([a-z])", r"\1\2", "\n".join(b[4].strip() for b in side))
                text = re.sub(r"\s+", " ", text).strip()
                if text[:1] in ('"', "\u201c", "\u201d") and len(text.split()) >= 6:
                    return text, [tuple(round(v) for v in b[:4]) for b in side]     # by position: a body line can read the same
    except Exception as e:
        log.warning(f"    side quote check failed: {e}")
    return "", []


def quote_box(text: str) -> str:
    import html as _html
    return ('<!-- wp:ftj/sidebar-content {"position":"top"} -->\n<!-- wp:quote -->\n<blockquote class="wp-block-quote">'
            f'<!-- wp:paragraph -->\n<p>{_html.escape(text, quote=False)}</p>\n<!-- /wp:paragraph --></blockquote>\n'
            '<!-- /wp:quote -->\n<!-- /wp:ftj/sidebar-content -->')


def block_text(pdf_path: str, skip: list = ()) -> str:
    """Text read block by block (PyMuPDF), so a side column or pull quote stays in one piece instead of being interleaved line by
    line with the body. The letterhead footer (address | phone | website) is left out."""
    try:
        import pymupdf
        out = []
        with pymupdf.open(pdf_path) as doc:
            for page in doc:
                prev = None                      # box of the last single-line piece: some PDFs store every printed line separately
                for b in page.get_text("blocks"):
                    t = b[4].strip()
                    if b[6] != 0 or not t or tuple(round(v) for v in b[:4]) in skip or re.fullmatch(r"(?i)cont\.*", t) or ("5340" in t and "franketobeyjones.com" in t.lower()):
                        continue
                    one_line = "\n" not in t
                    h = b[3] - b[1]
                    # same column, directly underneath and not indented (an indent starts a new paragraph): same paragraph
                    if one_line and prev and -h < b[1] - prev[3] < h and -30 < b[0] - prev[0] < 5:
                        out[-1] += "\n" + t
                    else:
                        out.append(t)
                    prev = b[:4] if one_line else None
        return "\n\n".join(out)
    except Exception as e:
        log.warning(f"    block text extraction failed, using the plain extraction: {e}")
        return ""


def upload_used_images(content: str, paths: list, slug: str, title: str) -> tuple[str, list]:
    """Upload the extracted pictures the page shows (and only those), then point the page at the library copies."""
    used = []
    for path in paths:
        if path not in content:
            continue
        nth = len(used) + 1
        item = upload_file(path, f"{title} — photo", filename=f"{slug}-photo{'' if nth == 1 else '-' + str(nth)}{Path(path).suffix}")
        if not item:
            continue
        used.append(item)
        block = re.search(r"<!-- wp:image\b(?:(?!<!-- /wp:image -->).)*?" + re.escape(path) + r".*?<!-- /wp:image -->", content, re.S)
        if block:
            old = block.group(0)
            new = re.sub(r"<!-- wp:image(?: \{[^}]*\})? -->",
                         '<!-- wp:image {"id":%d,"sizeSlug":"large","linkDestination":"none"} -->' % item["id"], old, count=1)
            new = re.sub(r' class="wp-image-\d*"', "", new).replace(path, item["url"])
            new = re.sub(r"(<img [^>]*?)\s*/>", lambda m: m.group(1) + ' class="wp-image-%d"/>' % item["id"], new, count=1)
            content = content.replace(old, new)
        content = content.replace(path, item["url"])
    return content, used


def clean_title(title: str) -> str:
    """A page title from a PDF file name, without the file-name leftovers."""
    t = re.sub(r"\s+(for\s+website|website)$", "", title.strip(), flags=re.I)
    t = re.sub(r"\s+\d$", "", t)
    t = re.sub(r"\bNot For Profit\b", "Not-For-Profit", t, flags=re.I)
    t = re.sub(r"(?<=\s)(And|Of|For|With|The|In|To)(?=\s)", lambda m: m.group(1).lower(), t)
    return t


def drop_title_block(content: str, title: str) -> str:
    """The theme prints the page title above the content, so a heading or paragraph that only repeats it is removed."""
    import html as _html
    norm = lambda t: re.sub(r"[^a-z0-9]+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", t)).lower()).strip()
    pat = r"<!-- wp:(heading|paragraph)\b[^>]*-->\s*<(h[1-6]|p)\b[^>]*>(.*?)</\2>\s*<!-- /wp:\1 -->\s*"
    return re.sub(pat, lambda m: "" if norm(m.group(3)) == norm(title) else m.group(0), content, flags=re.S)


def drop_logo_images(paths: list) -> list:
    """The letterhead logo is in most of these PDFs; it is not page content (config.PDF_LOGO_SIZES)."""
    from PIL import Image
    out = []
    for p in paths:
        try:
            with Image.open(p) as im:
                if im.size in getattr(config, "PDF_LOGO_SIZES", []):
                    continue
        except Exception:
            pass
        out.append(p)
    return out


def append_download_block(content: str, pdf_entry: dict) -> str:
    """Append a wp:file download block at the end of the generated content."""
    pdf_id  = pdf_entry.get("id", 0)
    pdf_url = pdf_entry.get("url", "")
    title   = pdf_entry.get("title", "this document")

    if pdf_id and pdf_url:
        block = (
            f'\n\n<!-- wp:file {{"id":{pdf_id},"href":"{pdf_url}","displayPreview":false}} -->\n'
            f'<div class="wp-block-file">'
            f'<a href="{pdf_url}">Download the original PDF: {title}</a>'
            f'</div>\n'
            f'<!-- /wp:file -->'
        )
    elif pdf_url:
        block = (
            f'\n\n<!-- wp:file {{"href":"{pdf_url}","displayPreview":false}} -->\n'
            f'<div class="wp-block-file">'
            f'<a href="{pdf_url}">Download the original PDF: {title}</a>'
            f'</div>\n'
            f'<!-- /wp:file -->'
        )
    else:
        return content   # no PDF uploaded, skip the block

    return content + block


# ══════════════════════════════════════════════════════════════════════════════
#  POST TO WP
# ══════════════════════════════════════════════════════════════════════════════

def fetch_media(media_id: int) -> dict:
    """An existing media-library image: {id, url, alt}."""
    try:
        r = requests.get(f"{MEDIA_EP}/{media_id}", auth=AUTH, params={"_fields": "id,source_url,alt_text"}, timeout=30)
        r.raise_for_status()
        j = r.json()
        return {"id": j["id"], "url": j["source_url"], "alt": j.get("alt_text", "")}
    except Exception as e:
        log.warning(f"    Could not read media {media_id}: {e}")
        return {}


def done_key(entry: dict) -> str:
    """Name of the result file: the page slug from the prep-phase target path, else the PDF's own slug."""
    tp = (entry.get("target_path") or "").strip("/")
    return tp.split("/")[-1] if tp else pdf_slug(entry["url"])


def post_page(title: str, slug: str, content: str, parent_id: int = 0, existing_id: int = 0) -> int | None:
    """POST a page to WordPress. Returns post_id or None."""
    ok, reason = validate_content(content)
    if not ok:
        log.error(f"    Refusing to post — {reason}")
        return None

    endpoint = f"{config.NEW_SITE_URL.rstrip('/')}/wp-json/wp/v2/pages" + (f"/{existing_id}" if existing_id else "")
    payload = {
        "title":   title,
        "content": content,
        "status":  config.PHASE2_POST_STATUS,
        "slug":    slug,
    }
    if parent_id:
        payload["parent"] = parent_id

    try:
        resp = requests.post(endpoint, json=payload, auth=AUTH, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        post_id = data.get("id")
        link = data.get("link", f"/{slug}")
        log.info(f"    → Posted /{slug}  (ID {post_id})  {link}")
        return post_id
    except requests.exceptions.HTTPError as e:
        log.error(f"    WP POST failed: {e} — {getattr(resp, 'text', '')[:300]}")
    except Exception as e:
        log.error(f"    WP POST error: {e}")
    return None


# ══════════════════════════════════════════════════════════════════════════════
#  SAVE / LOAD RESULTS
# ══════════════════════════════════════════════════════════════════════════════

def result_path(slug: str) -> str:
    return os.path.join(PAGES_DIR, slug + ".json")


def save_result(result: dict) -> str:
    os.makedirs(PAGES_DIR, exist_ok=True)
    path = result_path(result["slug"])
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    return path


# ══════════════════════════════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════════════════════════════

def _rewrite_mod():
    import importlib
    return importlib.import_module("6_rewrite_pages")


def main():
    ap = argparse.ArgumentParser(description="Phase 2: Convert PDFs to searchable WP pages")
    ap.add_argument("--post",          action="store_true",
                     help="Upload media + POST pages to WP (default: dry-run)")
    ap.add_argument("--limit",         type=int, default=config.PHASE2_LIMIT,
                     help="Max PDFs to process this run (0 = no limit)")
    ap.add_argument("--force",         action="store_true",
                     help="Reprocess PDFs that already have a result JSON")
    ap.add_argument("--url",           type=str, default=None,
                     help="Process a single PDF by URL path")
    ap.add_argument("--skip-upload",   action="store_true",
                     help="Generate pages but don't upload media to WP")
    ap.add_argument("--target-prefix", type=str, default=None,
                     help="Only PDFs whose page path starts with this, e.g. /pricing")
    ap.add_argument("--local",         action="store_true",
                     help="Also build pages from the local 2027 price-sheet PDFs (normally 6f_price_pages.py does these, with no AI)")
    ap.add_argument("--all",           action="store_true",
                     help="Ignore the PDF decisions file and process every linked PDF")
    ap.add_argument("--collect-only",  action="store_true",
                     help="Just discover PDF URLs and write inventory — process nothing")
    args = ap.parse_args()

    dry_run = not args.post

    log.info("=" * 65)
    log.info("6d_pdf_pages — Convert linked PDFs to searchable WordPress pages")
    log.info("=" * 65)
    log.info(f"  New site:  {config.NEW_SITE_URL}")
    log.info(f"  Dry run:   {dry_run}")
    log.info(f"  Limit:     {args.limit or 'none'}")

    # ── Collect PDF URLs ──────────────────────────────────────
    log.info("\nScanning content inventory for PDF links …")
    pdf_entries = collect_pdf_urls()

    # Keep only the PDFs the prep phase decided to carry over, and add the local price sheets
    if not args.all:
        carry, local = load_decisions()
        if carry or local:
            kept = []
            for e in pdf_entries:
                d = carry.get(_pdf_key(e["url"]))
                if d:
                    e["target_path"] = d["target_path"]
                    e["move_only"] = d.get("move_only", False)
                    kept.append(e)
            log.info(f"  Decisions: {len(carry)} carry-over, {len(local)} local PDFs; "
                     f"{len(pdf_entries) - len(kept)} linked PDFs dropped, "
                     f"{len(carry) - len(kept)} carry-over PDFs not linked from any page")
            for key, d in (local.items() if args.local else []):
                title = re.sub(r"[-_]+", " ", Path(d["local_path"]).stem).strip().title()
                kept.append({"url": d["local_path"], "local_path": d["local_path"], "found_on": [],
                             "title_hint": title, "filename": Path(d["local_path"]).name,
                             "target_path": d["target_path"]})
            pdf_entries = kept
        else:
            log.warning("  No PDF decisions file found: processing every linked PDF (use --all to silence this)")

    if args.target_prefix:
        pre = "/" + args.target_prefix.strip("/")
        pdf_entries = [e for e in pdf_entries if (e.get("target_path") or "").startswith(pre)]
        log.info(f"  --target-prefix {pre}: {len(pdf_entries)} PDFs")

    # Save inventory
    os.makedirs(config.DATA_DIR, exist_ok=True)
    with open(INVENTORY, "w", encoding="utf-8") as f:
        json.dump(pdf_entries, f, indent=2, ensure_ascii=False)
    log.info(f"  Inventory → {INVENTORY}")

    if args.collect_only:
        log.info("\n  --collect-only: stopping after inventory.")
        log.info(f"  {len(pdf_entries)} PDFs found. Review {INVENTORY} then rerun without --collect-only.")
        sys.exit(0)

    if not pdf_entries:
        log.info("  No PDF links found in content inventory.")
        sys.exit(0)

    # ── Filter ────────────────────────────────────────────────
    todo = pdf_entries

    if args.url:
        target = args.url.rstrip("/")
        todo = [e for e in todo if urlparse(e["url"]).path.rstrip("/") == target
                or e["url"].rstrip("/") == target]
        if not todo:
            log.error(f"No PDF found matching '{args.url}'")
            sys.exit(1)

    # Skip already-done unless --force
    os.makedirs(PAGES_DIR, exist_ok=True)
    if not args.force:
        before = len(todo)
        def done(e):
            # when posting, "done" means the page is built on the site; a saved result that was never posted is not
            path = wp_paths.planned_for(e.get("url", ""), e.get("target_path", "")) if args.post else ""
            if path and not e.get("move_only"):
                hit = wp_paths.find(path)
                return bool(hit) and not wp_paths.is_stub(hit)
            return os.path.exists(result_path(done_key(e)))

        todo = [e for e in todo if not done(e)]
        skipped = before - len(todo)
        if skipped:
            log.info(f"  Skipping {skipped} already-processed PDFs (--force to redo)")

    if args.limit and args.limit > 0:
        # upload-only files make no page and leave no record, so they are repeated every run: not counted in the limit
        todo = [e for e in todo if e.get("move_only")] + [e for e in todo if not e.get("move_only")][:args.limit]

    if not todo:
        log.info("Nothing to process.")
        sys.exit(0)

    log.info(f"\nProcessing {len(todo)} PDFs …\n")
    os.makedirs(PDF_DIR, exist_ok=True)

    # ── Load media map (for updating with new uploads) ────────
    media_map = {}
    if os.path.exists(MEDIA_MAP):
        with open(MEDIA_MAP, encoding="utf-8") as f:
            media_map = json.load(f)

    # ── Load page-count log (accumulates across runs) ──────────
    page_counts = {}
    if os.path.exists(PAGE_COUNTS):
        with open(PAGE_COUNTS, encoding="utf-8") as f:
            page_counts = json.load(f)

    ok = posted = failed = skipped_extract = 0

    for entry in tqdm(todo, desc="PDFs", unit="pdf"):
        url   = entry["url"]
        slug  = pdf_slug(url)
        title = clean_title(entry.get("title_hint", slug.replace("-", " ").title()))

        log.info(f"\n{'─'*55}")
        log.info(f"  {title}")
        log.info(f"  {url}")

        # 1. Download
        local_pdf = os.path.join(PDF_DIR, slug + ".pdf")
        if entry.get("local_path") and not os.path.exists(local_pdf):
            shutil.copy(entry["local_path"], local_pdf)
        if not os.path.exists(local_pdf):
            if not download_pdf(url, local_pdf):
                failed += 1
                continue
        else:
            log.info(f"    Already downloaded: {local_pdf}")

        if entry.get("move_only"):                       # planned path ends in .pdf: a download, not a page
            if move_pdf_file(entry, local_pdf, dry_run or args.skip_upload):
                ok += 1
            else:
                failed += 1
            continue

        # 2. Extract text + images
        images_dir = os.path.join(PDF_DIR, slug)
        extracted = extract_pdf(local_pdf, images_dir)

        extracted["image_paths"] = drop_logo_images(extracted.get("image_paths") or [])
        # Pages are edited, not rewritten (config.PAGE_MODE): the price sheets have their own builder (6f_price_pages.py)
        edit_mode = getattr(config, "PAGE_MODE", "edit") == "edit" and not entry.get("local_path")
        quote = ""
        if edit_mode:
            quote, quote_pieces = side_quote(local_pdf)
            blocks = block_text(local_pdf, quote_pieces) if extracted["method"] == "pdfplumber" else ""
            extracted["text"] = source_text_for_edit(blocks or extracted["text"])

        if extracted["page_count"]:
            log.info(f"    {extracted['page_count']} pages")
        page_counts[slug] = {
            "url":         url,
            "title":       title,
            "page_count":  extracted["page_count"],
            "method":      extracted["method"],
        }

        if extracted["method"] in ("empty", "too_long"):
            log.warning(f"    No usable text extracted — skipping")
            skipped_extract += 1
            continue

        log.info(f"    {len(extracted['text'].split())} words via {extracted['method']}, "
                 f"{len(extracted['image_paths'])} images")

        # 3. Upload PDF + images to WP media library
        pdf_media = {}     # {id, url} for the PDF itself
        image_entries = [] # [{id, url}, ...] for extracted images

        # Price sheets (local PDFs) are replaced by their page: no PDF upload and no download link.
        # A page can name an existing library photo (config.PDF_PAGE_IMAGES) instead of the PDF's own images,
        # which for a scanned sheet is just a snapshot of the whole page.
        upload_pdf = not entry.get("local_path") or getattr(config, "PDF_UPLOAD_LOCAL", False)
        hero_id = getattr(config, "PDF_PAGE_IMAGES", {}).get(entry.get("target_path", ""))
        use_extracted = not entry.get("local_path") or getattr(config, "PDF_EXTRACT_IMAGES_LOCAL", False)
        if hero_id:
            hero = fetch_media(hero_id)
            if hero:
                image_entries.append(hero)
        if not dry_run and not args.skip_upload:
            # Upload the PDF
            if upload_pdf:
                pdf_media = upload_file(local_pdf, title) or {}
                if pdf_media:
                    media_map[url] = pdf_media
                    time.sleep(0.2)

            # Upload extracted images
            for img_path in (extracted["image_paths"] if use_extracted and not hero_id and not edit_mode else []):
                img_name = Path(img_path).stem.replace("_", " ").title()
                nth = len(image_entries) + 1                       # a readable file name instead of img_1_22.png
                img_result = upload_file(img_path, f"{title} — photo",
                                         filename=f"{slug}-photo{'' if nth == 1 else '-' + str(nth)}{Path(img_path).suffix}")
                if img_result:
                    image_entries.append(img_result)
                    time.sleep(0.2)
        if extracted["image_paths"] and use_extracted and not hero_id and (dry_run or args.skip_upload or edit_mode):
            # local paths as placeholders (edit mode uploads afterwards, only what the page uses)
            for img_path in extracted["image_paths"]:
                image_entries.append({"id": "", "url": img_path})

        # 4. Generate page via Claude
        prompt = build_prompt(entry, extracted, image_entries)
        log.info(f"  Calling {active_model_label()} …")
        if edit_mode:
            system = _rewrite_mod().build_system_prompt()
            rewritten, suggested_slug = call_anthropic(system, prompt, temperature=0.1,
                                                       max_tokens=getattr(config, "PAGE_MAX_TOKENS", 8192))
        else:
            rewritten, suggested_slug = call_anthropic(SYSTEM_PROMPT, prompt)

        if not rewritten:
            log.error("  ✗ API returned nothing — skipping")
            failed += 1
            continue

        held, fidelity = False, {}
        if edit_mode:                     # same gate as the pages: put the source's words back, drop invented sentences
            import page_fidelity
            broken = page_fidelity.balance_problems(rewritten)
            rewritten, result_r, held, info = page_fidelity.enforce(
                system, prompt, rewritten, extracted["text"],
                lambda s_, p_: call_anthropic(s_, p_, temperature=0.1, max_tokens=getattr(config, "PAGE_MAX_TOKENS", 8192)),
                retries=getattr(config, "PAGE_EDIT_RETRIES", 0), log=log)
            held = held or bool(broken)
            fidelity = {k: v for k, v in result_r.items() if k != "detail"}
            (log.warning if held else log.info)(f"  fidelity {page_fidelity.summary_line(result_r)}" + ("   -> HELD (will not be posted)" if held else ""))

        rewritten = re.sub(r"<!-- wp:quote[^>]*-->\s*<blockquote[^>]*>\s*</blockquote>\s*<!-- /wp:quote -->\s*", "", rewritten)

        rewritten = drop_title_block(rewritten, title)
        if edit_mode and not dry_run and not args.skip_upload and not held:
            rewritten, used = upload_used_images(rewritten, extracted["image_paths"], slug, title)
            image_entries = used
        if quote:
            rewritten = quote_box(quote) + "\n\n" + rewritten

        # Resolve slug
        final_slug = suggested_slug or slug
        final_slug = re.sub(r"^blog-", "", final_slug.strip("/"))
        target_path = entry.get("target_path", "")
        if target_path:                       # the prep phase fixed where this page lives
            final_slug = target_path.strip("/").split("/")[-1]
        prev_id = 0                           # --force on a page already posted: update it, do not create a second one
        try:
            with open(result_path(final_slug), encoding="utf-8") as pf:
                prev_id = int(json.load(pf).get("post_id") or 0)
        except Exception:
            pass

        # Append download block
        if hero_id and image_entries:         # the chosen photo always opens the page (the AI places it differently each run)
            hero = image_entries[0]
            blk = re.search(r'<!-- wp:image \{[^}]*"id":%s[^}]*\} -->.*?<!-- /wp:image -->\s*' % hero_id, rewritten, re.S)
            if blk:
                block, rewritten = blk.group(0).strip(), (rewritten[:blk.start()] + rewritten[blk.end():]).strip()
            else:
                alt = (hero.get("alt") or "").replace('"', "&quot;")
                block = (f'<!-- wp:image {{"id":{hero_id},"sizeSlug":"large","linkDestination":"none"}} -->\n'
                         f'<figure class="wp-block-image size-large"><img src="{hero["url"]}" alt="{alt}" class="wp-image-{hero_id}"/></figure>\n'
                         f'<!-- /wp:image -->')
            rewritten = block + "\n\n" + rewritten
        if upload_pdf:
            rewritten = append_download_block(rewritten, {
                "id":    pdf_media.get("id", 0),
                "url":   pdf_media.get("url", url),
                "title": title,
            })

        log.info(f"  → /{final_slug}  ({len(rewritten.split())} words)")

        # 5. Build result record
        result = {
            "slug":              final_slug,
            "target_path":       target_path,
            "title":             title,
            "source_pdf_url":    url,
            "found_on":          entry.get("found_on", []),
            "rewritten_content": rewritten,
            "page_count":        extracted["page_count"],
            "extraction_method": extracted["method"],
            "ocr_used":          extracted["ocr_used"],
            "word_count_in":     len(extracted["text"].split()),
            "word_count_out":    len(rewritten.split()),
            "images_extracted":  len(extracted["image_paths"]),
            "images_uploaded":   len([e for e in image_entries if e.get("id")]),
            "hero_image_id":     hero_id,
            "fidelity":          fidelity,
            "held":              held,
            "pdf_wp_id":         pdf_media.get("id"),
            "pdf_wp_url":        pdf_media.get("url", ""),
            "post_id":           None,
            "posted_at":         None,
            "model":             active_llm()[1],
            "provider":            active_llm()[0],
            "timestamp":         datetime.utcnow().isoformat() + "Z",
        }

        saved = save_result(result)
        log.info(f"  Saved → {saved}")
        ok += 1

        # 6. POST to WP
        if not dry_run and not held:
            parent_id = 0
            if target_path:
                try:
                    parent_id = _rewrite_mod().ensure_parent_chain("", False, target_path)
                except Exception as e:
                    log.warning(f"    Could not build the parent pages for {target_path}: {e}")
            there = None
            if target_path and not prev_id:                  # fill the STUB at the planned address
                there = wp_paths.find(target_path)
                if there and (wp_paths.is_stub(there) or args.force):
                    prev_id, there = there["id"], None
            if there:
                log.warning(f"    NOT posted: {target_path} already has a built page (ID {there['id']}); use --force")
                post_id = None
            else:
                post_id = post_page(title, final_slug, rewritten, parent_id, prev_id)
            if post_id:
                result["post_id"]   = post_id
                result["posted_at"] = datetime.utcnow().isoformat() + "Z"
                save_result(result)
                posted += 1

        time.sleep(0.5)   # rate limit

    # ── Save updated media map ────────────────────────────────
    if media_map and not dry_run and not args.skip_upload:
        with open(MEDIA_MAP, "w", encoding="utf-8") as f:
            json.dump(media_map, f, indent=2, ensure_ascii=False)
        log.info(f"\n  Media map updated → {MEDIA_MAP}")

    # ── Save page-count log ─────────────────────────────────────
    with open(PAGE_COUNTS, "w", encoding="utf-8") as f:
        json.dump(page_counts, f, indent=2, ensure_ascii=False)

    total_pdfs_counted = len(page_counts)
    total_pages = sum(v["page_count"] for v in page_counts.values())

    # ── Summary ───────────────────────────────────────────────
    log.info(f"\n{'='*65}")
    log.info("PDF page generation complete")
    log.info(f"  Generated:  {ok}")
    log.info(f"  Skipped:    {skipped_extract}  (no extractable text)")
    log.info(f"  Failed:     {failed}")
    if not dry_run:
        log.info(f"  Posted:     {posted}")
    log.info(f"\n  PDFs with page counts:  {total_pdfs_counted}")
    log.info(f"  Total pages:            {total_pages}")
    log.info(f"  Page counts → {PAGE_COUNTS}")
    if dry_run:
        log.info(f"\n  Dry-run — nothing posted or uploaded.")
        log.info(f"  Review {PAGES_DIR}/ then rerun with --post.")
    log.info("=" * 65)


if __name__ == "__main__":
    main()
