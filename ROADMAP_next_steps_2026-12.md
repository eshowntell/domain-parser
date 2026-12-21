# Project roadmap: franketobeyjones.com migration

Written 2026-12-15. Beta site: `http://ftj2027.local`. Alpha (old content mirror): `http://alpha.local`. Live: `franketobeyjones.com`.
The agency receives the whole transferred site and will keep our `ftj-sidebar-bridge` plugin.

## Where we are

The new theme (Franke Tobey Jones 2026, by IlluminAge) is installed. One test page (Lillian Pratt Assisted Living, draft ID 30)
goes through the whole page pipeline and looks right: theme styling, pricing replaced by buttons, Roobrik survey embedded,
sidebar boxes, Schedule a Tour button, Additional Resources and badge in the sidebar. Alt-text gates and a caption bake-off are
built. Nothing has been run at scale.

**Update 2026-12-17:** the test page now has the full layout: tan sidebar panel, album full width below, text flowing under a short
sidebar, lists split at the sidebar edge, image beside text, pricing section replaced by a sidebar button, links carried through,
image-first opening. Prep-phase data (keepers, remap, money plan, text edits, PDF decisions) is in `prep-phase-data-output/` and the scripts read it from there.
See "Done 2026-12-17" at the end.

## Phase tracker and dress rehearsal

These now live in **`PHASES.md`**, which follows the real pipeline (`python run.py`) and tracks which phases are verified. This file keeps
the working task lists below.

## Order of work

### Phase 1: pages on the new theme (in progress)
Prove the page pipeline end to end on a few more page types, then the media step.
- [x] Captioner bake-off on the Tower, pick the model (see `HANDOFF_captioner_bakeoff.md`)
- [x] Media chain on the test page: reconcile (direct, no Phoso), upload, swap image URLs in the page (992 images uploaded; alpha-only images and resized variants resolve automatically)
- [x] Gallery: built from the media discovery data as one gallery block in a `below` sidebar-bridge position (full width under content and sidebar)
- [x] Link targets: links stay in the extract as `[text](url)`, 1:1 check after the rewrite (`link_tools.py`), dropped links come back as a Related links button row, per-page inventory (`7a_link_inventory.py`), links to PDFs marked Drop are removed (text kept)
- [ ] Layout vocabulary for prompts: the page rewrite uses only plain text blocks so far. Teach it columns, media-and-text, tan bands, details/FAQ blocks, using the theme's real classes
- [x] A rule for which buttons go in the sidebar (Schedule a Tour group; a short "Pricing" section becomes a sidebar button; award badge always last)
- [ ] Try 2 or 3 other page types (plain info page, a page with a table, a page with no sidebar needs)
- [ ] Featured image / hero: staging shows no hero image on this page; decide the rule for migrated pages (started: a page that opens with one paragraph then one image gets the image first; AI enhancement will put its question and answer above it)
- [ ] PDF stage: reads `ftj_pdf_decisions.csv` (28 carry-over PDFs). The 7 local price sheets are NOT built by it any more (see `6f_price_pages.py`, done). Still to run: the 28 carry-over PDFs (dry run, then `--post` as drafts); image-placeholder block and publish gate still to decide
- [x] Page policy decided 2026-12-17: pages are EDITED, not rewritten (`PAGE_MODE = "edit"` in `config.py`; blogs keep free rewriting). The model only lays the source text out in blocks; `page_fidelity.py` then puts the source's words back for anything reworded, removes invented sentences, puts back left-out ones, and holds a page that still differs (`PAGE_HOLD_ON_FIDELITY`; `--post` skips it). Test on the 6 saved pages: all PASS (130/130 FAQ sentences verbatim). Still to try: other page types (plain info, table, no-sidebar) and links inside paragraphs (those are left to the gate)
- [ ] Pricing removal and phone-number replacement (planned earlier, see project memory)

### Phase 2: blogs, the same way
- [ ] Blog template: posts use the 70% column with the sidebar (categories, archives)
- [ ] Blog rewrite prompts, dates, grading, merges of near-duplicate posts (branch `blog-dates-and-grading` already has the date and grading work)
- [ ] Blog images through the media chain
- [ ] 11 `bold-timeline` posts that the Roobrik scan could not reach (check them by hand)

### Phase 3: verify keepers, redirects, blog rewrites and merges
- [x] Exports: `ftj_keeper_list.csv`, `ftj_decisions.csv`, `ftj_remap_map.csv`, `ftj_money_plan.csv`, `ftj_text_edits.csv`, `ftj_pdf_decisions.csv` are in `prep-phase-data-output/` (scripts look there; a copy in the project root wins). Re-export money plan and text edits after the latest remap changes. (`ftj_site_audit_image_urls.csv` for the keeper-list media route is still not exported)
- [ ] Finish the keepers list in the Remap Helper: kept pages, new paths, page-needed rows (including the eight pricing pages), money plan
- [x] Redirect list built: `python 7c_redirects.py` -> `output/07_redirects.htaccess` and `.csv` (exact-match rules: moved pages, chosen targets, blogs to the blog index, other pages to the nearest kept or stub parent, else home). Review the 29 that go to home
- [ ] Install the redirects at go-live (nothing in the repo reads them; use the generated file, not the dashboard's `ftj_redirects.htaccess`, which uses prefix-matching `Redirect`)
- [x] Run the link scan: `python 7_link_scan.py` (134 links to update on 37 pages, 73 links to dismissed pages; point those at final pages). Still to do: a hyperlink walk test at the end of the build
- [ ] Spot-check blog rewrites and merges

### Checkpoint: see where we are
The best big review point. Expect new work to surface here. Before the big run, also settle:
- [x] ACF Pro: installed on ftj2027 by copying the plugin from ftj-5 (v6.8.11), active, all 10 `acf/*` blocks registered; no key needed on localhost. "Show in REST API" setting: still waiting on the agency's reply. With Pro, the hero image and header rows work and the sidebar plugin could be swapped for the theme's own sidebar rows (or kept)
- [x] Phoso caption-everything fix: dropped (its code was copied and integrated here; another LLM does the captions)
- [ ] Move the `ftj-button-grid` CSS from Customizer Additional CSS into the plugin so it ships with the blocks
- [ ] Agency handoff notes: plugin, widgets (green and tan boxes), Additional CSS, the theme's `is_favicon` warning, that the agency's own staging still has the old tan-box layout
- [ ] Clean up stale docs: `PIPELINE.md` still says `ftj4.local` and `E:\image_sorter` in places

### Phase 4: menus and site chrome (after the keepers and redirects are final)
Menus are site data, not part of the theme, so the beta site has none right now (checked: 0 menus). The theme registers four
spots: **Primary**, **Utility**, **Legal**, **Services**. Plan:
1. Take the structure from the old site's navigation and the labels from staging (Primary: Home, About Us, Join Our Team,
   Living Options, Lifestyle, Community, Give/Volunteer, Senior Center, Contact; Utility: the Availability and Schedule a Tour buttons, to confirm).
2. Build each menu by script through the REST API (`menus`, `menu-items`) from the final remap, so every item points at its new path, with parents and sub-menus.
3. Assign the menus to their locations.
4. Run the link scan to confirm none of the items 404.
5. Set the logo in Customizer (the theme reads the `logo` setting) and configure Max Mega Menu for the Primary location.
6. Do not import staging's menus: that pulls in staging pages and links the menus to staging IDs and paths.

Also in this phase: footer menus (Legal, Services), the header buttons, the accessibility widgets on the right, favicon.

### Phase 5: the big run
Page and blog rewrites at scale (short runs with review in between, as before: no removed limiters or gates), media with the chosen
captioner, upload as drafts, link scan, redirects, schema and meta. Then the agency review.

## Open questions
- **Retired facts:** the Memory Care $5,000 community fee is gone. What rule finds and removes statements that are no longer true (this one, and others we do not know about yet)? See `PHASES.md`, phase 2c.
- **Price safety net:** should a page that still contains a dollar amount be held back from upload, and should the rewrite refuse a page with `$` that has no money plan?
- **Missing parent pages at upload:** create stubs from `target_path`, or require the page-needed rows first?
- Where should the Subscribe and Contact Us sidebar buttons really point? (set to `/contact/sign-up-for-updates/` and `/contact/request-info/`; check on the live site)
- Should the Roobrik survey stay on every page that has it (23 pages), or only on selected ones?
- Local model (Ollama) versus DeepSeek for the alt-text and rewrite steps?

## ACF Pro (added 2026-12-16)
- 2026-12-17: ACF Pro is installed and active on ftj2027.local (copied from ftj-5; the free plugin was removed). It works without entering a key. Our `ftj-sidebar-bridge`
  plugin stays active alongside it for now (decided: leave it; replacing it with the theme's Sidebar Options repeater is possible later).
- **Before transferring the localhost site to the live site repo: remove the borrowed Pro licence/activation and activate our own.** Do not carry the work key over.
- Done: the "below content" position exists in the sidebar bridge (album).

## Done 2026-12-17
- **Media:** `phoso_bridge --reconcile --direct` bins small images in `media_cull_bin/` (log `data/06_media_culled.json`) instead of dropping them; `MEDIA_KEEP_SMALL` exempts the two footer badges, which are uploaded.
- **Sidebar bridge plugin** (`wp-plugins/ftj-sidebar-bridge`, copy to the Local site's plugins folder after every change): `below` position, tan panel, text flows under a short sidebar, lists split at the sidebar edge, lone images beside text, centred single photos, badge centred.
- **Rewrite:** link carrying and 1:1 check, Related links buttons, pricing section to a sidebar button, badge restore, image-first opening, alpha image variants resolve to uploaded copies, money-edit matching tolerates phone-number and spacing differences.
- **Prep data wiring:** scripts read `prep-phase-data-output/`; the remap loader survives a lost or sorted header; target paths are cleaned (`//`, `.pdf`).
- **Reports:** `7b_dropped_pdf_links.py` (kept pages that link to a dropped PDF; 130 links on 34 pages), `7c_redirects.py`.

- **Price pages:** `6f_price_pages.py` builds the 7 `/pricing/*-2027` pages with no AI, from hand-transcribed specs (`price-pages/price_sheets.json`) checked against the PDF text; posted as drafts (IDs 1047-1053, parent `/pricing` 1046) with question titles. Re-run updates in place. Bristol View has no photo yet.
- **Page fidelity gate (warn-only):** `page_fidelity.py`, wired into `6_rewrite_pages.py`; compares the model's output with the text it was given (approved edits already applied) and flags added/dropped/reworded sentences and any number, phone, e-mail or name that appears or disappears. Result saved in the page JSON (`fidelity`) and `data/06_fidelity/`. First run on 6 test pages: 1 PASS, 3 MEDIUM, 2 HIGH (Memory Care lost old prices; Proctor "9" spelled "nine"). Blogs are not checked.
- **PDF stage:** local price sheets skip the AI rewrite, snapshot images and PDF upload (`PDF_UPLOAD_LOCAL`, `PDF_EXTRACT_IMAGES_LOCAL`, `PDF_PAGE_IMAGES` in `config.py`).

## Still open after 2026-12-17
- Price pages: you review them in the browser (columns just tightened); Bristol View photo; run the 28 carry-over PDFs through the PDF stage.
- Pages not kept (non-blog) redirect list for review: `output/07_redirects_pages_not_kept.csv` (69 rows; 29 go to home)
- Decide the page-rewrite policy after reading the fidelity flags (hold HIGH pages? verbatim mode?). Memory Care page source also carries old PHP warnings (not a keeper).
- Footer: not built (badges are in the media library).
- Skilled Nursing text edit: replace the pricing paragraph with the button (find text agreed, not yet entered in the dashboard); re-export the money plan and text edits.
- A floor-plan page is planned; the floor-plan PDFs are marked Drop and their links are stripped until then.
- Dashboard state lives in the browser: `output/dashboard_fixes.js` applies the PDF Drop marks and path fixes; page-needed entries without a PDF source (e.g. `/pricing`) are not exported by the dashboard.
- Check the layout on a blog post and a short page; widen the tan panel to posts if wanted.
- Commit state: pushed on branch `media-qwen-alt-db`; `dev-II/`, `project-log/` and `prep-phase-data-output/` are untracked (not committed).
