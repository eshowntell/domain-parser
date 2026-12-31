# Review notes, 2026-12-31

From the user's pass through the built drafts. Items 5-16 were applied on 2026-12-31 and await a look at the previews; the rest are open.
`ID` links open previews on `ftj2027` (log in first). "Where" is how the fix survives a rebuild:
**dashboard** = keeper or mapping change; **pipeline** = build step or plugin; **check** = needs an answer first.

## Keep, drop and remap (dashboard)
- [x] 1. (No dashboard change: the old address is the source of /pricing/faq; 34 is a leftover draft.) Drop the old FAQ duplicate [34](http://ftj2027.local/?page_id=34&preview=true); keep [1441](http://ftj2027.local/?page_id=1441&preview=true). Confirmed same text. 34 is not in the navigation map.
- [x] 2. (Dismissed, target /about-us, 2026-12-31.) Management [35](http://ftj2027.local/?page_id=35&preview=true) → About Us [1120](http://ftj2027.local/?page_id=1120&preview=true). Confirmed the old originals match. No built page links to 35 today; redirect and menu need it.
- [ ] 3. Request Info [1413](http://ftj2027.local/?page_id=1413&preview=true) → Contact [1373](http://ftj2027.local/?page_id=1373&preview=true). Confirmed the old originals match.
- [ ] 4. Dining [1431](http://ftj2027.local/?page_id=1431&preview=true) and Lifestyle [1374](http://ftj2027.local/?page_id=1374&preview=true): originals match; keep Dining. **Check:** Dining sits under `/lifestyle/`, so decide Dining's address and what the Lifestyle menu item points to.

## Wording and facts (pipeline)
- [x] 5. Site-wide: `sharris@franketobeyjones.com` → `tdowling@franketobeyjones.com`. Timm Dowling is Director of Philanthropy; Shelley Harris has left. Built drafts with it: [1389](http://ftj2027.local/?page_id=1389&preview=true), [1422](http://ftj2027.local/?page_id=1422&preview=true). The old site has many more mentions, so unbuilt pages need the rule too. Name mentions need reading, not a blind swap (history and donor text may be right as it is).
- [x] 6. Post [1279](http://ftj2027.local/?p=1279&preview=true): replace "Registration is free. Register through the conference event page or call 253-798-4600." with "Check back regularly for more informational events."
- [x] 7. [1129](http://ftj2027.local/?page_id=1129&preview=true): replace the unlinked brochure, rates and calculator lines ("Learn more about our residences…", "For the current FTJ Brochure and Rates click here" twice, "*Rates subject to change…", "Downloadable Budget Calculator…") with the pricing button.

## Layout and images (pipeline)
- [x] 8. [1340](http://ftj2027.local/?page_id=1340&preview=true): remove the blank logo image under the title.
- [x] 9. All "Meet the resident" pages (10 built): main image at 65% of its current size.
- [x] 10. [1052](http://ftj2027.local/?page_id=1052&preview=true) Bristol View prices: add the building picture, like the other price pages.
- [x] 11. [1396](http://ftj2027.local/?page_id=1396&preview=true) Our Story: first image (Franke) 50% smaller so the text moves up.
- [x] 12. [1450](http://ftj2027.local/?page_id=1450&preview=true) Board: alternate text-picture, picture-text down the page.
- [x] 13. [1520](http://ftj2027.local/?page_id=1520&preview=true): try the picture at full width so the text moves down into the empty space.

## Broken or to check
- [x] 14. [1126](http://ftj2027.local/?page_id=1126&preview=true) Location and Map: below the map placeholder the footer is squeezed into a one-letter-wide column. Cause not found yet. The page also gives a second phone number, (253) 256-1172; confirm it.
- [x] 15. [1442](http://ftj2027.local/?page_id=1442&preview=true): the real Roobrik survey draws, so hide the preview-only "widget goes here" box when it does.
- [x] 16. [1490](http://ftj2027.local/?page_id=1490&preview=true) Virtual Tours: two videos are embedded twice (`A4HxAtYGLPw` under Kite Flying and Common Area, `q5s1wjHcS10` twice under Common Area). The old page repeats them too. Remove the repeats.
- [ ] 17. [Independent living application PDF](http://ftj2027.local/wp-content/uploads/2026/12/2026-ftj-independent-living-application.pdf): **user to verify** it is current.
- [ ] 18. [1297](http://ftj2027.local/?page_id=1297&preview=true) Blog: empty as expected. It is set as the Posts page and lists posts once they are published. Check at publish.

## Applied 2026-12-31
- Words, logo and videos (5-8, 16): `review_fixes.json`, applied by `7k_review_fixes.py` (in the `content` run; backups in `data/7k_backup/`).
- Bristol View photo (10): `price-pages/price_sheets.json`.
- Layout, widget label and footer (9, 11-15): `wp-plugins/ftj-sidebar-bridge`. Tested on copies, not on the real previews.

## Follow-ups from the fixes
- [x] 19. (253) 756-6297 stays beside Timm Dowling's name, per the user's replacement lines.
- [x] 20. 1129 worksheet: it has a form placeholder (Gravity form 18), listed in `output/07_placeholders.csv`. Nothing to fix.
- [x] 21. Shelley pages: user gave replacement lines for the 5 kept pages (rows 2-6); rules are in `review_fixes.json`. The awards page stays as written. The other 33 are not kept.
