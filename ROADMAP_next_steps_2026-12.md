# Project roadmap: franketobeyjones.com migration

Written 2026-12-15. Beta site: `http://ftj2027.local`. Alpha (old content mirror): `http://alpha.local`. Live: `franketobeyjones.com`.
The agency receives the whole transferred site and will keep our `ftj-sidebar-bridge` plugin.

## Where we are

The new theme (Franke Tobey Jones 2026, by IlluminAge) is installed. One test page (Lillian Pratt Assisted Living, draft ID 30)
goes through the whole page pipeline and looks right: theme styling, pricing replaced by buttons, Roobrik survey embedded,
sidebar boxes, Schedule a Tour button, Additional Resources and badge in the sidebar. Alt-text gates and a caption bake-off are
built. Nothing has been run at scale.

## Phase tracker and dress rehearsal

These now live in **`PHASES.md`**, which follows the real pipeline (`python run.py`) and tracks which phases are verified. This file keeps
the working task lists below.

## Order of work

### Phase 1: pages on the new theme (in progress)
Prove the page pipeline end to end on a few more page types, then the media step.
- [ ] Captioner bake-off on the Tower, pick the model (see `HANDOFF_captioner_bakeoff.md`)
- [ ] Media chain on the test page: Phoso, reconcile, upload, swap image URLs in the page
- [ ] Gallery: the extract has no gallery data (the Lillian Pratt page has a 44-photo NextGen gallery). The rewrite needs a gallery block
- [ ] Link targets: the extract keeps link text, not `href`s. Carry each link's text and target into the rewrite (the badge lost its link to assistedlivingmagazine.com)
- [ ] Layout vocabulary for prompts: the page rewrite uses only plain text blocks so far. Teach it columns, media-and-text, tan bands, details/FAQ blocks, using the theme's real classes
- [ ] A rule for which buttons go in the sidebar (today only the test page's note does this)
- [ ] Try 2 or 3 other page types (plain info page, a page with a table, a page with no sidebar needs)
- [ ] Featured image / hero: staging shows no hero image on this page; decide the rule for migrated pages
- [ ] PDF stage: image-placeholder block, CSV list and publish gate (designed, not built; see earlier notes: `ftj-image-placeholder`)
- [ ] Pricing removal and phone-number replacement (planned earlier, see project memory)

### Phase 2: blogs, the same way
- [ ] Blog template: posts use the 70% column with the sidebar (categories, archives)
- [ ] Blog rewrite prompts, dates, grading, merges of near-duplicate posts (branch `blog-dates-and-grading` already has the date and grading work)
- [ ] Blog images through the media chain
- [ ] 11 `bold-timeline` posts that the Roobrik scan could not reach (check them by hand)

### Phase 3: verify keepers, redirects, blog rewrites and merges
- [ ] Friday exports into the project root: `ftj_keeper_list.csv`, `ftj_decisions.csv`, `ftj_remap_map.csv` (and `ftj_site_audit_image_urls.csv` for the keeper-list media route)
- [ ] Finish the keepers list in the Remap Helper: kept pages, new paths, page-needed rows (including the eight pricing pages), money plan
- [ ] Finish the redirect list (not-kept pages and where they go)
- [ ] Run the link scan: `python 7_link_scan.py`
- [ ] Spot-check blog rewrites and merges

### Checkpoint: see where we are
The best big review point. Expect new work to surface here. Before the big run, also settle:
- [ ] ACF Pro and the "Show in REST API" setting: waiting on the agency's reply. With Pro, the hero image and header rows work and the sidebar plugin could be swapped for the theme's own sidebar rows (or kept)
- [ ] Phoso: re-apply "caption every image" (it is missing from `F:\phoso\src\florence.py`) unless the new captioner replaces it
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
- 2026-12-17: activate ACF Pro on ftj2027.local with the work licence key, to check the theme's Pro-only fields and blocks (Sidebar Options repeater,
  Hero Option, Global Options, acf/* blocks). Our `ftj-sidebar-bridge` plugin can stay active alongside it for now.
- **Before transferring the localhost site to the live site repo: remove the borrowed Pro licence/activation and activate our own.** Do not carry the work key over.
- Open: build a "below content" position in the sidebar bridge for the full-width album, or use a native ACF block once Pro is in.
