# Phases and verification tracker

Started 2026-12-15. This is the one place that tracks **which phases of the pipeline have been checked**.
It follows the real pipeline (`python run.py` lists every step; `PIPELINE.md` explains each one) and adds the theme work done since.
When a phase's checks are all ticked, mark it **verified** with the date and how. The final gate is the dress rehearsal at the end.

**Status words**
- **not run**: nothing has been run for this on the current plan
- **ran**: the step has been run and its output exists, but nobody has checked the output against the new theme
- **built**: code exists and has been tried on the one test page, not more
- **verified**: every check below is ticked, with a date

Status below is my reading of the files in `data/` and `output/` and of what we did in the December sessions. Correct anything that is wrong.

---

## Cleared so far (as of 2026-12-23)

**This table is the current status.** The phase sections below keep the detailed checks; where an older status line there disagrees, this table wins.
"Sampled" means it works on a few items that were looked at, not that it has been run across the site.

| Stage | Status | What is left |
|---|---|---|
| Setup | done | ACF Pro is a borrowed licence copy: replace or remove before handoff |
| Audit and keeper decisions | exports in `prep-phase-data-output/`; the dashboard is the source of truth | phone replacement rule; `price-keepers` and `phone-keepers` checks |
| Keeper loading (pages) | built: 142 kept pages load from the navigation map (`--list` to see them) | 20 of them have under 40 words of text (forms, video, hub pages): check how they come out |
| Stubs and planned addresses | done: STUB at every planned address; filling in place tested on one page | |
| Pages | sampled | more table, list and no-sidebar pages; most kept pages not run |
| "Page needed" entries with no source | stubs only | no way to build them yet |
| Price pages | 7 drafts | check prices against the PDFs before publishing |
| Blogs | 20 of 49 posted as drafts | the other 29; 11 `bold-timeline` posts by hand |
| Merges (`combine`) | not run; no two kept posts share a cluster | |
| PDF pages | sampled: 6 drafts; 10 download-only files in the library | 22 still to run; read each once |
| Media | site media uploaded; re-runs do not duplicate | alt text on newer uploads is a placeholder |
| Embedded videos (pages) | built (`videos.py`), tested on Virtual Tours; 22 kept pages have 132 videos | blog posts not checked |
| Embeds (Roobrik) | one page | check the other survey pages |
| Retired facts, leftover prices | not built | a rule, and a hold for a leftover dollar amount |
| Internal links | cleared for the pipeline: `7f_link_rewrite.py` applied to all built drafts, runs in the `content` sequence, also copies linked PDFs | walk every link once keepers and mappings are final; 3 old addresses unmapped; not yet seen in a full run |
| Redirects | tested on ftj2027 with the Redirection plugin (`7i_load_redirects.py`) | 6 targets not built yet; reload after mappings are final |
| Yoast carry-over | list, drafts and write step built; three items written | review `output/08_yoast.csv`, then `python run.py yoast-write` |
| Run prep (reset to STUBs) | written, dry run only | clone first, then `run_prep.py --apply --cloned` |
| Enhance | on hold until blogs are happy | compare live, converted and enhanced |
| Schema | old hand-written blocks carried over (`8d_schema_carry.py`), in the `content` sequence | check `output/08_schema_review.csv`; set Yoast Site representation |
| Footer | built by hand (2026-12-28) | |
| Menus, homepage | not built | |

## Phase 0: Setup
`config.py`, `.env` (sites, credentials, LLM provider). **Status: done, re-checked 2026-12-15.**
- [x] `SITE_URL` = `http://alpha.local` (old content mirror), `NEW_SITE_URL` = `http://ftj2027.local`, user `erik`, application password in `.env`
- [x] Theme "Franke Tobey Jones 2026" installed and active on beta; ACF (free), Max Mega Menu, Yoast, Font Awesome active
- [ ] ACF Pro and the "Show in REST API" setting on the theme's Sidebar Options group: **waiting on the agency**
- [ ] Beta logo (Customizer `logo` setting) and menus: **phase 4**

## Phase 1: Audit
Run steps: `crawl` `extract` `price-scan` `ai-errors` `ga4` `phone-scan` `similarity` `report`. Scripts `1_crawl.py` `2_extract.py` `2b_price_scan.py` `2e_ai_errors.py` `3_ga4_merge.py` `2d_phone_scan.py` `4_similarity.py` `5_report.py`.
**Status: in process.** The code has run (outputs in `data/` and `output/ftj_site_audit.html`, 864 pages extracted from alpha), but the phase is not complete: Gate 1 below is still open. These outputs, including the dashboard HTML and the CSVs, are still in use and stay in `data/` and `output/`; move them to the project repo when the phase is complete.
- [ ] The extract covers what the new pages need. Known gaps: link targets (`href`s), gallery photos, script embeds. See "Theme work" in phase 2c
- [ ] Page counts in the dashboard match the live site's sitemap
- [ ] Prices and phone numbers are found on the pages that have them (spot-check 5 pages)

### Gate 1: keeper decisions (`review-audit`, manual)
In the dashboard: Keep / Dismiss, new paths, page-needed rows, redirects. Export the CSVs. Also home of the **money plan** (Remap Helper money column, Text edits tab) built this month.
**Status: in progress. The Friday exports are not in the project root yet.**
- [ ] `ftj_keeper_list.csv`, `ftj_decisions.csv`, `ftj_remap_map.csv` (and `ftj_site_audit_image_urls.csv`) exported to the project root
- [ ] Every kept page has a new path; page-needed rows done, including the eight pricing pages (`/pricing`, `/pricing/bristol-view-2027`, and so on)
- [ ] Every not-kept page has a redirect target or an explicit "none"
- [ ] Money plan: every kept page with `$` has a plan (edit / link to pricing / keep); `python 6e_money_worklist.py --compile-pairs` run
- [ ] Run `price-keepers`, `phone-keepers`, `link-scan` (`7_link_scan.py`); no broken internal links
- [ ] Phone numbers: decide the replacement rule (planned, not built)

## Phase 2a: Decide
Run steps: `group` `review-groups` (manual) `prep-blogs` `prep-pages`. Scripts `6c_group.py` `6c_prep_blogs.py` `6c_prep_pages.py` `6c_combine.py` `6c_stamp_targets.py`.
**Status: group ran; `prep-pages` and `prep-blogs` not run for real.** The current `data/06c_decisions_pages.json` is a hand-made one-page test; a real `prep-pages` run overwrites it.
- [ ] Clusters reviewed; merge decisions exported (`06c_decisions.json`)
- [ ] `prep-pages` run on the keepers: page types, layout hints and slugs make sense; **its class hints and prompts still point at the old `ftj-*` classes and must be changed to the theme's classes** (a theme task, see 2c)
- [ ] `prep-blogs` run: solo posts and merge groups listed
- [ ] `6c_stamp_targets.py` run: new paths stamped on the decisions

## Phase 2b: Media
Run steps: `media-download` `manifest` `run-phoso` (manual) `reconcile` `reconcile-report` `review-media` (manual) `media-upload-dry` `media-upload`. Scripts `6b_media.py` `6b_media_page.py` `phoso_bridge.py` `media_gates.py` and the external Phoso app (`F:\phoso`).
**Status: built, tested on one page's 7 and 45 images in simulation. Phoso itself has not been run. Nothing uploaded.**
- [ ] Captioner chosen (the bake-off on the Tower: `HANDOFF_captioner_bakeoff.md`)
- [ ] Phoso runs from `python main.py` in Python 3.11 with CUDA, `pyexiv2` installed, and the "caption every image" setting restored (missing today)
- [ ] One page end to end: download, Phoso, reconcile, upload to beta's library with alt text, page rewritten to use the new image URLs
- [ ] Alt-text gate and spelling gate behave on the report (kept, rejected, fixed all visible)
- [ ] Gallery handled (the Lillian Pratt page has a 44-photo gallery the extract does not list)
- [ ] The keeper-list route (`6b_media.py`) run for the rest of the keepers, once the exports exist

## Phase 2c: Content
Run steps: `combine` `rewrite-blogs` `rewrite-pages` `pdf` `enhance`. Scripts `6_rewrite_pages.py` `6_rewrite.py` `6c_combine.py` `6d_pdf_pages.py` `ai_enhance_pages.py` `upload_pages.py`.
**Status: see "Cleared so far" above.** Pages are edited, not rewritten (`PAGE_MODE = "edit"`); the fidelity gate holds pages that differ.
The prompts and page types still describe a theme we did not get; see `THEME_MISMATCHES.md` for the full list (the `ftj-*` classes, the colors, the page types, the pricing and quiz instructions) and the decisions it needs.

### Pages
- [x] One page (Lillian Pratt Assisted Living) rewritten, uploaded as a draft, and looks right in preview: theme styling, one H1 (the theme's), sidebar, buttons
- [ ] Layout vocabulary in the prompts, using the theme's real classes and block styles (`has-dark-green-color`, `is-style-arrowed`, Media & Text, Details). Work list in `THEME_MISMATCHES.md`
- [ ] Each page type in `6c_prep_pages.py` adapted to the theme (living-option, pricing, team, faq, quiz, contact, community, list, generic)
- [x] H1 and heading plan decided 2026-12-15: the theme's title stays the one H1; `enhance` adds an **H2** question and a short answer under it; sections are H2, sub-points H3. Applied in `ai_enhance_pages.py` and all four prompts; tried on the test page (one H2, no H1)
- [x] Theme vocabulary (`theme_vocab.py`, `theme_vocab.json`) read from the theme and used by the prompts; retired `ftj-*` classes and the wrong colors removed from the prompts and `PAGE_TYPE_CONFIG`
- [x] Theme lint (`theme_lint.py`): runs after each rewrite and warns at upload; flags retired classes, off-palette colors, unknown blocks, H1, leftover prices and tokens
- [ ] Lint run across 3+ page types; fix whatever it finds
- [x] Link targets carried through the extract and rewrite (2026-12-17: `link_tools.py`, links kept inline as [text](href), 1:1 link check per page, badge re-linked; per-page inventory `7a_link_inventory.py`)
- [ ] A rule for which buttons go in the sidebar (today the page's note decides)
- [ ] Featured image / hero rule for migrated pages
- [ ] 3+ more page types look right (see the rehearsal list). **First 5 tried 2026-12-15** (memory care, FAQ, management team, downsize quiz, Proctor District): all rewrote, uploaded as drafts (IDs 32 to 36), no lint errors, no H1; 4 viewed in the browser. Open items from that run are the next five lines
- [ ] **Retired facts rule (new).** The Memory Care $5,000 community fee has been dropped, so every mention must go, not just be reworded. 25 extracted pages mention "community fee"; the 4 about memory care are `/living-options/memory-care`, `/living-options/memory-care/ftj-care-center`, the blog post comparing assisted living, memory care and skilled nursing, and `/an-extraordinary-14000-savings-opportunity-for-memory-care` (a promotion, probably outdated as a whole). Assisted-living and independent-living fees are not dropped; those go through the pricing-button process. Idea for the rule: a list in `config.py` of retired facts (what to match, which service line it applies to, what to do: remove the sentence or the page) that is (a) told to the rewrite, (b) checked by `theme_lint.py`, and (c) used to flag the pages to review. Needs a decision on how to find other facts that are no longer true
- [ ] **Price safety net.** With no money-plan entry for a page, a price survives the rewrite (Memory Care kept "$5,000"). The prompt's "do not write prices" is not enough on its own. Decide: make the lint's dollar-amount warning an error that holds the page back from upload, and/or refuse to rewrite a page with `$` that has no plan. (The lint also cannot tell a historical amount, like "$2.65 in his pocket" on the Proctor District page, from a price)
- [x] Missing parent pages: created as STUBs at the planned addresses (`7e_stubs.py`, `wp_paths.py`, 2026-12-23)
- [ ] **Team page starts at an H3** (a short intro, then the names). Add an H2 (for example "Our leadership team") or build the bio-card pattern
- [ ] **Images on these pages** still point at `alpha.local`; they wait for the media step
- [ ] `enhance` (`ai_enhance_pages.py`): it adds an H1 question and summary. The theme already prints the title as the H1, so check it against the double-H1 gate before it is used. (The test page was uploaded straight from `data/06_pages`, skipping `enhance` and `schema`.)

### Money, embeds and sidebar (built this month, tested on the one page)
- [x] Pricing replaced by pricing-page buttons: `money_edits.py`, `6e_money_worklist.py`
- [x] Roobrik survey embeds from a table (`roobrik_capture.py`, `embeds.py`): 14 widgets on 23 pages; rendered on beta
- [x] Sidebar bridge plugin and layout rules: `wp-plugins/ftj-sidebar-bridge`, `sidebar_layout.py`
- [ ] Same rules checked on 3+ other pages (Roobrik on another page; a page with no sidebar buttons; a page with no Additional Resources)
- [ ] Roobrik table covers all 23 pages (11 `bold-timeline` posts could not be scanned)
- [ ] Button grid CSS moved from Customizer Additional CSS into the plugin

### Homepage (new; manual, not a pipeline step)
The rewrite skips the homepage (`skip-homepage`) because we expected the agency to deliver it. They delivered the theme only, so we build it ourselves. The theme's Home template (`templates/tmpl_home.php`) is a 14-line wrapper around the same interior partial as every other page, and the example homepage you saved is made of core blocks (Cover, Media & Text, Columns, Group).
- [ ] Start from the saved example homepage (`examples-new-theme/`), rebuild its blocks with our real content, and set the page template to Home
- [ ] Hero area: check whether the Home template needs the theme's ACF hero fields (Pro) or can run on blocks
- [ ] Reusable pieces (feature rows, call-to-action bands) saved as patterns in our plugin so they can be reused

### Bio cards (team pages)
- [ ] A bio card pattern (photo, name, title, bio) built from core blocks with a little CSS, in our plugin; used for /about-us/our-team/management/ and the other team pages

### Blogs
- [ ] Post rewrite on the theme's post template (70% column with the sidebar)
- [ ] Dates and grading (branch `blog-dates-and-grading` has this work)
- [ ] Merges: `combine` produces one good post per group and the old URLs redirect
- [ ] Blog images through phase 2b

### PDF pages
- [ ] `pdf` run: PDFs become pages that render in the theme
- [ ] Image placeholder block, list and publish gate (designed, not built)

## Phase 3: Pre-go-live
Run steps: `schema-dry` `schema` `upload-dry` `upload` `redirects` `audit` `fallback` `redirection` `sitemaps` `meta-extract` `meta-prep` `meta-dry` `meta`.
**Status: not run.**
- [ ] Schema JSON-LD injected and valid on the sample pages
- [ ] `upload` posts the schema-stamped pages (drafts); parents before children; no duplicates on re-run (the rewrite stages now fill or update in place, 2026-12-23; `upload_pages.py` not re-checked)
- [ ] Redirect map covers every old URL; `audit` shows no unexplained 404s; `redirection` CSV imports cleanly
- [ ] Yoast metadata extracted from a WXR export and previewed (`meta-dry`)

## Phase 4: Menus and site chrome (new; not in `run.py` yet)
**Status: not started. Beta has no menus and no logo.** (Navigation map export exists.) Needs the final keeper and redirect lists (Gate 1).
Plan: build the four theme menus (Primary, Utility, Legal, Services) by script through the REST API from the final remap, so items point to the new paths; assign them to the theme's locations; set the logo in Customizer; configure Max Mega Menu for Primary.
- [ ] Menu structure taken from the old site's navigation and staging's labels (Primary: Home, About Us, Join Our Team, Living Options, Lifestyle, Community, Give/Volunteer, Senior Center, Contact)
- [ ] Utility menu holds the Availability and Schedule a Tour header buttons (to confirm how the theme styles them)
- [ ] Every menu item resolves (`link-scan`); header, footer and mobile menu look right
- [ ] Do not import staging's menus (they carry staging's page IDs)

## Phase 5: Agency hand-off (new)
**Status: waiting on the agency's reply (ACF Pro and REST setting).**
- [ ] Reply received; decide: keep our `ftj-sidebar-bridge` or switch the sidebar rows to the theme's ACF fields (the agency has said it will keep the plugin; confirm)
- [ ] Hand-off notes: the plugin, the green and tan sidebar widgets (their copy still has the old tan-box layout), Additional CSS, the theme's `is_favicon` warning, documented gates and settings in `config.py`

## Helper scripts (not run.py phases)

Scripts that are not steps in `python run.py` on their own, or that feed a phase from the side. Listed so none is forgotten.

| Script | What it is | Belongs to |
|---|---|---|
| `2b_price_scan.py`, `2d_phone_scan.py`, `2e_ai_errors.py` | Worklists and evidence (prices, phone numbers, which pages AI assistants get wrong) | phase 1, feed Gate 1 |
| `6c_stamp_targets.py` | Turns the dashboard's remap export into new-path lookups | 2a |
| `6e_money_worklist.py`, `money_edits.py` | Money plan and text-edit pairs; the buttons | Gate 1, then 2c |
| `roobrik_capture.py`, `embeds.py` | Survey scripts table and swap | 2c |
| `sidebar_layout.py`, `wp-plugins/ftj-sidebar-bridge` | Sidebar block and the layout rules | 2c |
| `theme_setup_sidebar.py` | Builds the green and tan sidebar boxes on a site | phase 4 / 5 (site setup) |
| `6b_media_page.py`, `media_gates.py`, `media_caption_compare.py`, `media_captioner_bakeoff.py` | One-page media, the alt-text and spelling gates, the caption tests | 2b |
| `inject_schema.py`, `update_slugs.py`, `prep_meta.py`, `apply_meta.py`, `extract_yoast_from_wxr.py` | Schema, slugs, Yoast metadata | phase 3 |
| `upload_pages.py` | Posts the page JSONs to WordPress | 2c and 3 |

## Go-live
Point config at production, deploy, redirects, sitemaps, apply Yoast meta, Search Console. See `RUNBOOK.md` (partly stale).

---

## Dress rehearsal (the gate before the big run)

When every phase above is verified, run the **whole pipeline** from the extract to the upload, as drafts on the beta site, on a **couple of each type**, and check each result by eye and with the link scan:

- a plain information page
- a page with prices (money buttons)
- a page with a Roobrik survey and sidebar boxes
- a page with a gallery
- a PDF-sourced page, with an image placeholder
- a page with a table
- a page with an embedded video
- a pricing landing page that other pages link to
- a blog post with images
- a blog post with a date and category
- a pair of posts that merge (and the redirect from the old URL)
- a page with a long list of links
- a kept page moved to a new path (and its redirect)
- a page with a phone number (the replacement)

Pass means: no stray H1, no `$` left where buttons replace prices, no `alpha.local` URLs in page content, alt text on every image, every internal link resolves, the menus show the page, the redirect works, the sidebar looks right. A failure goes back to its phase, which is re-verified before the rehearsal repeats. Do not start the big run until the rehearsal passes.

## Verification log

| Date | Phase | What was checked | By |
|---|---|---|---|
| 2026-12-15 | 2c Pages | One page in preview against staging (layout, buttons, sidebar, no pricing) | user, from screenshots |
| 2026-12-15 | 2c Embeds | Roobrik survey rendered on beta | Claude, browser pane |
| 2026-12-15 | 2c Pages | 5 more pages (memory care, FAQ, team, quiz, community): lint clean of errors, no H1; memory care, FAQ, team and quiz seen in the browser (accordions, sidebar, full-width survey ok; images not loadable in the pane; a $5,000 fee left on memory care) | Claude, browser pane |
| | | | |

