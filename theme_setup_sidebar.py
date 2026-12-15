"""
theme_setup_sidebar.py  --  Put the agency's two Page Sidebar boxes on the beta site.

The 2026 theme's pages show a right-hand sidebar (widget area "page-sidebar"). On the agency's staging
site it holds two block widgets: a green "Reach out" box (leafy-vine background) and a tan newsletter box.
They live in the staging database, not in the theme, so they are rebuilt here from the staging page's HTML
(captured 2026-12-15) and posted to NEW_SITE_URL.

  python theme_setup_sidebar.py            # upload the background image, move default widgets out, add both boxes
  python theme_setup_sidebar.py --dry-run  # show what it would do

Safe to re-run: it skips if a "Reach out" widget is already in the sidebar. The WordPress default widgets
(Search / Recent Posts / Comments) are moved to "Inactive widgets", not deleted.

Links: staging's two buttons have NO link target. CONTACT_HREF below is a best guess (the site's Contact menu
item); SUBSCRIBE_HREF is the old site's newsletter sign-up page.
"""

import argparse
import os
import sys

import requests

import config

SIDEBAR = "page-sidebar"
IMAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "theme-assets", "leafy-vine-pattern.png")
CONTACT_HREF = "/contact/request-info/"
SUBSCRIBE_HREF = "/contact/sign-up-for-updates/"   # staging has no link; this is the old site's newsletter sign-up page

GREEN = "linear-gradient(135deg,rgb(52,125,37) 0%,rgb(118,163,35) 100%)"
OVERLAY = "linear-gradient(180deg,rgba(52,125,37,0.98) 0%,rgba(119,164,35,0.88) 100%)"


def button(text: str, href: str) -> str:
    h = f' href="{href}"' if href else ""
    return ('<!-- wp:buttons -->\n<div class="wp-block-buttons"><!-- wp:button -->\n<div class="wp-block-button">'
            f'<a class="wp-block-button__link wp-element-button"{h}>{text}</a></div>\n<!-- /wp:button --></div>\n<!-- /wp:buttons -->')


def green_box(img_url: str, img_id: int) -> str:
    return f'''<!-- wp:group {{"style":{{"border":{{"radius":"20px"}},"spacing":{{"padding":{{"top":"0px","right":"0px","bottom":"0px","left":"0px"}},"margin":{{"top":"0px","bottom":"0px"}}}},"color":{{"gradient":"{GREEN}"}}}},"layout":{{"type":"default"}}}} -->
<div class="wp-block-group has-background" style="border-radius:20px;margin-top:0px;margin-bottom:0px;padding:0px;background:{GREEN};width:100%;max-width:100%"><!-- wp:cover {{"url":"{img_url}","id":{img_id},"dimRatio":100,"customGradient":"{OVERLAY}","minHeight":50,"contentPosition":"top center","style":{{"spacing":{{"padding":{{"top":"30px","right":"30px","bottom":"30px","left":"30px"}}}}}}}} -->
<div class="wp-block-cover has-custom-content-position is-position-top-center" style="padding:30px;min-height:50px"><span aria-hidden="true" class="wp-block-cover__background has-background-dim-100 has-background-dim wp-block-cover__gradient-background has-background-gradient" style="background:{OVERLAY}"></span><img class="wp-block-cover__image-background wp-image-{img_id}" alt="" src="{img_url}" data-object-fit="cover"/><div class="wp-block-cover__inner-container"><!-- wp:separator {{"className":"is-style-wide","style":{{"spacing":{{"margin":{{"top":"10px","bottom":"40px"}}}},"color":{{"background":"#faf8ef66"}}}}}} -->
<hr class="wp-block-separator has-text-color has-alpha-channel-opacity has-background is-style-wide" style="margin-top:10px;margin-bottom:40px;background-color:#faf8ef66;color:#faf8ef66"/>
<!-- /wp:separator -->

<!-- wp:paragraph {{"textColor":"lime","style":{{"typography":{{"textTransform":"uppercase"}}}}}} -->
<p class="has-lime-color has-text-color" style="text-transform:uppercase"><strong>Reach out</strong></p>
<!-- /wp:paragraph -->

<!-- wp:heading {{"level":4}} -->
<h4 class="wp-block-heading">Join our wonderful community today!</h4>
<!-- /wp:heading -->

{button("Contact Us", CONTACT_HREF)}</div></div>
<!-- /wp:cover --></div>
<!-- /wp:group -->'''


def tan_box() -> str:
    """Tan newsletter box. The envelope icon sits in front of the Subscribe button (one row, centered), and the
    old empty space above the heading is gone (the agency's original stacked icon > 40px padding > heading)."""
    return f'''<!-- wp:group {{"backgroundColor":"light-tan","style":{{"border":{{"radius":"20px"}},"spacing":{{"padding":{{"top":"30px","right":"30px","bottom":"30px","left":"30px"}},"margin":{{"top":"30px","bottom":"30px"}}}}}},"layout":{{"type":"default"}}}} -->
<div class="wp-block-group has-light-tan-background-color has-background" style="border-radius:20px;margin-top:30px;margin-bottom:30px;padding:30px;width:100%;max-width:100%"><!-- wp:separator {{"className":"is-style-wide","style":{{"spacing":{{"margin":{{"top":"10px","bottom":"20px"}}}}}}}} -->
<hr class="wp-block-separator has-alpha-channel-opacity is-style-wide" style="margin-top:10px;margin-bottom:20px"/>
<!-- /wp:separator -->

<!-- wp:heading {{"level":4}} -->
<h4 class="wp-block-heading">Sign up for updates and our monthly e-newsletter</h4>
<!-- /wp:heading -->

<!-- wp:group {{"style":{{"spacing":{{"padding":{{"top":"0","right":"0","bottom":"0","left":"0"}},"blockGap":"16px"}}}},"layout":{{"type":"flex","flexWrap":"nowrap","verticalAlignment":"center"}}}} -->
<div class="wp-block-group" style="padding:0"><!-- wp:html -->
<i class="fa-solid fa-envelope" style="font-size: 30px; color: #347d25"></i>
<!-- /wp:html -->

{button("Subscribe", SUBSCRIBE_HREF)}</div>
<!-- /wp:group --></div>
<!-- /wp:group -->'''


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--refresh-tan", action="store_true",
                    help="rewrite the tan newsletter box already in the sidebar with the current tan_box() layout")
    args = ap.parse_args()

    base = config.NEW_SITE_URL.rstrip("/")
    auth = (config.NEW_WP_USERNAME, config.NEW_WP_APP_PASSWORD)
    api = f"{base}/wp-json/wp/v2"

    ws = requests.get(f"{api}/widgets", params={"per_page": 100}, auth=auth, timeout=30)
    ws.raise_for_status()
    ws = ws.json()
    in_bar = [w for w in ws if w["sidebar"] == SIDEBAR]
    if args.refresh_tan:
        tan = [w for w in in_bar if "e-newsletter" in str(w.get("instance", {})) or "e-newsletter" in (w.get("rendered") or "")]
        if not tan:
            print("No tan newsletter widget found in the Page Sidebar.")
            return 1
        r = requests.put(f"{api}/widgets/{tan[0]['id']}", auth=auth, timeout=30,
                         json={"instance": {"raw": {"content": tan_box()}}})
        print("tan box refreshed:", tan[0]["id"], r.status_code)
        return 0 if r.ok else 1
    if any("Reach out" in (w.get("rendered") or "") or "Reach out" in str(w.get("instance", {})) for w in in_bar):
        print("A 'Reach out' widget is already in the Page Sidebar - nothing to do.")
        return 0
    print(f"Page Sidebar has {len(in_bar)} widget(s): {[w['id'] for w in in_bar]} -> will move to Inactive")
    if args.dry_run:
        print("dry run: would upload", IMAGE, "and add the green and tan boxes")
        return 0

    with open(IMAGE, "rb") as f:
        up = requests.post(f"{api}/media", data=f.read(), auth=auth, timeout=60, headers={
            "Content-Disposition": 'attachment; filename="leafy-vine-pattern.png"', "Content-Type": "image/png"})
    up.raise_for_status()
    img = up.json()
    print("image uploaded:", img["id"], img["source_url"])

    for w in in_bar:
        r = requests.put(f"{api}/widgets/{w['id']}", json={"sidebar": "wp_inactive_widgets"}, auth=auth, timeout=30)
        print("  moved", w["id"], r.status_code)

    for name, html_ in (("green", green_box(img["source_url"], img["id"])), ("tan", tan_box())):
        r = requests.post(f"{api}/widgets", auth=auth, timeout=30, json={
            "id_base": "block", "sidebar": SIDEBAR, "instance": {"raw": {"content": html_}}})
        print(f"  added {name} box:", r.status_code, r.json().get("id") if r.ok else r.text[:200])
        # WordPress parks a freshly created block widget in "Inactive widgets": move it into the sidebar
        if r.ok and r.json().get("sidebar") != SIDEBAR:
            m = requests.put(f"{api}/widgets/{r.json()['id']}", json={"sidebar": SIDEBAR}, auth=auth, timeout=30)
            print(f"    moved into {SIDEBAR}:", m.status_code)
    return 0


if __name__ == "__main__":
    sys.exit(main())
