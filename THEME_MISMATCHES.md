# Theme vs pipeline: what no longer matches

Written 2026-12-15 from a read of the code and of the installed theme (`ftj-2026`). Nothing was changed. This is the work list for the
"layout vocabulary" item in `PHASES.md` (phase 2c). Statements about the theme come from its `theme.json`, `functions.php`, templates and the
example pages you supplied; statements about our code come from reading it, not from running a full migration.

## The short version

The page prompts were written for a theme that was going to have custom `ftj-*` classes and its own colors. The theme we got has none of
them. Every layout instruction that relies on those classes does nothing, and several colors the prompts name do not exist. The pipeline
still produces clean text pages (that is what the test page was), but any page type that depends on a special layout is not yet adapted.

## 1. The 17 `ftj-*` classes do not exist in the theme

`6_rewrite_pages.py` lists them as "FTJ CUSTOM CSS CLASSES" and tells the model to add them. `6c_prep_pages.py` assigns them per page type
(`PAGE_TYPE_CONFIG`). `rewrite_utils.py` has a hard-coded `ftj-bio` template. Nothing in the theme styles any of them:

`ftj-cta-banner` `ftj-bg-tan` `ftj-section-heading` `ftj-heading-accent` `ftj-img-text` (and `reverse`) `ftj-bio` (+ `-photo` `-text`
`-name` `-title` `-body`) `ftj-cards-grid` `ftj-card` `ftj-two-col-img` `ftj-video-grid` `ftj-tab-nav` `ftj-content-sidebar` `ftj-section-guide`

(Only `ftj-button-grid` and the `ftj/sidebar-content` block exist, and those are ours.)

## 2. The color classes are wrong

The prompt names: `has-green-dark-color` (#367c2b), `has-green-darker-color` (#2d5a3d), `has-teal-button-color`, `has-orange-button-color`,
`has-tan-light-background-color` (#f9f5e9), `has-grey-light-background-color`.
The theme's palette (`theme.json`) is: `dark_green` #347d25, `light_green` #4cbb40, `lime` #c3d200, `dark_tan` #b4ab7d, `light_tan` #f9f7ea,
`paragraph` #333333, `title` #222222, which WordPress turns into classes like `has-dark-green-color` and `has-light-tan-background-color`.
No teal or orange exists. The hard-coded tan block in `rewrite_utils.py` uses #f9f5e9, close to but not the theme's #f9f7ea.
(We used the right names for the test page by overriding the prompt in its notes. A normal run would use the wrong ones.)

## 3. What the theme actually offers (the vocabulary the prompts should use)

From `theme.json`, `functions.php` and the example pages:
- **Colors** as above.
- **Content width** 1200px. Every Group block gets 120px top and bottom padding unless set otherwise.
- **Group width class** `group-width-max_width`, with an inline `width:90%; max-width:1200px`.
- **Buttons**: core Button with the styles **Arrowed** (`is-style-arrowed`) and **Only arrowed** (`is-style-only-arrowed`).
- **Core blocks that are styled**: Heading, Paragraph, List, Columns, Media & Text, Cover, Separator (`is-style-wide`), Details (as an accordion), Table, Quote.
- **Video wrapper** `ill_video_container` / `ill_responsive_video`.
- **Templates**: Default (70% column plus sidebar), **Full**, **Home**.
- **Sidebar**: the Page Sidebar widget area, plus our `ftj/sidebar-content` block.
- **Theme-only ACF blocks** (`acf-blocks/`: blog-roll, callouts, career, events, highlight, pods, publications, reusables, service, testimonial). These
  need **ACF Pro**, which the beta site does not have, so the pipeline cannot use them yet.
- Not confirmed: whether the theme styles a floated image class (`figure.img`) used in its blog example.

## 4. Page types in `6c_prep_pages.py`, one by one

| Type | What the prep step tells the rewrite | Mismatch / decision |
|---|---|---|
| living-option | `ftj-content-sidebar`, `ftj-section-guide`, `ftj-cta-banner`, `ftj-img-text`; "if pricing is mentioned **preserve it exactly**" | Classes missing. **The pricing instruction contradicts the money plan** (replace prices with pricing-page buttons). The default template already has the sidebar |
| pricing | "Preserve all pricing figures and ranges exactly", wp:table | **Contradicts the money plan** unless these pages are the place prices live. The eight `/pricing/...` pages need an explicit decision |
| team | custom HTML `ftj-bio` cards (photo, name, title, body) | Classes missing, so bios come out as unstyled HTML. Options: core Media & Text or Columns, or the theme's ACF blocks once Pro is installed |
| faq | `wp:details` | **Matches**: the theme styles Details as an accordion |
| quiz | "static informational page" plus a `QUIZ PLACEHOLDER` comment | **Outdated.** The Roobrik table covers these pages (e.g. `is-it-time-to-downsize`, `is-it-still-safe-for-your-loved-one-to-drive` are in it with full-width widgets). They should embed the survey, not a placeholder |
| contact | address and phone **hard-coded in the prompt**; `<!-- FORM PLACEHOLDER -->` | Conflicts with the planned phone-number replacement; forms need a decision (the form plugin on staging is not confirmed) |
| community | `ftj-img-text`, `ftj-section-heading`, `ftj-cards-grid` | Classes missing; use Columns / Media & Text |
| hero / skip-homepage | homepage is **skipped** by the rewrite | The Home template is built from the theme's ACF fields (Pro); the homepage is a manual job, not a pipeline one |
| list, generic | `ftj-section-heading`, `ftj-heading-accent`, `ftj-bg-tan`, wp:list/columns | Classes missing |
| skip-timeline, skip-blog-home | skipped | Fine. (11 timeline posts could not be scanned for Roobrik) |

`6c_prep_pages.py` can also load the theme's `additional_css.txt`, `theme.json`, `style.css` and `functions.php` from `data/` as "theme context" for the prompt (cut to
3,000 characters). Those files are not in `data/`, and a truncated CSS dump is a poor substitute for a short, written vocabulary.

## 5. Headings

- The prompt says "use H2 for the first section heading only; H3 for all the rest". That is an old workaround for a hierarchy that no longer applies. Sections should be H2 and sub-points H3.
- `ai_enhance_pages.py` adds an **H1** question and a short answer paragraph (class `ai-summary`, which the theme does not style). The theme already prints the page title as the H1, so the page ends up with two. The pipeline flags this (the double-H1 gate in `ai_enhance_pages.py` and `upload_pages.py`, controlled by `THEME_RENDERS_TITLE_H1 = True`) but does not fix it. See the H1 discussion in the sessions' notes and below.

## 6. Other scripts

- **Blogs** (`6_rewrite.py`, `6c_combine.py`): their prompts use only core blocks and no `ftj-*` classes, so they are closer to correct. They share the heading rule above. The theme's post template is the 70% column with a sidebar (categories, archives); the images-floated-right style in the example post is not handled.
- **PDF pages** (`6d_pdf_pages.py`): uses core blocks and a file block, no theme classes. Needs the image-placeholder block (designed, not built).
- **Schema** (`inject_schema.py`): assigns schema types from lists of old page slugs. When paths change in the remap, check that the lists still match.
- **`6b_media.py`**: not theme related.

## 7. What I would do (not started)

1. **One vocabulary file** (e.g. `theme_vocab.py`): the palette class names, block styles, group width class, template names, and a short layout recipe per page type. Written once, imported by the prompts and by `6c_prep_pages.py`. Replaces the 17 classes and the wrong colors everywhere.
2. **Rewrite `PAGE_TYPE_CONFIG`** against that vocabulary, with explicit decisions for the types in the table above.
3. **Fix the heading rule**, and apply the H1 decision below to `ai_enhance_pages.py`.
4. **Resolve the pricing conflict** in the living-option and pricing types, using the money plan.
5. **Replace the quiz placeholder** with the Roobrik full-width embed.
6. **Test each page type** on 2 or 3 real pages before the rehearsal.

## `ai_enhance_pages.py`: what it does today (read 2026-12-15)

For each page JSON in `data/06_pages/` it asks the LLM (task `enhance`, DeepSeek in `config.LLM_TASKS`) for **two blocks** and puts them **before** the page content, saving to `data/06_pages_ai/`:
1. an **H1** question under 12 words (patterns: "What is [option] at Franke Tobey Jones?" for living options, "What is [place] near Franke Tobey Jones?" for locations, the most common question for FAQs);
2. a paragraph (`className: ai-summary`), 2 to 3 sentences, under 60 words, answering it, not starting with "Franke Tobey Jones".

It skips contact, form, payment and thank-you pages, slugs ending in thank-you / payment / rsvp / sign-up / registration / sitemap / test-, and pages under 80 words (copied unchanged, marked `ai_enhanced: false`). It checks only that the reply contains a heading and a paragraph. It records the model, counts H1s and prints the double-H1 warning, but does not fix it. One LLM call per page.

Problems found on reading it against the test page:
- **Two H1s** with the theme's title H1 (known).
- **The input is polluted.** It sends the first 3,000 characters of the page with tags stripped, but script text survives. On the test page the model would see `rbWidget_sidebar_seniorliving.Show(...)`, then the sidebar button labels ("Lillian Pratt Apt. 334"...), then the body. Sidebar blocks and embeds should be removed first.
- **It repeats the page's own intro.** The rewrite already opens with an intro paragraph, so the summary says the same thing again.
- **The question never sees the page title.** It guesses from content, so questions may drift from the title that search results will show.
- **Formulaic.** The patterns give many pages the same shape ("What is ... at Franke Tobey Jones?").
- **Checks and leftovers.** The format check is loose. `ai-summary` has no styling in the theme (renders as a normal paragraph). `MODEL` is set to an old Claude model name that is no longer used, and the script exits if `ANTHROPIC_API_KEY` is missing even though the task runs on DeepSeek (the key is set here, so it passes).
- **It runs after the money edits,** so prices cannot come back through it, but it could repeat a phone number from the text.

## Decisions (updated 2026-12-15)

**Built 2026-12-15:** the H1 plan (title stays the one H1; the AI question is an H2 with a short answer under it), `theme_vocab.py` (the colors, block styles and layout notes now come from the theme), `theme_lint.py` (the check), `ai_enhance_pages.py` rewritten (H2, cleaner input, no prices, no copied intro), the four prompts' heading rule, and `PAGE_TYPE_CONFIG` (no `ftj-*` classes, no prices, quiz = Roobrik, contact keeps source phone/address). Not yet built: bio-card pattern, Roobrik full-width stays in body, phone fixer, homepage.

Made by you:
- **`ftj-*` classes:** drop them. Do not carry them forward. (Our own `ftj-button-grid` and the `ftj/sidebar-content` block stay.)
- **Colors:** use the theme's palette; keep the old extra colors on file in the vocabulary as reserves that the prompts do **not** offer to the model.
- **Pricing:** the new plan overrules the old prompts. **No prices anywhere** in rewritten pages (living-option and pricing pages included); each is replaced by the send-to-pricing-page button. The pricing pages themselves come later.
- **Phone numbers and address:** not hard-coded in prompts. The phone fixer (replacement rule) has to work. Needs the new numbers.
- **Quiz pages:** embed the Roobrik survey, not a placeholder. (Not yet handled: the full-width widgets must stay in the page body, but today every survey is moved to the sidebar.)
- **Team bios:** build a bio card component (the live page is /about-us/our-team/management/). Best home: a block pattern plus small CSS in our plugin, not the agency's theme.
- **Homepage:** we build it, by hand, in the Home template. See `PHASES.md`.

Still open:
- Forms: which plugin handles them on the new site.
- How to guarantee the pages stay matched to the theme: proposed as a "theme lint" check (see the session notes): an allow-list read from the theme itself, and a check after every rewrite that flags any unknown class, color or block.
