# FTJ Sidebar Bridge

A small WordPress plugin for the Franke Tobey Jones 2026 theme (IlluminAge base theme).

## What it does
Adds one block, **Sidebar content** (`ftj/sidebar-content`). Anything placed inside it (buttons, an HTML embed,
headings, lists, images) is **not** shown where the block sits in the page. It is printed in the theme's
right-hand **Page Sidebar** instead, as a normal sidebar box.

The theme only prints the Page Sidebar from its own `sidebar.php` (global widgets plus an ACF Pro "Custom
Sidebar" repeater), so a block in the page content cannot reach that column by itself. This plugin hooks
WordPress's `dynamic_sidebar_before` / `dynamic_sidebar_after` actions for the `page-sidebar` area. The theme's
files are not touched.

## Position (block setting "Where in the sidebar")
| Value    | Where it appears |
|----------|------------------|
| `top`    | above the theme's global sidebar boxes (default) |
| `bottom` | below the global boxes |
| `last`   | the very last thing in the sidebar (below `bottom`) |
| `below`  | not in the sidebar: full width under the content + sidebar row, before the footer (the photo album) |

Several blocks on a page are printed in the order they appear in the page, within each position.

## How the migration uses it
The page rewrite (`6_rewrite_pages.py`, `sidebar_layout.py` in the migration repo) wraps these in sidebar blocks:
the Roobrik survey and the page's button group (top), "Additional Resources" (bottom) and the
Best-in-Senior-Living badge (last). All "Schedule a Tour" buttons are gathered into the sidebar button group.

## Notes
* Only the default page template prints the Page Sidebar. A page on the theme's "Full" template shows nothing for
  these blocks.
* If the plugin is deactivated, WordPress shows the blocks' contents in the page body instead of the sidebar.
* This overlaps with the theme's ACF Pro Custom Sidebar field. The two can be used together: this plugin's boxes
  print first or last, the ACF rows keep working as the theme intends.

## Page flow (automatic, measured in the browser, desktop layout only)
1. **Under a short sidebar:** content that would start below the bottom of the sidebar moves into a full-width block
   under the content + sidebar row, so a short sidebar leaves no empty column. Nothing needs marking. A list that runs past the sidebar is split: the first items stay beside it and the rest continue full width (numbering carries on).
2. **Side by side:** wherever no sidebar sits beside the text (that full-width block, a page without a sidebar, the
   theme's Full template), a lone image directly above or below a text section is placed beside it (text then
   image = image on the right; image then text = image on the left). Small screens stack as before.

Disable with `add_filter( 'ftj_sidebar_bridge_flow_below', '__return_false' );` and
`add_filter( 'ftj_sidebar_bridge_side_by_side', '__return_false' );`.

