# domain-parser — Pipeline Guide

**Written:** 2026-11-20 from a read of the code (not from running a full migration — see "What has actually been run" at the end).
**Companion docs:** `COMMANDS.md` (every command/flag), `RUNBOOK.md` (older go-live checklist, partly stale), `PHOSO_BRIDGE_SPEC.md` (media bridge design), `ROADMAP.md` (status/next steps).
**Front door:** `python run.py` lists every step; `python run.py <step>` runs one; `python run.py <phase>` runs a phase in order and pauses at manual checkpoints.

---

# Part 1 — The 30,000-foot view

## What the toolkit does

Take an old WordPress site (franketobeyjones.com) and rebuild it on a new WordPress site (`ftj4.local`, later production), without hand-copying anything:

1. **Look at** the old site: every URL, all of its text, images, menus, traffic.
2. **Decide** what to keep, merge, or drop (partly automatic, partly human).
3. **Move the media** (sorted, captioned, renamed by an external image tool, then uploaded).
4. **Rewrite** the kept content with an LLM into WordPress blocks and post it to the new site as drafts.
5. **Polish and ship**: AI summaries, schema markup, upload, redirects, SEO metadata, sitemaps.

## The phases at a glance

```
 PHASE 0  SETUP            config.py + .env (sites, credentials, LLM provider)             [human]
    │
 PHASE 1  AUDIT            crawl → extract → price-scan → ai-errors → ga4 → phone-scan → similarity → report
    │                      ── new data in: live old site, GA4 CSV export ──
    │      ⏸ HUMAN GATE 1  review dashboard: Keep/Dismiss, export keeper + decision CSVs
    │                      price-keepers + phone-keepers (keeper-only worklists)
    │
 PHASE 2a DECIDE           group → ⏸ review clusters → prep-blogs → prep-pages
    │                      ⏸ HUMAN GATE 2  cluster decisions; undecided-blogs CSV
    │
 PHASE 2b MEDIA            media-download → manifest → ⏸ run Phoso (external) → reconcile
    │                      → ⏸ review rename report → media-upload
    │                      ── new data in: Phoso's sorted/captioned output ──
    │
 PHASE 2c CONTENT          combine → rewrite-blogs → rewrite-pages → pdf → enhance
    │                      (LLM calls; blogs/pages posted to new site as DRAFTS)
    │                      [planned: pricing-removal step goes here — see Part 5]
    │
 PHASE 3  PRE-GO-LIVE      schema → upload → redirects → (slug review) → audit → fallback
    │                      → redirection export → meta-extract → meta-prep → meta-dry
    │                      ── new data in: WXR export from old site (Yoast SEO fields) ──
    │
 GO-LIVE                   point config at production, deploy, redirects, sitemaps,       [human]
                           apply Yoast meta, Search Console
```

**Golden rules** (from the code):
- **Every step reads the previous step's file from `data/` or `output/` and writes its own.** Nothing recomputes upstream work. You can re-run any step, or skip steps by supplying the file by hand.
- **Order matters: media → content → slugs → meta.** Content bakes in the new media URLs, so media must be uploaded first.
- **Dry-run by default.** Anything that writes to WordPress needs `--post` (or `--post` baked into the `run.py` step, which then asks you to confirm — marked ⚠️ in `python run.py`).
- **Everything posts as a draft** (`config.PHASE2_POST_STATUS = "draft"`) until you choose otherwise.
- **Resumable.** The rewrite steps skip items that already have an output JSON (`--force` redoes them).

## Where new data comes in

| Data | From where | Enters at | How |
|---|---|---|---|
| Old-site URL list, page text, images, links, menus, dates | The live old site (`config.SITE_URL`) — WP REST API, else sitemap, else scraping | Phase 1 `crawl` / `extract` | Automatic. Credentials optional (`WP_USE_AUTH` in `.env`) |
| Traffic (views, sessions) | Google Analytics 4 export (CSV) | Phase 1 `ga4` | **Manual**: export *Reports → Engagement → Pages and screens*, dimension *Page path and screen class*; pass with `--lifetime` (and `--ninety`) |
| Keeper decisions + the six hand-exported CSVs | You, from the audit dashboard/Excel | After Phase 1 (`review-audit`) | **Manual** — see Gate 1 |
| Source pages at rewrite time | The live old site again (`PHASE2_SOURCE_URL`) | Phase 2c | Automatic; each rewrite re-fetches the page |
| Media files | The old site's `wp-content/uploads` | Phase 2b `media-download` | Automatic download to `~/Downloads/ftj-media/` |
| Image tags, captions, buckets | **Phoso** (separate app, `E:\image_sorter`) | Phase 2b `reconcile` | **Manual** run of an external tool |
| Theme CSS / class names (optional prompt context) | The third-party theme developers | Phase 2a `prep-pages` | Drop `additional_css.txt`, `theme.json`, `style.css`, `functions.php` into `data/` |
| AI answer-accuracy report (which pages AI assistants cite, which facts they get wrong, which pages show the wrong value) | An external experiment report, `error-prone-urls.html` | Phase 1 `ai-errors` | **Manual** — set `AI_ERRORS_HTML` in `.env` |
| Yoast SEO title/description/keyword | A WordPress **WXR export** (XML) from the old site | Phase 3 `meta-extract` | **Manual** export, then `--wxr path` |
| LLM output | DeepSeek (active), Anthropic, Mistral, or Ollama — chosen per task in `config.LLM_TASKS` | Phases 2a, 2c, 3 | API keys in `.env` |

## Where a human has to act

| # | Where | What you do |
|---|---|---|
| 0 | Setup | Fill `.env` (keys/passwords), edit `config.py` target sites, set `WP_USE_AUTH` |
| 1 | After `ga4` | Export the GA4 CSV and feed it in |
| **Gate 1** | `review-audit` | Open `output/ftj_site_audit.html`; Keep/Dismiss pages; export `ftj_keeper_list.csv`; hand-export the other CSVs (list below) |
| **Gate 2** | `review-groups` | Open `output/06c_review.html`; choose merge / archive / skip per cluster; export decisions |
| 2b | `prep-blogs` output | Resolve `data/06c_undecided_blogs.csv` (blogs the engine wasn't sure about) |
| 3 | `run-phoso` | Run Phoso: sort, caption, correct buckets, Commit |
| 4 | `review-media` | Check `output/06_media_reconcile_report.csv`; override names if needed |
| 5 | Content steps | Eyeball drafts in WP admin after `--limit 1` / `--limit 3` smoke tests |
| 6 | Phase 3 | Optionally review slugs (`update_slugs --export` → edit CSV → `--apply`); spot-check schema in a validator |
| 7 | Go-live | Deploy, install/import Redirection plugin, upload sitemaps, apply Yoast meta, submit to Search Console |

---

# Part 2 — Step by step, in detail

Notation: **Reads** / **Writes** are files; **Human** says what you do; **Notes** are things worth knowing.

## Phase 0 — Setup

- `config.py` → "TARGET SITES" block: `SITE_URL` (old site being read — now the local copy `http://alpha.local`; same paths/slugs as www.franketobeyjones.com, only the host differs; **http**, because Python does not trust the local https certificate), `PHASE2_SOURCE_URL` (where rewrites fetch source pages; also alpha), `NEW_SITE_URL` (new build, `http://ftj4.local`), `SCHEMA_BASE_URL` (production domain baked into JSON-LD). Anything that joins crawled URLs to outside data (GA4, the errors list, redirects) joins by **path**, not full URL.
- `.env` (git-ignored): `ANTHROPIC_API_KEY`, `DEEPSEEK_API_KEY`, `MISTRAL_API_KEY`, `WP_APP_PASSWORD`, `OLD_WP_APP_PASSWORD`, `NEW_WP_APP_PASSWORD`, and **`WP_USE_AUTH`** (`off` | `auto` | `on`; controls whether reading the *source* site sends credentials; currently `off`). `NEW_WP_*` (uploads to the new site) are separate and unaffected.
- `config.LLM_TASKS` picks a provider per task (rewrite / enhance / etc.). Currently all `deepseek`.
- **Input files that live outside the repo** (paths in `.env`, blank = skipped): `GA4_LIFETIME_CSV` (the GA4 *Page path and screen class* export — `python run.py ga4` then needs no flags), `PAGES_ERRORS_CSV` (the pages-with-known-errors list: page, grade green/orange/red, "x" = not to transfer / needs redirect), `KNOWN_PHONE_NUMBERS_FILE` (tracked call numbers → where they forward, campaign name). None of these, and no credentials, are committed.
- **Suggestion rules** (`config.py`): `SUGGEST_KEEP_MIN_VIEWS = 100`, `SUGGEST_CUT_PATTERNS` (regex on URL + title; currently the featured-apartment series).
- **Gotcha:** `config.PHASE2_LIMIT = 3` is the default `--limit` for `6_rewrite.py` and `6c_combine.py`. Left as is, those two steps process only 3 items per run. Use `--limit 0` or set it to `0` for a full run.

## Phase 1 — Audit (old site → inventory + dashboard)

### 1. `crawl` — `1_crawl.py`
- **Does:** builds the URL inventory. Tries the WP REST API for every public post type (falls back to per-status requests if `status=any` is refused); adds anything only the sitemap knows; if REST is unreachable, uses sitemaps, then a bounded link crawl from the homepage (`--scrape-only` forces this).
- **Reads:** live `SITE_URL`. **Writes:** `data/01_pages.json` (url, wp_id, title, type, status, dates, slug, parent, …).
- **Notes:** without credentials only *published* content is found. Scraped pages have blank titles/dates here; `extract` fills what it can.

### 2. `extract` — `2_extract.py`
- **Does:** for each URL, gets the page text. REST `content.rendered` first (clean body, no theme chrome); live-page scrape as fallback. Captures H1, headings, image URLs (incl. lazy-loaded), video URLs, internal/external links, publish/modified dates, featured image. Also scrapes the homepage nav for menus.
- **Reads:** `data/01_pages.json`, live site. **Writes:** `data/02_content.json` (**full, untruncated** text — the source of truth for text), `data/02_menus.json`.
- **Notes:** slow (≈2 requests/page, with some rate-limit retries; 863 pages took about 1¼ hours). Resumable — saves every 50 pages. **Menus:** `extract_menus()` now also finds WordPress menu lists that are not wrapped in `<nav>` (158 items in 3 menus on alpha.local: utility, primary mega-menu, footer social); the original nav-only version is kept commented out in `2_extract.py` under a `ROLLBACK` marker. (Before this, `02_menus.json` came out empty.)
- **tel: links:** new extractions also record every `<a href="tel:…">` in the page body (number, link text, 10 words either side) as `tel_links`, because the hrefs are lost when links are unwrapped. For an existing `02_content.json` run `python 2_extract.py --tel-only` (re-fetches each public page, 1–2 requests each, resumable, `--limit N` to test). Header/footer links are excluded.

### 3. `price-scan` — `2b_price_scan.py`
- **Does:** regex-scans every page's text for `$` amounts plus looser signals (`3,450` near "rent/fee/month", "dollars"); tags each mention (`rent`, `community_fee`, `care_level`, `event_class`, `donation`, `perk_benefit`, `other_cost`); flags pages whose length would be cut by downstream limits (see Part 6).
- **Reads:** `data/02_content.json`. **Writes:** `data/02_price_scan.json`, `output/02_price_scan.csv` (per page), `output/02_price_mentions.csv` (per mention, with URL).
- **Notes:** read-only. Runs on **every** page because the results help you decide who is a keeper. It also writes `data/02_extended_caps.json` and `output/02_extended_cap_pages.csv` — the pages long enough to need bigger rewrite limits (see Part 6).

### 3b. `phone-scan` — `2d_phone_scan.py`  (run it after `ga4` so the call list can show page views)
- **Does:** finds every phone number in the page body text and records the number as written, a normalized form, and **10 words of context on either side**. Extraction already removes the theme header/footer/nav, so these are numbers in page content; the scan also flags any number on ≥30% of pages as "Sitewide?" (none were on the 2026-11-20 crawl — the most common number is on 140 of 863 pages).
- **Reads:** `data/02_content.json`. **Writes:** `data/02_phone_scan.json`, `output/02_phone_mentions.csv` (one row per mention, with a blank "Replace With" column), `output/02_phone_numbers.csv` (one row per distinct number, with blank **"New Number (edit me)"** — the old→new key for the planned replacement step, Part 5). `5_report.py` adds a **Phone Numbers** tab to the workbook.
- **tel: links:** numbers in `tel:` links in the body are included when `02_content.json` has `tel_links` (see step 2). If the link text shows the number, the normal mention is flagged "Is tel: Link"; if the text hides it ("Call us today"), it becomes its own `tel_link_hidden` mention with the link text. Without `tel_links` data the scan says so and omits them.
- **Not caught:** bare 10-digit runs, vanity numbers, and `callto:`/`sms:` links.
- **Known vs unknown:** with `KNOWN_PHONE_NUMBERS_FILE`, every number is labelled **Known: tracked** (call-tracking number → campaign name and where it forwards), **Known: main/default** (a number the tracked ones forward to), or **UNKNOWN**. `output/02_phone_unknown_numbers.csv` (and the **Unknown Numbers** tab) is the call list: each unknown number, how many pages, the page URLs (most-viewed first), sample context, and blank *Who/What is this* and *Action* columns. A page's unknown-number count feeds the Review flag below.

### 3c. `ai-errors` — `2e_ai_errors.py`
- **Input:** the AI answer-accuracy report (`error-prone-urls.html`: 7 questions put to 4 AI assistants, graded against a 142-fact answer key); path in `.env` as `AI_ERRORS_HTML`. Read-only.
- **Does:** keeps its two useful tables — *Pages behind the errors* (per page: how many AI answers cited it, how many wrong statements trace to it, error rate, models) and *Facts where the pages need attention* (per key fact: pages showing the wrong value, pages showing the right value, what to do).
- **Writes:** `data/02_ai_errors.json`, `output/02_ai_errors_pages.csv`, `output/02_ai_error_facts.csv` (a corrections key with a blank "Corrected Value / Decision" column — useful for the pricing step and the 2027 price sheet).
- **Why it matters for keepers:** a page the AIs cite a lot is worth keeping, or needs a *real* redirect target if it is cut; a page with wrong statements traced to it is a fix-first page. The report adds *AI Cited / AI Wrong / AI Err %* columns, an **AI-cited** filter and an **AI Error Facts** tab; drawer entries list the facts a page gets wrong. First parse (2026-11-25 report): 68 pages (48 own-site) behind errors, 121 wrong statements traced to own-site pages, cited by 421 answers; 22 facts need attention (10 high-stakes), 10 of which have the right value on no cited page. Most-cited: Tobey Jones Building page (51 answers, 17 wrong), homepage (40), `can-i-afford-senior-living-2` (27 answers, 29 wrong, 70% error rate).

### 4. `ga4` — `3_ga4_merge.py`
- **Human input:** the GA4 CSV (see "Where new data comes in"; set `GA4_LIFETIME_CSV` in `.env` to skip the flag). Use the *Page path and screen class* export — check the first column header: a *Page title and screen class* export cannot be matched to URLs. The *Landing page + query string* export has one row per tracking-tag variant, which this script does not collapse, so most blog traffic would fail to match.
- **Does:** matches GA4 paths to page URLs (path variants — trailing slash, case — are combined) and adds, per page: `pageviews_lifetime` and `sessions_lifetime` (the TOTAL for the URL over the export's date range), `avg_engagement_time` (average time on site per active user, weighted correctly across variants), `active_users`, `event_count`, `key_events`.
  - **Old-URL credit:** GA4 history for a page that moved sits under its OLD path (about 13% of all views here). For every GA4 path with ≥10 views that is not a page on the site, the merge asks the source site where it redirects (following up to 5 hops; redirects that leave the site are ignored) and adds those views and sessions to the current page. The page keeps `pageviews_direct` / `sessions_direct` and gets `pageviews_old_urls` / `sessions_old_urls` plus its top old-URL sources, so the total is traceable. Lookups are cached in `data/03_redirect_cache.json` (`--refresh-redirects` to ask again; `--no-old-urls` to skip; needs the source site up). Sessions summed across old and new URLs can slightly overcount a visitor who used both in one session.
  - 2026-11-25 run: of 818,783 GA4 views, 87% sit on current paths, 76,763 were credited from old URLs onto 359 pages, 21,830 sit on dead old paths (404 / off-site), the rest are tiny or query-string paths. `--legacy-lifetime` runs the earlier Views + Sessions-only merge.
  - Also: `?post_type=…` URLs (bold-timeline) are never matched by path.
  - **Recent window ("is the traffic still coming?"):** a second export of the same report for a short, recent window (`GA4_RECENT_CSV`; the 2026-10-01 to 2026-11-25 export = 56 days) is merged the same way (old-URL credit included) into `pageviews_recent`, `sessions_recent`, `avg_engagement_time_recent`; the window lengths are saved in `data/03_ga_meta.json`. A third export for ~12 months (`GA4_YEAR_CSV`; 2025-11-01 to 2026-11-25 = 390 days) is merged the same way into `pageviews_year` / `sessions_year`, so "nothing in the last 56 days" can be told apart from "nothing for a year". The report turns these into **Traffic now** (below).
- **Reads:** `data/02_content.json` + GA4 CSV. **Writes:** `data/03_merged.json`, `data/03_ga_meta.json` (the export's date range, for report labels).
- **Run:** `python 3_ga4_merge.py --lifetime "<csv>" [--ninety "<csv>"]`. With no flags it merges nothing.

### 5. `similarity` — `4_similarity.py`
- **Does:** TF-IDF + cosine similarity across all pages with ≥50 words; pairs ≥ 0.70 are flagged; connected components become clusters.
- **Reads:** `data/03_merged.json` (falls back to `02_content.json`). **Writes:** `data/04_clusters.json`.

### 6. `report` — `5_report.py`
- **Does:** builds the audit workbook and dashboard. Grades each page Migrate / Improve / Review / Archive from **views, sessions, time on site, word count and images** (engaged-session rate and key events are not used: nothing is set up as a key event in GA4 and the pages export has no engaged-sessions count; the old engagement-based scorer is kept as `page_score_v1_engagement()` for rollback; cut-offs are `GRADE_*` in `config.py`), grades each blog A–F (views per day since publish, percentile-ranked), and attaches pricing columns from the scan. The dashboard shows **Views (total)** and **Sessions** for each URL over the whole export range, plus **Time on site (s)** and **of which old-URL** views.
- **Reads:** `01`–`04` JSON + `02_price_scan.json`. **Writes:**
  - `output/ftj_site_audit.xlsx` — tabs: Summary, URL Inventory, **Price Mentions**, **Phone Numbers**, **Unknown Numbers** (the call list), Page Content, Migration Plan, Similar Pages, Navigation. The inventory also carries *Error Grade*, *Not To Transfer (x)*, *Unknown Phone #s*, *Suggested* and *Suggested Why*.
  - `output/ftj_site_audit.html` — self-contained dashboard (sortable inventory with filters incl. *Has Price*, *Living-Cost $*, *Kept only*; similar pages; keeper/dismissed lists; navigation; a drawer per page showing text, its price mentions and why it was suggested Keep/Cut/Review). New columns: Error Grade, Not To Transfer, Unknown Phone, Suggested, Why; new quick filters: Suggest Cut, Suggest Keep, Needs Review, Unknown Phone; three more tabs so the work can stay in one window — **💲 Prices** (every price mention, filter by tag/suggestion/search, click a page to open its details), **☎ Phones** (every number with known/unknown status, where it appears, and editable *Who/what is this*, *Action* and *New number* fields; defaults to the unknown-only call list; export CSV) and **🤖 AI Facts** (the corrections key with an editable *Corrected value / decision* box per fact; export CSV) — plus phone numbers and wrong-fact lists in each page's drawer, a **KPI bar** of toggles that only *filter* (nothing is decided until you press a button). **Keep KPIs:** modified in the last 6 months (the blue + green dates); more than N views in the 12-month window (100); at least N views in the recent window (50); more than N views over the whole export (1,000 — the export starts 2/1/22, about 4.8 years, so "4 years" is the whole export); has any $ mention; has a living-cost $ (rent / community fee / care level). **Remove KPIs:** modified 18–24 months ago (red), 24+ months (grey), 6–12 months (yellow), 12–18 months (orange); traffic Fading, Declining, Trickle; has any $ mention; has $ mentions but none living-cost (events, donations, other). Each toggle shows how many pages meet it; the numbers are editable; each group has its own **Match ANY / ALL**; **Show** is a row of toggle buttons — Auto, Keep matches, Remove matches, Safe to dismiss (remove matches no keep KPI saves; the default when both groups are ticked), Conflicts, Neither, Not keep — and **⇄ Swap keep / remove view** flips between the keep view and the remove view with the same ticks. **✅ Keep all shown** / **🗑 Dismiss all shown** act on the undecided pages in the current view and save the ticked KPIs as the page note. Settings are remembered in the browser. **Safety:** ✅ Keep selected / 🗑 Dismiss selected act only on the selected pages in the current view, and selection is scoped to the view: **select-all selects exactly the rows on screen (dismissed rows excluded), and changing any filter drops selections that are no longer on screen** (earlier versions acted on every page ever ticked, even ones a filter had hidden); every bulk action saves a snapshot first, so **↩ Undo last bulk action** (sel-bar, KPI bar, Keeper List tab) puts every decision back; **↺ Clear all Keep marks** on the Keeper List tab resets Keep without touching dismissals or notes. **Keepers are protected:** pages already marked Keep never appear in a removal view (remove matches, safe-to-dismiss, neither, not-keep); **🤝 Tie goes to keeper** (on by default) means a page that meets any ticked keep KPI is never dismissed in bulk, however many remove KPIs it also hits (and the Conflicts tab's bulk Dismiss is blocked while it is on; per-row Dismiss still works); **🗑 Dismiss everything not kept** moves every undecided page that is not on the Keep list to Dismissed (kept pages untouched, refuses to run if nothing is kept yet, and warns how many of the pages it will dismiss meet a keep KPI but are not marked Keep). All undoable. An extra **Clean keeps** view shows keep matches that meet no ticked remove KPI. A **⚖ Conflicts** tab (the last step of the clean-up) lists every page that meets a ticked keep KPI AND a ticked remove KPI, showing which of each it hit, with a **Keep | Dismiss** toggle on each row (press the lit button again to undo) and bulk buttons for the unresolved ones. **Every list table sorts by its column headings** (Keeper List, Not Kept, Conflicts, Prices, Phones, AI Facts, plus the URL Inventory): click a heading to sort — text A→Z, numbers high→low, dates newest first — click again to reverse; the arrow shows the active column and blanks always sort last. The **Keeper List** tab is now a table too (same columns and sorts as Not Kept: views, 12-month and recent views, traffic now, modified, $, suggestion, note) with **↩ Not Kept** and **🗑 Dismiss** buttons on every row. A **📤 Not Kept** tab lists every page that is not marked Keep (undecided + dismissed) with views, traffic, modified date, $ mentions, suggestion and note, sortable and filterable, with a **✅ Keep** button on each row to move it back — the safety net for clean-up; nothing is deleted. And an **✨ Apply suggestions** button (marks every *undecided* page that has a Keep or Cut suggestion; asks first; never overrides a decision you already made).

### Traffic now (computed in the report; thresholds `TREND_*` in `config.py`)
Compares each page's views per day in the recent window with its own historic views per day (lifetime views over the days it has existed, capped at the export length; a page whose history sits on old URLs counts as old). Labels: **Active** (≥1 view/day and ≥60% of its historic rate), **Declining** (25–60%), **Fading** (<25% but still some views), **Stopped** (≥50 lifetime views and ≤5 views in the whole 12-month window — nothing for a year), **Quiet** (≥50 lifetime views and ≤2 recently but more than that earlier in the year: seasonal or just ended — *not* a redirect candidate), **Trickle** (some traffic, under 1/day), **New** (created inside the recent window), **No traffic**. Without a 12-month export, "nothing lately" alone is called Stopped. Pages with under 30 lifetime views are only Trickle or No traffic (too thin to compare). 2026-11-25 run (with the 12-month window): Trickle 541, No traffic 75, Quiet 68, Active 60, Fading 48, Declining 35, Stopped 20, New 6 (before the 12-month window the 56-day rule called 86 pages Stopped; 66 of them turned out to be Quiet, e.g. `/blog/summer-concerts-at-ftj`: 307 views, all of them in the last 12 months, none in the last 56 days). The dashboard shows *Recent views* and *Traffic now* columns, filters (Traffic Stopped, Fading / Declining, Active) and the rates in the page drawer.

### Suggested keeper decisions (computed in the report; rules in `config.py`)
A rule-based **Suggested** column and **Why** reason on every published page/post. It is a suggestion only; you decide.
- **Cut** — the URL/title matches `SUGGEST_CUT_PATTERNS` (featured-apartment series, stale and being cut) **or** the page is marked **x** in the errors list.
- **Redirect** — traffic has **Stopped** (nothing for a whole year) but the page had at least `SUGGEST_REDIRECT_MIN_LIFETIME` (100) lifetime views: worth a redirect, not a transfer / recreate. (It never overrides a Cut; **Apply suggestions** leaves Redirect for you, since each needs a target.)
- **Keep** — more than `SUGGEST_KEEP_MIN_VIEWS` (100) lifetime pageviews and not Stopped; if traffic is Fading/Declining the *Why* says so.
- **Review** — flagged for **money** (any price mention) or an **unknown phone number**.
- **Precedence: Cut > Redirect > Keep > Review.** A Keep page that is also flagged keeps the flags in its *Why* text and in the **Needs Review** filter, so nothing is hidden. A Cut page with >100 views stays Cut (the featured-apartment decision wins).
- **AI accuracy data** (step 3c) adds to the flags: a page with wrong statements traced to it is flagged for review ("AI errors (N wrong, cited by M)"), and a **Cut** page that AI assistants cite gets a note that it needs a real redirect target, not the blog home.
- The errors list also adds **Error Grade** (worst of the page's rows: red > orange > green; a page listed several times with different grades is read as one row per claim) and **Not To Transfer (x)**. Only franketobeyjones.com / www rows are matched, by path; other hosts (third-party listings, www2) are ignored.
- On the 2026-11-25 alpha.local run (after the views / grade / recent-traffic changes): Cut 56, Redirect 11, Keep 218, Review 285; 432 pages flagged for money / unknown phone / AI errors. 14 pages are marked x — all within the featured-apartment series. Grades: Migrate 87, Improve 240, Review 352, Archive 174 (no Archive page has more than 26 views).

### ⏸ Gate 1 — `review-audit` (manual)
- Open the dashboard. **Keep/Dismiss** pages (decisions are stored in the browser's localStorage until exported).
- Export **`ftj_keeper_list.csv`** (project root). Its first columns are URL, Title, Type, Status, Words, Sessions, Note; newer exports append Pageviews, Price Mentions, Living-Cost $.
- The later "decide" steps read **five more CSVs from the project root**. No script in the repo writes them — they are hand-exports from the audit workbook (their column layouts match the *URL Inventory* and *Page Content* tabs, with no header row):

  | File | Used by | Layout |
  |---|---|---|
  | `ftj_site_audit_image_urls.csv` | `6b_media.py` | Page Content tab: col A page URL, col G images, col H videos |
  | `blog_content_to_decide.csv` | `6c_prep_blogs.py` | Page Content layout (blogs) |
  | `blog_urls_to_combine.csv` | `6c_prep_blogs.py` | URL Inventory layout (blogs) |
  | `url_content_to_decide.csv` | `6c_prep_pages.py` | Page Content layout (pages) |
  | `urls_to_combine_and_or_migrate.csv` | `6c_prep_pages.py` | URL Inventory layout (pages) |

  (`page_keepers.csv` is a legacy input for `6_rewrite_pages.py`.)
- **Caution:** the Page Content tab cuts body text at 32,000 characters. Anything read from those CSVs carries the truncated text; `2_extract`'s JSON does not.

### 7. `price-keepers` — `2b_price_scan.py --keepers`
- **Does:** re-runs the scan restricted to the keeper CSV and adds views, date and views-per-year from the GA4 merge.
- **Reads:** `ftj_keeper_list.csv`, `02_content.json`, `03_merged.json`. **Writes:** `output/02_price_keepers.csv` (one row per price mention on a kept page; blank "Reviewed Tag"/"Action" columns for you).
- **Notes:** to use a final keeper list, replace `ftj_keeper_list.csv` and re-run — the full scan does not need repeating.

## Phase 2a — Decide (what to merge, archive, rewrite)

### 8. `group` — `6c_group.py`
- **Does:** takes the similarity clusters as ground truth, attaches member metadata and blog grades, and proposes an action per cluster: **merge**, **archive_keep_best** (keep the best, 301 the rest), **archive_all**, or **skip**. Titles that look like monthly templates ("Featured Apartment of the Month", "Save the Date", class previews) default to `archive_keep_best`. Optional `--classify` adds one LLM summary per cluster.
- **Reads:** `04_clusters.json`, `03_merged.json`, `02_content.json`. **Writes:** `data/06c_groupings.json`, `output/06c_review.html`.

### ⏸ Gate 2 — `review-groups` (manual)
- Open `output/06c_review.html`, make decisions per cluster, and export **`06c_decisions.json`** and `06c_archive.csv` into `data/`.

### 9. `prep-blogs` — `6c_prep_blogs.py`
- **Does:** a second, automatic decision engine over the blog CSVs. Groups similar posts (TF-IDF + title patterns) and applies **certainty gates** in order: auto-archive (grade Archive) → auto-solo (grade Migrate or ≥50 sessions) → auto-combine (similarity ≥0.82 and all members score ≤55) → template-batch (≥3 template titles → archive keep best) → **undecided**. Generates clean slugs with the LLM in batches.
- **Reads:** `blog_content_to_decide.csv`, `blog_urls_to_combine.csv`. **Writes:** `data/06c_decisions_blogs.json` (combine groups), `data/06c_solo_blogs.json` (rewrite individually), `data/06c_undecided_blogs.csv` (**human**), `data/06c_archive_blogs.json`.

### 10. `prep-pages` — `6c_prep_pages.py`
- **Does:** classifies each page (hero, living-option, team, faq, quiz, pricing, list, contact, community, generic), assigns a layout hint and CSS-class hints, skips `bold-timeline` entries/homepage/blog index, generates slugs via LLM. If `data/additional_css.txt`, `theme.json`, `style.css`, `functions.php` exist, they are fed to the prompts as theme context.
- **Reads:** `url_content_to_decide.csv`, `urls_to_combine_and_or_migrate.csv` (+ optional theme files). **Writes:** `data/06c_decisions_pages.json`, `data/06c_skip_pages.json`.
- **Note:** page-type notes include "preserve all pricing exactly" — the pricing work in Part 5 has to override this.

**Wiring caveat (worth sorting out):** the cluster review tool exports `06c_decisions.json`, but `6c_combine.py` defaults to `06c_decisions_blogs.json` (the output of `prep-blogs`). Nothing renames one into the other; to use the hand-curated file, pass `--decisions data/06c_decisions.json`. Decide which path is the authority before the full run.

## Phase 2b — Media (runs before content)

### 11. `media-download` — `6b_media.py --skip-upload`
- **Does:** for keeper pages only, finds their image/video URLs in the image CSV and downloads them to `~/Downloads/ftj-media/` (path mirrors `wp-content/uploads/…`). 404s go to `data/06_media_404.json`.
- **Reads:** `ftj_keeper_list.csv`, `ftj_site_audit_image_urls.csv`, live site.

### 12. `manifest` — `phoso_bridge.py --og-manifest`
- **Does:** builds **Map 1**: for every downloaded image, original URL ↔ local path ↔ perceptual hash (pHash) ↔ SHA-256. **Writes:** `data/06_media_og_manifest.json`.

### ⏸ 13. `run-phoso` (manual, external)
- Run Phoso (`E:\image_sorter` → `run_desktop.bat`): input `~/Downloads/ftj-media`, output `config.PHOSO_OUTPUT_DIR`. It sorts into category buckets and writes a Florence caption into each image's EXIF. Review → correct buckets → **Commit**.

### 14. `reconcile` — `phoso_bridge.py --reconcile`
- **Does:** walks Phoso's final buckets, pHash-joins every image back to Map 1, reads the caption, and builds an SEO filename + alt/description. **Writes:** `data/06_media_rename_map.json`, `output/06_media_reconcile_report.csv`.

### ⏸ 15. `review-media` (manual)
- Read the report: culled / orphaned / ambiguous images; override names if needed.

### 16. `media-upload-dry` → `media-upload` — `phoso_bridge.py --upload [--post]`
- **Does:** uploads renamed images with alt text to the new site's media library. **Writes:** `data/06_media_map.json` — **old image URL → {new URL, WP media ID}**. This map is what the content steps use to swap image URLs.

## Phase 2c — Content (LLM rewrite → drafts on the new site)

All of these send the source text to the LLM with a prompt that fixes the output format (Gutenberg block HTML, brand voice, available `ftj-*` CSS classes), validate the result, and — with `--post` — create a **draft** on the new site.

### 17. `combine` — `6c_combine.py --post`  (merged blog posts)
- **Does:** for each group of 2+ posts in the decisions file, re-fetches every member from the live site, picks a primary member, and asks the LLM to write **one** cohesive, de-duplicated article from them (up to 1,800 words per member). Maps images through the media map. Posts a draft **post** with a category (`config.CATEGORY_MAP`).
- **Writes:** `data/06c_combine/<slug>.json` (result incl. `post_id`), `output/06c_redirects.csv` (old URL → new combined URL), `data/06c_consumed.json` (every merged source URL).

### 18. `rewrite-blogs` — `6_rewrite.py --post`  (solo blog posts)
- **Does:** for each blog in `06c_solo_blogs.json` (skipping URLs in `06c_consumed.json`): fetch the live page, send it (cut at 3,000 words) to the LLM, validate, post as a draft **post** with a category. **Writes:** `data/06_rewrite/<slug>.json`.

### 19. `rewrite-pages` — `6_rewrite_pages.py --post`  (site pages)
- **Does:** reads `06c_decisions_pages.json`; sorts **shallowest first** so parents exist before children; auto-creates stub parent pages for missing path segments; fetches the live page; LLM writes Gutenberg HTML + a short slug; validates; posts a draft **page** with the right slug and parent. **Writes:** `data/06_pages/<slug>.json` (incl. `post_id`).

### 20. `pdf` — `6d_pdf_pages.py --post`  (linked PDFs → pages)
- **Does:** collects PDF links from `02_content.json`, downloads them, extracts text (pdfplumber, OCR fallback) and embedded images, uploads the PDF and images to the media library, has the LLM write a page, appends a download block, and posts a draft page. **Writes:** `data/06d_pdfs/…`, `data/06d_pdf_pages/<slug>.json`, `data/06d_pdf_inventory.json`.

### 21. `enhance` — `ai_enhance_pages.py`
- **Does:** for pages only (not blogs), prepends an AI-answer-friendly H1 question and a ~60-word summary block. Skips contact/form/payment/thank-you pages and pages under 80 words. **Reads:** `data/06_pages/` → **writes:** `data/06_pages_ai/`. It adds roughly 60–70 words per page; its 1,500 figure is a token cap, not a word count.

## Phase 3 — Pre-go-live

### 22. `schema-dry` / `schema` — `inject_schema.py`
- **Does:** appends a JSON-LD `<script>` block (LocalBusiness, Lodging, FAQ, Event, VideoObject, AboutPage, TouristAttraction, or Article chosen by page slug) with the real NAP (5340 N Bristol St, 253-752-6621) and the **production** domain (`SCHEMA_BASE_URL`). **Reads:** `data/06_pages_ai/` (falls back to `06_pages/`) → **writes:** `data/06_pages_schema/` — the **canonical page-data folder from here on**.

### 23. `upload-dry` / `upload` — `upload_pages.py [--post]`
- **Does:** POSTs or PATCHes each page JSON from `06_pages_schema/` to the new site (parents resolved shallowest-first; pages that already have a `post_id` are PATCHed, so IDs stay stable). Writes `post_id`/`posted_at` back into the JSON. Default status draft; `--status publish` to publish.
- **Note:** `inject_schema`, `ai_enhance` and `upload_pages` all operate on the **page** folders. Blog posts are posted straight from `6_rewrite` / `6c_combine` and, from what I can see in the code, are not passed through `enhance`, `schema` or this upload step.

### 24. `redirects` — `update_slugs.py --redirects`
- **Does:** builds the old-URL → new-slug map from `06c_decisions_pages.json`, `06c_decisions_blogs.json`, `06c_solo_blogs.json`. **Writes:** `output/slug_redirects.csv`.
- **Optional manual slug review:** `update_slugs.py --export` → edit `new_slug` in `output/slug_review.csv` → `--apply` (PATCHes WP, rewrites redirects, regenerates sitemaps).

### 25. `audit`, `fallback`, `redirection` — `update_slugs.py`
- `--audit-old-site` (run near launch): every old URL live or 404 → `output/audit_old_site.csv`.
- `--fallback-redirects`: catch-all redirects for orphaned old URLs.
- `--export-redirection`: combined `output/redirection_import.csv` for the Redirection plugin.

### 26. `meta-extract` → `meta-prep` → `meta-dry` — Yoast SEO metadata
- **Human input:** a WordPress WXR export (XML) from the old site.
- `extract_yoast_from_wxr.py --wxr <file>` → `output/yoast_meta.csv` (old URL, SEO title, meta description, focus keyword).
- `prep_meta.py` → joins it to `slug_redirects.csv` by URL path → `output/old_site_meta.json` (combined blogs keep the first matching old URL's meta).
- `apply_meta.py --dry-run` previews. The real `apply_meta.py` run happens **after go-live**, once Yoast is active on the new site.

## Go-live (manual checklist; from `RUNBOOK.md`)

1. Set `config.NEW_SITE_URL` to the production domain and deploy the site.
2. Re-run `redirects` and `redirection` so redirects carry production URLs; install the Redirection plugin and import `output/redirection_import.csv`.
3. `python update_slugs.py --sitemaps` → upload the three XMLs to the web root.
4. Confirm Yoast is active, then `apply_meta.py --dry-run` and `apply_meta.py`; check `output/apply_meta_results.csv`.
5. Submit the sitemap index in Search Console; spot-check redirects.

---

# Part 3 — How content is combined, merged and posted (in one place)

```
 old site ──crawl/extract──► 02_content.json (full text)
                │
                ├─► similarity clusters ─► 6c_group (rules) ─► human review ─► decisions
                │                                      └──── 6c_prep_blogs (gates) ──► decisions_blogs / solo_blogs / undecided
                │
 MERGE:   decisions_blogs groups ─► 6c_combine: re-fetch each member, LLM writes ONE article
                                    ─► draft POST on new site ─► redirects CSV (old → combined)
 SOLO:    solo_blogs ─► 6_rewrite: re-fetch, LLM rewrites ─► draft POST on new site
 PAGES:   decisions_pages ─► 6_rewrite_pages: parents first, LLM writes blocks + slug ─► draft PAGE
 PDFs:    linked PDFs ─► 6d: extract text+images ─► LLM page + download block ─► draft PAGE
 IMAGES:  keeper media ─► Phoso ─► bridge rename ─► media library ─► 06_media_map.json
                                    (content steps swap old image URLs for new ones via this map)
 PAGES (only): 06_pages ─► enhance (+H1/summary) ─► 06_pages_ai ─► schema ─► 06_pages_schema ─► upload (PATCH)
 REDIRECTS: decisions + solo lists ─► slug_redirects.csv ─► Redirection plugin import
 META:    old-site WXR ─► yoast_meta.csv ─► (joined by URL path) ─► old_site_meta.json ─► apply_meta (after go-live)
```

**Merge rules in practice:** *Merge* is implemented only for blogs (`6c_combine`) — many old URLs become one new article, and every merged URL is recorded in `06c_consumed.json` so the solo rewrite skips it and in `06c_redirects.csv` so it redirects. Pages go through a one-to-one rewrite; I found no page-merging code, so duplicate pages are handled by archiving at the gates. *Archive* means not migrated and redirected to a survivor (or fallback).

**What "posted" means:** a WordPress REST `POST` with `status: draft`. Re-runs do not duplicate: results that already have a `post_id` are skipped (blogs) or PATCHed (pages, via `upload_pages`).

---

# Part 4 — Data and file map

| Folder / file | Producer | Consumer |
|---|---|---|
| `data/01_pages.json` | crawl | extract, update_slugs |
| `data/02_content.json` | extract | price-scan, ga4, similarity, 6c_group, 6c_combine, 6d |
| `data/02_price_scan.json`, `output/02_price_*.csv` | price-scan | report, (planned) pricing step |
| `data/03_merged.json` | ga4 | similarity, report, 6c_group, price-keepers |
| `data/04_clusters.json` | similarity | report, 6c_group |
| `output/ftj_site_audit.xlsx/.html` | report | **you** (Gate 1) |
| root `*.csv` (keeper + 5 decide CSVs) | **you** | 6b, 6c_prep_*, price-keepers |
| `data/06c_groupings.json`, `output/06c_review.html` | 6c_group | **you** (Gate 2) |
| `data/06c_decisions*.json`, `06c_solo_blogs.json` | review tool / prep-blogs / prep-pages | combine, rewrite-*, update_slugs |
| `data/06_media_*.json`, `~/Downloads/ftj-media/`, `phoso_output/` | 6b, bridge, Phoso | bridge, content steps |
| `data/06c_combine/`, `data/06_rewrite/` | combine, rewrite-blogs | redirects, (posting state) |
| `data/06_pages/` → `06_pages_ai/` → `06_pages_schema/` | rewrite-pages → enhance → schema | enhance → schema → upload |
| `output/slug_redirects.csv`, `redirection_import.csv`, `sitemap_*.xml` | update_slugs | go-live |
| `output/yoast_meta.csv`, `old_site_meta.json` | meta-extract, meta-prep | apply_meta |
| `archive/` | you | (retired scripts, backups, old test data — not used) |

---

# Part 5 — Where the pricing and phone-number work fits

**Found so far (863 URLs, full site):** 229 pages carry a price signal; 98 carry living-cost pricing (rent, community fee, care level) — 14 pages and 84 blogs. Most blog price mentions are on blogs with little traffic. **Scale note:** about 55 of those 84 living-cost blogs are the stale \"Featured Apartment of the Month\"-style posts (matched by URL/title pattern, so approximate), which are being cut entirely; roughly 29 living-cost blogs would remain, mostly Parkside View updates. Expect the keeper-scoped pricing worklist to be much smaller than the full-site numbers.

| What | Where | Status |
|---|---|---|
| Scan the full site for `$` and tag mentions | Phase 1, step 3 `price-scan` | **built** |
| Compare with traffic and age; filter by tag, views, kept | Phase 1 `report` (Price Mentions tab, dashboard filters) | **built** |
| Keeper-only worklist for the final keeper list | Phase 1, after Gate 1 `price-keepers` | **built** |
| **Remove prices + add "for pricing…" line linking to a central pricing page** | Phase 2c, after `enhance` and **before** `schema`, as a deterministic (non-LLM) step on `rewritten_content`; for blogs, before they are posted | **not built** |
| Stop the rewrite from re-adding prices | `6_rewrite_pages.py` rules ("preserve … pricing"), `6c_prep_pages.py` page-type notes | **not changed** |

The removal step would be driven by a rule file (key, URL, what to remove, how to replace it, where to add the pricing line), with a dry-run diff per page and a review list for sentences that can't be cleanly cut.

## Phone numbers

**Found so far (2026-11-20 crawl):** 430 of 863 pages contain a phone number (53 pages, 377 blogs): 708 mentions of 49 distinct numbers. The main number (253-752-6621) is on 140 pages. Some numbers differ by a digit (253-756-6219 vs 253-752-6219), which may be typos or two lines. **Against the known-numbers sheet (20 tracked numbers forwarding to 253-752-6621, one to 253-756-6251):** only 5 tracked numbers appear in page text; **42 of the 49 numbers are UNKNOWN** — 455 mentions on 268 pages (e.g. 253-756-6219 on 74 pages, 253-756-0601 on 66) — so there is a call list to work through.

| What | Where | Status |
|---|---|---|
| Find every number in page content, with ±10 words of context | Phase 1, step 3b `phone-scan` | **built** |
| Phone Numbers tab in the audit workbook | Phase 1 `report` | **built** |
| Keeper-only phone list | `phone-keepers` after Gate 1 | **built** |
| **Replace old numbers with new numbers, 1:1, during the rewrite** | Phase 2c — inside the rewrite steps (`rewrite-pages`, `rewrite-blogs`, `combine`, `pdf`) | **NOT BUILT — planned** |

**Planned replacement step (to be built):** the rewrite phase needs a deterministic old→new substitution so the LLM never has to guess a phone number. Intended design:
- A mapping file keyed on the normalized old number (start from `output/02_phone_numbers.csv`, filling in its **New Number (edit me)** column), plus a note column for numbers that should be removed or reviewed instead of swapped.
- Apply it **after** the LLM writes the content and before posting (so the model cannot reintroduce a number), matching every written format of the old number (`(253) 752-6621`, `253.752.6621`, `253-752-6621`, `+1 …`), and also inside `tel:` hrefs in the generated blocks.
- Pass the mapping to the model as well ("use only these phone numbers") so the prose reads naturally, then verify afterwards that no old number survives — the same dry-run diff + review list as the pricing step.
- Anything in the mapping marked remove/review goes to a manual list rather than being edited.

---

# Part 6 — Truncation and limits (things that can silently cut content)

| Limit | Where | Effect |
|---|---|---|
| 32,000 chars | `5_report.py` Page Content tab | Body text is cut in the Excel/CSV that `6c_prep_*` and `6_rewrite_pages` read |
| 3,000 words | `6_rewrite.py`, `6_rewrite_pages.py` | Source cut before the LLM sees it |
| 1,800 words / member | `6c_combine.py` | Same, per merged post |
| 4,096 output tokens | `config.LLM_MAX_TOKENS` | A long rewrite can be cut mid-block; nothing checks the stop reason, and `validate_content` only checks for some blocks and >20 words |
| 8,000 words | `6d_pdf_pages.py` | PDF text cut |
| 10,000 chars | dashboard drawer | View only; does not affect migration |

On the audited site: 4 pages exceed the 32K cut, 9 exceed the 3,000-word cut, and 12 exceed ~2,000 words (the practical output limit). Most are lists (awards, testimonials, Q&A).

**Which limit actually bites:** 32,000 characters is about 5,000 words, and the rewrite cuts the source at 3,000 words (~17K characters) first, so the Excel/CSV cut never changes what the LLM sees on the rewrite path. (`6_rewrite.py` and `6c_combine.py` also prefer the live page text over the CSV body.) The limits that matter are the 3,000-word input cap and the 4,096-token output cap. `validate_content` does not detect a cut-off reply: a response cut mid-list passes as valid (verified).

**Extended-cap list:** `data/02_extended_caps.json` (and `output/02_extended_cap_pages.csv`) lists the 12 pages that need more than the defaults, with a suggested input cap, an estimated output size and a strategy (`single_call_raise_cap` for 4 pages, `chunk_or_manual` for 8). Two pages have a **price past the 3,000-word cutoff**: `/living-options-overview/were-expanding/parkside-view-q-a` (2 of 10 mentions) and `/community/meet-our-residents/testimonials` (1 of 1). The two 27,591-word pages (`/join-our-team/award-winners` and `.../making-a-difference-recipients`) have identical text. **The keeper list decides what is in the pipeline; this list never does.** It is lookup-only (the JSON carries a `_note` saying so): a rewrite step may look up a URL it is already processing to get a bigger cap, and must never iterate the list to find pages to process. Run `price-keepers` (or `2b_price_scan.py --keepers`) to mark each row keeper / non-keeper and to write keeper-only copies (`data/02_extended_caps_keepers.json`, `output/02_extended_cap_keepers.csv`). **Nothing reads the list yet** — the rewrite steps still use fixed caps; wiring them to it is a planned change to existing code (per-URL `max_input_words` / `max_tokens`).

---

# What has actually been run

- **Phase 1** has been run in full on the live site this month (crawl, extract, price-scan, GA4 merge, similarity, report). 863 URLs.
- **Phases 2a–3** were run earlier on a smaller, earlier version of the site (per `RUNBOOK.md`) and, in this session, only as a one-page smoke test (`living-options-overview` → `ftj4.local` page 2744). **Gate 1 has not been done for the current crawl**, so none of the six CSVs exist yet.
- **Not verified in this write-up:** the internals of the review HTML tools, Phoso, and the WP upload code paths — described from their docstrings and structure, not by running them.
- **Known open items:** see Part 7 and `ROADMAP.md`.

---

# Part 7 — Design decisions confirmed by the owner (2026-11-20) and open items

**Deliberate design (not mistakes):**
- **Short runs on purpose.** The stop-and-go structure (build → short run → review results → adjust → short run) exists because long unattended runs produced worse content, especially for page and blog writing. Keep it that way. `config.PHASE2_LIMIT = 3` (default `--limit` for `6_rewrite.py` and `6c_combine.py`; also recorded in `RUNBOOK.md`) stays on until every stage has been verified; `run.py` should show a loud reminder when the limiter is active.
- **Two content pipelines.** Pages: `6_rewrite_pages` → `enhance` → `schema` → `upload_pages`. Blogs: `6c_combine` / `6_rewrite`, posted directly as WP *posts*. Evidence for the split in the code: `upload_pages.py` only calls the `/pages` endpoint; `inject_schema.py`'s slug map lists page slugs (FAQ, event, living-option pages); `ai_enhance_pages.py` reads the page folder and its prompt says "optimize a WordPress **page**" with page-type rules. `archive/fix_blog_post_type.py.txt` records an earlier mix-up where blogs were posted as pages.
- **The AI-answer intro is `enhance`.** `ai_enhance_pages.py` is the module that adds a question-style H1 and a short direct-answer paragraph (class `ai-summary`, ≤60 words) for ChatGPT / Perplexity / AI Overviews. It is the only such module in the repo. The rewrite prompt tells the model *not* to include a page-title H1 (the theme renders it), and `enhance` then adds a level-1 heading, so pages can end up with two H1s. **Double-H1 gate (built):** `ai_enhance_pages.py` and `upload_pages.py` count `<h1>` in each page's content (`rewrite_utils.count_h1`). Two or more in the content is flagged per page as a definite problem. One in the content is flagged in a summary when `config.THEME_RENDERS_TITLE_H1` is `True` (the default assumption: the theme renders the page title as an H1) — meaning those pages will show two. Whether the *rendered* page really has two depends on the new theme and can only be confirmed in WordPress (view source: exactly one `<h1>`); the gate ends with that reminder. Set the flag to `False` if the new theme does not render the title as an h1. The gate warns; it does not change content.
- **No auto-publish.** Everything posts as a draft (`PHASE2_POST_STATUS = "draft"`); drafts are published manually after human review and adjustment.
- **Redirects fall back to the site/blog home.** Fewer pages will exist after migration, so there is no 1:1 map; `update_slugs.py --fallback-redirects` sends unmapped old URLs to the blog home (posts) or site home (pages). The review tool's archive output (`06c_archive.csv`, with "keep best" survivors) and `06c_archive_blogs.json` are not read by any script; use them for a manual redirect pass if wanted.
  - **What the survivor lists are:** for each cluster marked `archive_keep_best`, one post is kept (it goes on to a solo rewrite) and the rest are archived with `survivor_url` set (`06c_archive.csv` columns: old_url, cluster_id, survivor_url, redirect_type 301; `06c_archive_blogs.json` entries with `reason: template-batch` carry `survivor_url`). `archive_all` clusters have no survivor.
  - **Scale on the 2026-11-20 crawl (estimate; `6c_group` not run yet):** 44 of 106 similarity clusters (121 URLs) look like templated series. The biggest, the 25-post "Featured Apartment of the Month" cluster, is stale and **is being cut entirely (owner decision, 2026-11-20)**, so those posts are not in play and need no survivor or redirect target. The survivor redirect matters for the other similar-blog clusters where one post is kept and the rest are tossed (e.g. the Senior University and Save the Date series); how many that is will be clear once `6c_group` / `prep-blogs` are re-run on the keeper decisions.
  - **If wired:** `update_slugs --redirects` would add archived old URL → the survivor's *new* URL (looked up through the solo list / decisions, since the survivor is itself rewritten under a new slug) and add them to the "decided" set so `--fallback-redirects` skips them. Fallback to blog/site home stays for everything else. **Approved in principle by the owner (2026-11-20); not built** — it reads the Phase 2a decisions files, so build it once those exist.
- **Decision files.** `06c_decisions_pages.json` (page engine) and `06c_decisions_blogs.json` (blog engine) are per type. `06c_decisions.json` (no suffix) is the cluster-review tool's export: same structure as the blogs file, covers any type, and is passed to `6c_combine.py` with `--decisions`. Which one is authoritative for blogs will be decided after Phase 2a has been re-run.

**Before the next full run (models and keys — it has been about half a year):**
- **Secrets** go in `.env` (git-ignored; template `.env.example`): `ANTHROPIC_API_KEY`, `DEEPSEEK_API_KEY`, `MISTRAL_API_KEY`, `WP_APP_PASSWORD`, `OLD_WP_APP_PASSWORD`, `NEW_WP_APP_PASSWORD`, and the `WP_USE_AUTH` switch. `config.py` reads them with `os.environ.get`; nothing secret should be written into `config.py`.
- **Model names and routing** are in `config.py`: `ANTHROPIC_MODEL` (currently `claude-sonnet-4-6`), `OPENAI_PROVIDERS` (DeepSeek `deepseek-chat`, Mistral `mistral-large-latest`, with their URLs), and `LLM_TASKS` (provider per task: rewrite, enhance, slug, classify). `LLM_MAX_TOKENS` and `LLM_TEMPERATURE` are there too. The Anthropic key flagged in `ROADMAP.md` as previously exposed should be rotated.
- **Things to fix while updating:** (1) *done 2026-11-20:* saved JSONs (`6_rewrite`, `6_rewrite_pages`, `6c_combine`, `6d_pdf_pages`) now record the model that actually ran as `model` plus a `provider` field, and log lines print `provider/model` (`rewrite_utils.active_llm()`); older JSONs still carry the wrong name; (2) `ai_enhance_pages.py` exits if `ANTHROPIC_API_KEY` is empty even when `enhance` is routed to DeepSeek, and carries an unused hard-coded `MODEL = "claude-sonnet-4-20250514"`; (3) check DeepSeek's current `max_tokens` limit for whatever model name replaces `deepseek-chat` before raising any cap.

**Adapting to the third-party theme (expect changes):** the `ftj-*` class names and block patterns are hard-coded in several places, so the new theme's class names and blocks will need to be reflected there: `6_rewrite_pages.py` (system prompt: block/class reference and rules, 14 mentions), `rewrite_utils.py` (block reference and bio markup, 7), `6c_prep_pages.py` (per-page-type CSS classes, extra blocks, layout notes, 15), and `ai_enhance_pages.py` (the `ai-summary` class). `6c_prep_pages.py` also reads optional theme files from `data/` (`additional_css.txt`, `theme.json`, `style.css`, `functions.php`) as prompt context; replacing those with the new theme's files is the cheapest first step.

**Planned, not built:** pricing removal + "for pricing…" line with a link to the central pricing page (Part 5); phone-number 1:1 replacement in the rewrite phase (Part 5); per-URL extended caps wired into the rewrite steps and a stop-reason check for cut-off replies (Part 6); a loud limiter warning in `run.py`; provider failover (`ROADMAP.md`).
