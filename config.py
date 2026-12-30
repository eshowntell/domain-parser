# ─────────────────────────────────────────────────────────────
#  config.py  —  FTJ Site Audit + Migration configuration
#  Edit these values before running any script.
# ─────────────────────────────────────────────────────────────

import os

# Project root — every path below hangs off this, so the toolkit works
# from whatever drive/folder it lives in (F:\domain-parser, a local copy,
# a laptop, etc.) with no edits. Anchored to THIS file, not the CWD.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Load secrets from a git-ignored .env file beside this config (if present).
# python-dotenv is optional — if it isn't installed, we fall back to whatever
# is already in the real environment. Secrets themselves live in .env, never here.
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(BASE_DIR, ".env"))
except ImportError:
    pass


# ═════════════════════════════════════════════════════════════
#  TARGET SITES  —  the knobs you change most. Edit here.
# ═════════════════════════════════════════════════════════════
# Live / source site being audited + migrated FROM (no trailing slash):
SITE_URL          = "http://alpha.local"      # Local copy of the old site (same paths/slugs as www.franketobeyjones.com; http because Python does not trust the local https cert)

# Where Phase-2 rewrites FETCH source pages from. Options:
#   SITE_URL                  <- same source site
#   "http://legacyftj.local"  <- WP Local reference copy (fast, no rate limits)
PHASE2_SOURCE_URL = "http://alpha.local"

# New build site, migrated TO. Phase-2/3 scripts POST/PATCH here.
#   "http://ftj2027.local"    <- WP Local build (new theme; replaced ftj4.local 2026-12-15)
#   production domain         <- at go-live
# NOTE: the application password in .env belongs to ONE site; make a new one on ftj2027.local.
NEW_SITE_URL      = "http://ftj2027.local"

# Production domain baked into JSON-LD schema (NOT the .local build):
SCHEMA_BASE_URL   = "https://www.franketobeyjones.com"

# Public domains, used ONLY to decide whether a redirect is needed when a page's path is unchanged:
#   same domain  + same path -> no redirect (it would loop)
#   different domain         -> every page needs a redirect, even with the same path
#   NEW blank (undecided)    -> treated as "different": the map keeps every row, so nothing is lost
# Set NEW_SITE_PUBLIC_URL (here or in .env) once the go-live domain is decided, e.g. "https://www.ftj.org".
OLD_SITE_PUBLIC_URL = os.getenv("OLD_SITE_PUBLIC_URL", "https://www.franketobeyjones.com")
NEW_SITE_PUBLIC_URL = os.getenv("NEW_SITE_PUBLIC_URL", "")
# ═════════════════════════════════════════════════════════════


# ── Credentials — source / live site ─────────────────────────
# Generate in: WP Admin → Users → Your Profile → Application Passwords
# The password displays with spaces (e.g. "AbCd EfGh IjKl ...") — paste as-is.
# NOTE: Phase 1 (crawl/extract) works without these for public content.
#       Fill them in before running Phase 2.
WP_USERNAME     = "your_admin_username"
WP_APP_PASSWORD = os.environ.get("WP_APP_PASSWORD", "")

# Whether READS of the source site (1_crawl / 2_extract, via utils.api_get) send
# the credentials above. Set in .env:  WP_USE_AUTH=off | auto | on
#   off  - never send credentials (public content only). Safest default for audits.
#   auto - send them if WP_APP_PASSWORD is set; if the site rejects them (401/403),
#          log it once and carry on without credentials for the rest of the run.
#   on   - always send them; a rejection is a hard failure (no fallback).
# Does NOT affect NEW_WP_* (uploads to the new build site) or OLD_WP_*.
WP_USE_AUTH = os.environ.get("WP_USE_AUTH", "auto").strip().lower()

# ── Input files that live OUTSIDE the repo (set the paths in .env; blank = skipped) ──
GA4_LIFETIME_CSV         = os.environ.get("GA4_LIFETIME_CSV", "")          # GA4 "Page path and screen class" export; used by 3_ga4_merge when no flags are given
PAGES_ERRORS_CSV         = os.environ.get("PAGES_ERRORS_CSV", "")          # pages-with-known-errors list: page, grade (green/orange/red), "x" = not to transfer
KNOWN_PHONE_NUMBERS_FILE = os.environ.get("KNOWN_PHONE_NUMBERS_FILE", "")  # known_phone_numbers.xlsx/.csv: tracked number, default/rule, dni pool, name
GA4_YEAR_CSV            = os.environ.get("GA4_YEAR_CSV", "")              # same GA4 report for ~12 months: separates "stopped for good" from "quiet lately / seasonal"
GA4_RECENT_CSV          = os.environ.get("GA4_RECENT_CSV", "")            # same GA4 report for a recent window (e.g. the last 2 months): is the traffic still coming?
AI_ERRORS_HTML           = os.environ.get("AI_ERRORS_HTML", "")            # error-prone-urls.html: AI answer-accuracy report (pages behind errors) - see 2e_ai_errors.py

# ── Suggested keeper decisions (5_report.py: "Suggested" column). A suggestion only; you decide. ──
# Order of precedence: Cut > Keep > Review.   Cut = matches a pattern below, or marked "x" in PAGES_ERRORS_CSV.
# Keep = more than SUGGEST_KEEP_MIN_VIEWS lifetime pageviews.  Review = flagged for money (a price mention)
# or an unknown phone number (see 2d_phone_scan.py).
SUGGEST_KEEP_MIN_VIEWS = 100

# ── GA4 merge: credit views from OLD URLs to the page they now redirect to (3_ga4_merge.py) ──
# History for a moved page sits under its old path in GA4. The merge asks the source site where each
# unmatched GA4 path with at least this many views redirects, and adds those views to the current page.
GA4_OLD_URL_MIN_VIEWS = 10

# ── Page grade (5_report.py page_score): Migrate / Improve / Review / Archive, on a 0-100 score built from
# views, sessions, time on site, content depth (words) and images. Minimum scores for each label: ──
# ── Is the traffic still coming? (5_report.py "Traffic now"; needs GA4_RECENT_CSV) ──
# The recent window's daily rate is compared with the page's own historic daily rate (lifetime views over the
# days the page has existed, capped at the export's length).
#   No traffic  tiny lifetime total and none recently          New        created inside the recent window
#   Stopped     lifetime >= TREND_STOPPED_MIN_LIFETIME and <= TREND_STOPPED_MAX_RECENT recent views
#   Fading      recent rate < TREND_FADING_PCT % of historic   Declining  < TREND_DECLINING_PCT % of historic
#   Active      >= TREND_ACTIVE_MIN_PER_DAY views a day        Trickle    some traffic, under that rate
TREND_NONE_MAX_LIFETIME   = 10
TREND_SMALL_LIFETIME      = 30      # below this the history is too thin to compare rates: Trickle / No traffic only
TREND_STOPPED_MIN_LIFETIME = 50
TREND_STOPPED_MAX_RECENT  = 2       # views in the recent window at or below this = "nothing lately"
TREND_STOPPED_MAX_YEAR    = 5       # with a 12-month export: at or below this many views in the year = Stopped for good;
                                    # more than this but ~nothing lately = Quiet (seasonal / just ended). Without a
                                    # 12-month export, "nothing lately" alone is called Stopped.
TREND_FADING_PCT          = 25
TREND_DECLINING_PCT       = 60
TREND_ACTIVE_MIN_PER_DAY  = 1.0
SUGGEST_REDIRECT_MIN_LIFETIME = 100   # Stopped pages with at least this many lifetime views are suggested "Redirect"
GA4_RECENT_OLD_URL_MIN_VIEWS  = 3   # also used for the 12-month window

GRADE_MIGRATE_MIN = 70
GRADE_IMPROVE_MIN = 50
GRADE_REVIEW_MIN  = 30      # below this = Archive
GA4_OLD_URL_WORKERS   = 8
SUGGEST_CUT_PATTERNS   = [r"featured.*apartment", r"apartments?.*of.*the.*month", r"featured-june-apartments"]  # regex, matched on URL + title

# ── Credentials — Phase-2 source (local reference copy, if used) ──
OLD_WP_USERNAME     = "Erik"
OLD_WP_APP_PASSWORD = os.environ.get("OLD_WP_APP_PASSWORD", "")

# ── Credentials — new build site (NEW_SITE_URL, set above) ────
NEW_WP_USERNAME     = "erik"
NEW_WP_APP_PASSWORD = os.environ.get("NEW_WP_APP_PASSWORD", "")

# ── Anthropic API (used only when a task routes to "anthropic") ─
ANTHROPIC_API_KEY     = os.environ.get("ANTHROPIC_API_KEY", "")
ANTHROPIC_MODEL       = "claude-sonnet-4-6"

# ── Shared LLM generation settings (apply to EVERY provider) ───
LLM_MAX_TOKENS      = 4096
LLM_TEMPERATURE     = 0.3   # 0.3 = focused/consistent; 0.5 = more varied phrasing
PHASE2_API_TIMEOUT  = 120   # seconds — long pages can be slow

# ── LLM provider routing ──────────────────────────────────────
# Per-task provider. Values: "anthropic" | "deepseek" | "mistral" | "ollama".
# Currently on DeepSeek (Anthropic account is out of credits). Switch any task
# by changing its value; add the matching key to .env.
LLM_TASKS = {
    "rewrite":  "deepseek",    # page/blog/PDF content generation
    "enhance":  "deepseek",    # AI page intros
    "slug":     "deepseek",    # short slug generation
    "classify": "deepseek",    # one-label cluster classification
}
# Local Ollama (only used when a task above is set to "ollama"):
OLLAMA_URL   = os.environ.get("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "llama3.1")

# OpenAI-compatible cloud providers (Mistral, DeepSeek) — used when an LLM_TASKS
# entry routes to "mistral" or "deepseek". Keys live in .env; both speak the
# OpenAI chat-completions format, so one adapter in rewrite_utils covers them.
MISTRAL_API_KEY  = os.environ.get("MISTRAL_API_KEY", "")
DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "")
OPENAI_PROVIDERS = {
    "mistral":  {"url": "https://api.mistral.ai/v1/chat/completions",
                 "key": MISTRAL_API_KEY,  "model": "mistral-large-latest"},
    "deepseek": {"url": "https://api.deepseek.com/chat/completions",
                 "key": DEEPSEEK_API_KEY, "model": "deepseek-chat"},
}

# ── HTTP behaviour ────────────────────────────────────────────
REQUEST_DELAY   = 0.5   # seconds between requests (be polite to the server)
REQUEST_TIMEOUT = 30    # seconds before giving up
MAX_RETRIES     = 3

# ── Paths — all anchored to BASE_DIR so they follow the drive ─
DATA_DIR   = os.path.join(BASE_DIR, "data")     # intermediate JSON/CSV files land here
OUTPUT_DIR = os.path.join(BASE_DIR, "output")   # final Excel + HTML reports land here

# ── Similarity threshold (script 4) ───────────────────────────
SIMILARITY_THRESHOLD = 0.70   # pages scoring above this are flagged as similar

# ── GA4 CSV column name hints (script 3) ──────────────────────
# If auto-detection fails, set these to the exact column names in your export.
GA4_PATH_COLUMN      = None   # e.g. "Page path"  — None = auto-detect
GA4_SESSIONS_COLUMN  = None   # e.g. "Sessions"   — None = auto-detect
GA4_PAGEVIEWS_COLUMN = None   # e.g. "Views"      — None = auto-detect


# ─────────────────────────────────────────────────────────────
#  PHASE 2 — Content rewriting + new site build
#  (TARGET SITES + credentials for these live at the top.)
# ─────────────────────────────────────────────────────────────

# ── Phase 2 paths ─────────────────────────────────────────────
PHASE2_REWRITE_DIR = os.path.join(DATA_DIR, "06_rewrite")   # one JSON per rewritten page
# Dashboard exports (ftj_keeper_list.csv, ftj_remap_map.csv, ftj_money_plan.csv, ftj_text_edits.csv,
# ftj_pdf_decisions.csv, ftj_decisions.csv). A copy in the project root wins; otherwise the prep folder is used.
PREP_DIR = os.path.join(BASE_DIR, "prep-phase-data-output")


def prep_file(name: str) -> str:
    root = os.path.join(BASE_DIR, name)
    if os.path.exists(root):
        return root
    alt = os.path.join(PREP_DIR, name)
    return alt if os.path.exists(alt) else root


REMAP_HEADER = ["old_url", "old_path", "new_path", "status", "title", "note"]


def read_remap(path: str) -> list:
    """Rows of ftj_remap_map.csv as dicts. Copes with a header line that got lost or sorted down into the data."""
    import csv
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = [r for r in csv.reader(f) if any(c.strip() for c in r)]
    rows = [r for r in rows if r[0].strip().lower() != "old_url"]
    return [dict(zip(REMAP_HEADER, r + [""] * (len(REMAP_HEADER) - len(r)))) for r in rows]


PHASE2_KEEPER_CSV  = prep_file("ftj_keeper_list.csv")

# Image URL CSV exported from the audit Excel (Page Content tab).
# Col A = page URL, col G = image URLs, col H = video URLs.
PHASE2_IMAGE_CSV   = os.path.join(BASE_DIR, "ftj_site_audit_image_urls.csv")
BLOG_CONTENT_CSV   = os.path.join(BASE_DIR, "blog_content_to_decide.csv")
RAW_PAGES_JSON     = os.path.join(DATA_DIR, "01_pages.json")

# Folder holding the 06c_decisions_*.json / 06c_solo_blogs.json source files
# (feeds update_slugs.py --redirects).
DECISIONS_DIR = DATA_DIR

# Page-JSON folders (upstream → schema’d). See RUNBOOK: 06_pages_schema is canonical.
PAGES_DIR        = os.path.join(DATA_DIR, "06_pages")
PAGES_AI_DIR     = os.path.join(DATA_DIR, "06_pages_ai")
PAGES_SCHEMA_DIR = os.path.join(DATA_DIR, "06_pages_schema")

# ── Phoso media bridge (phoso_bridge.py) ──────────────────────
# Folder Phoso writes its sorted category buckets to. Point Phoso's output here,
# run your sort + correction pass, THEN run phoso_bridge --reconcile.
PHOSO_OUTPUT_DIR    = os.path.join(BASE_DIR, "phoso_output")
# Bridge artifacts:
MEDIA_OG_MANIFEST   = os.path.join(DATA_DIR, "06_media_og_manifest.json")   # Map 1 (from 6b download)
MEDIA_RENAME_MAP    = os.path.join(DATA_DIR, "06_media_rename_map.json")     # Map 2 (merged, per kept image)
MEDIA_MAP_FILE      = os.path.join(DATA_DIR, "06_media_map.json")            # og_url → {url,id}; consumed by map_image
MEDIA_RECONCILE_CSV = os.path.join(OUTPUT_DIR, "06_media_reconcile_report.csv")
# Media gates (media_gates.py): an existing alt text is kept only if it has at least ALT_MIN_WORDS words, does not end
# in an image extension and is not just the file name; otherwise Phoso's caption is used.
ALT_MIN_WORDS      = 4
# Name-spelling gate: {misspelling: correct}. Applied to alt text, descriptions and the file names made from them.
# The old site's gallery captions spell the building "Lilian Pratt"; it is "Lillian Pratt".
NAME_FIXES         = {"Lilian Pratt": "Lillian Pratt", "Lilian-Pratt": "Lillian-Pratt"}
# Existing alt text / captions found on the old site, {og_url: text}; filled by 6b_media_page.py, read by phoso_bridge.
# True = when an existing old-site alt text passes the gate, the new file name is made from it too (it names the place).
# How alt text is chosen in phoso_bridge --reconcile:
#   "fused"    = LLM writes it from the Florence caption + the page title/text (media_gates.fuse_alt); falls back to
#                the old site's alt (if it passes the gate), then to the plain Florence caption.
#   "existing" = old site's alt if it passes the gate, else the Florence caption.
#   "qwen_db"  = look the image up in MEDIA_ALT_DB (built by media_alt_qwen.py: Qwen2.5-VL describes the photo, the LLM
#                fuses it with the page text; at most MEDIA_NAME_CAP of a page's photos name the page subject).
#                No AI runs during reconcile, so this works on a machine without a GPU. Images missing from the
#                database fall back to "fused" behaviour.
MEDIA_ALT_MODE = "qwen_db"
MEDIA_ALT_DB   = os.path.join(DATA_DIR, "06_media_alt_db.json")
# Downloaded originals live ON THE PROJECT DRIVE (not ~/Downloads) so the whole media database moves between machines.
MEDIA_DOWNLOAD_DIR = os.path.join(BASE_DIR, "media_downloads")
MEDIA_MIN_PX = 64     # direct reconcile bins images smaller than this on either side (icons, spacers, badges)
MEDIA_CULL_DIR = os.path.join(BASE_DIR, "media_cull_bin")   # small images are copied here, logged in data/06_media_culled.json
MEDIA_KEEP_SMALL = ["leadingage-logo.jpg", "equalopp.png"]   # never culled for size (footer badges); matched on file name
MEDIA_UPLOAD_CULLED = False   # True = also upload the cull-bin images (e.g. footer badges) with the rest
MEDIA_NAME_CAP = 0.25
# Pass the old site's short label (e.g. "Dining Room") to the alt-text writer as a hint for the kind of room.
MEDIA_USE_STAFF_LABEL = True
# {og_url: {"title":..., "text":...}} - the page each image appears on; written by 6b_media_page.py.
MEDIA_PAGE_CONTEXT = os.path.join(DATA_DIR, "06_media_page_context.json")
MEDIA_NAME_FROM_EXISTING = True
MEDIA_OG_ALTS      = os.path.join(DATA_DIR, "06_media_og_alts.json")
PHASE_MULTI_DIRNAME = "_multi"   # Phoso's dual-category duplicate folder — skipped in reconcile

# ── Phase 2 run behaviour ─────────────────────────────────────
PHASE2_LIMIT       = 3        # max pages per run; 0 = no limit (set to 3 while testing)
PHASE2_DRY_RUN     = False    # True = rewrite + save JSON only, do NOT post to new site
PHASE2_GRADES      = ["Migrate", "Improve", "Review"]
PHASE2_SKIP_DONE   = True     # True = skip pages that already have a rewrite JSON
PHASE2_POST_STATUS = "draft"  # status when posting to new site: "draft" or "publish"
# Page template for posted pages. "" = the theme's default page.php (70% content + 30% sidebar, which is how
# the staging Lillian Pratt page is laid out: green "Reach out" box and tan box live in that sidebar).
# "templates/tmpl_full.php" = the theme's "Full" template, no sidebar.
PAGE_TEMPLATE      = ""
# Roobrik survey widgets (see embeds.py / roobrik_capture.py): "embed" = put the real script from the table
# data/roobrik_widgets.json on the page; "placeholder" = leave a visible "Roobrik widget needed" block instead
# (use if the embed does not render on the new domain and the snippets must be requested from Roobrik).
ROOBRIK_MODE       = "embed"
# Roobrik boxes go in the page's right-hand sidebar column via the "Sidebar content" block of the
# wp-plugins/ftj-sidebar-bridge plugin (a stand-in for the theme's ACF Pro Custom Sidebar). False = leave in the page body.
ROOBRIK_IN_SIDEBAR = True
# sidebar_layout.py: pieces of a page moved to the BOTTOM of the sidebar (heading names, any level, plus the
# paragraph/list right after) and the image that goes very LAST in the sidebar (file-name fragments).
SIDEBAR_HEADINGS    = ["additional resources"]
SIDEBAR_LAST_IMAGES = ["best-in-senior-living"]
# Buttons with this text always go to the sidebar (joining its other buttons, or at the top of it if it has none).
# A lone button that opens a page is moved there too. See sidebar_layout.consolidate_buttons.
SIDEBAR_BUTTON_TEXTS = ["schedule a tour"]
LINK_STRIP_DISMISSED = True         # links to pages the prep phase dismissed (and the new site will not have) are removed; link-only list items go with them
LINK_STRIP_PATHS = ["/pnsws-payment"]   # dead pages: a link to any of these paths is removed in the rewrite (text kept). Add more here.
LINK_STRIP_DROPPED_PDFS = True   # links to PDFs marked Drop in ftj_pdf_decisions.csv are removed (text kept) in the rewrite
LINK_REPAIR = True   # links the rewrite dropped are added back as a "Related links" list (and logged); False = log only
SIDEBAR_CTA_HEADINGS = ["pricing"]   # a "Pricing" heading + short sentence + button: drop heading/sentence, button goes to the sidebar

# Does the WordPress theme render the page TITLE as an <h1>? (Almost all do.) Used only by the
# double-H1 check in ai_enhance_pages.py / upload_pages.py: ai_enhance adds its own H1 question to the
# page content, so with a title-H1 theme every enhanced page has TWO H1s. This is an assumption:
# confirm against the new third-party theme, then set False if it does not render the title as an h1.
THEME_RENDERS_TITLE_H1 = True
# The AI question heading that ai_enhance_pages.py adds is an H2 (the theme prints the title as the one H1). Decided 2026-12-15.
AI_QUESTION_HEADING_LEVEL = 2
# Where the installed theme lives (only needed to refresh theme_vocab.json; the snapshot in the repo is used otherwise).
THEME_DIR = os.environ.get("FTJ_THEME_DIR", "")   # e.g. ...\wp-content\themes\ftj-2026

# ── Blog Categories ───────────────────────────────────────────
CATEGORY_MAP = {
    "Apartments & Expansion":    2,
    "Health & Wellness":         3,
    "Senior Living Education":   4,
    "Events & Happenings":       5,
    "Resident & Staff Stories":  6,
    "News & Announcements":      7,
    "Philanthropy & Giving":     8,
    "Community Life":            9,
    "Uncategorized":             1,
}

# ── Organization NAP — baked into JSON-LD schema ──────────────
# (SCHEMA_BASE_URL is set in the TARGET SITES block at the top.)
ORG_PHONE   = "+12537526621"
ORG_ADDRESS = {
       "@type":           "PostalAddress",
       "streetAddress":   "5340 N Bristol St",
       "addressLocality": "Tacoma",
       "addressRegion":   "WA",
       "postalCode":      "98407",
       "addressCountry":  "US",
}


# ── PDF stage: local price sheets ──────────────────────────────
# Existing media-library photo (by ID) used as the picture on the page built from each price sheet.
# Bristol View and Skilled Nursing have none yet (their pages get no picture).
PDF_PAGE_IMAGES = {
    "/pricing/ftj-2027": 290,               # exterior-tobey-jones-building-two-story
    "/pricing/lillian-pratt-2027": 63,      # garden-front-lillian-pratt-multi-jet
    "/pricing/duplexes-2027": 148,          # duplex-cottage-exterior-white-garage-door
    "/pricing/memory-care-2027": 145,       # residential-area-traditional-european-style-houses
    "/pricing/garden-apartments-2027": 137, # aerial-view-residential-complex
}
PDF_UPLOAD_LOCAL = False          # True = also upload the price-sheet PDFs and add a "Download the original PDF" block
PDF_LOGO_SIZES = [(515, 202)]        # the FTJ letterhead logo repeated in the carry-over PDFs: never added to a page
PDF_EXTRACT_IMAGES_LOCAL = False  # True = upload images extracted from the price-sheet PDFs (scanned sheets: a snapshot of the page)


# Placeholder ("coming soon") pages: new path -> the message the stub should show. Listed in output/07_stub_pages.csv.
STUB_MESSAGES = {
    "/living-options/floor-plans": "Floor plans are coming soon. In the meantime, call us or schedule a tour and we will gladly walk you through our apartments.",
}


# Page policy (decided 2026-12-17): pages are EDITED, not rewritten. The model only lays the source text out in blocks and
# keeps every sentence word for word; code then repairs rewording and removes invented sentences, and a page that still
# differs from its source (omitted/added text, changed numbers) is held back from posting. Blogs are unaffected.
PAGE_MODE = "edit"              # "edit" | "rewrite" (the old free rewrite, warn-only gate)
PAGE_EDIT_RETRIES = 0           # extra model calls to restore left-out sentences (code puts them back itself, so 0)
PAGE_MAX_TOKENS = 8192             # output cap for an edited page (4096 cut long pages off mid-list; 8192 is DeepSeek's maximum). A cut-off answer is detected and the page is held.
PAGE_GALLERY_FROM = {                # old page path -> old page whose photo album this page should show
    "/living-options/skilled-nursing/ftj-care-center": "/availability-and-videos/skilled-nursing",
}
PARAGRAPH_MAX_SENTENCES = 4        # a paragraph longer than this is split into equal paragraphs (layout only); 0 = off
VIDEO_LABEL_MAX = 28               # a video button label longer than this is shortened ("View X Common Area Video" -> "X Video")
PAGE_REVIEW_BLOCK = True           # a "REVIEW ONLY" block at the bottom lists the sentences the code put back (hidden from visitors by the plugin)
PAGE_HOLD_ON_FIDELITY = True    # --post skips a page the gate still flags after repair; review data/06_fidelity/<slug>.json


# ── Page review round 1 (2026-12-22): button rule, intro picture, headings ────────────────────────────────────────
# A body button group stays in place only when it is a real row: 2+ buttons that fit on one line and cover this share
# of the content column (estimated from the label lengths). Everything else goes to the sidebar.
BUTTON_ROW_FIT = (0.75, 0.95)
BUTTON_COLUMN_PX = 610      # content column beside the sidebar
BUTTON_CHAR_PX = 5.5        # px per label character
BUTTON_PAD_PX = 28          # button padding (left+right)
BUTTON_GAP_PX = 8
SIDEBAR_RELATED_HEADINGS = ["related links"]   # heading + its buttons go under "Additional Resources" in the sidebar
INTRO_MEDIA_MAX_WORDS = 80  # a short intro paragraph + one picture are placed side by side (longer = hero picture first)
INTRO_MEDIA_MIN_WORDS = 20  # a one-line caption or link line next to the opening picture is not an intro paragraph


# Meta descriptions longer than this are rewritten by the enhance step (Google cuts them off around here).
META_DESCRIPTION_MAX = 155

# Pages whose exact wording matters (questions and answers): no AI step may write them. 6i_qa_page.py builds them
# word for word; the page rewriter and the enhance step leave them alone.   old path -> new path
NO_AI_PAGES = {
    "/living-options-overview/were-expanding/parkside-view-q-a": "/living-options/overview/parkside-view-q-a",
    "/living-options/pricing-resources/faq": "/pricing/faq",
    "/living-options/memory-care/memory-care-faq": "/living-options/memory-care/memory-care-faq",
}
