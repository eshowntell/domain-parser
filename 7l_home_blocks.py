"""
7l_home_blocks.py  --  Build the homepage draft from the design's own block code (homepage/home_design.html,
copied from the staging editor). No AI. Images are uploaded to this site's media library, buttons get links,
and blocks that need plugins this site does not have are swapped for equivalents.

Written to its own draft, /home-blocks; /home and the site's front page are not changed. Dry run unless
--post. An existing /home-blocks page is kept unless --overwrite.
"""
import argparse, mimetypes, os, re, sys

import requests

import config
import embeds
import wp_paths

SLUG, TITLE = "home-blocks", "Franke Tobey Jones"
AUTH = (config.NEW_WP_USERNAME, config.NEW_WP_APP_PASSWORD)
API = config.NEW_SITE_URL.rstrip("/") + "/wp-json/wp/v2/"
DESIGN = os.path.join(config.BASE_DIR, "homepage", "home_design.html")
# the design's images, as saved with the finished page
SAVED = os.environ.get("FTJ_DESIGN_FILES") or os.path.join(
    os.path.expanduser("~"), "Documents", "FrankeTobeyJones", "web_rebuild", "project-repo", "examples-new-theme",
    "Senior Living Community - Retirement Home Tacoma WA_files")
HERO = "Roof-Desk-Slider.jpg"        # stands in for the rotating slider, which needs its own plugin

# button text -> where it goes (the design leaves them empty)
BUTTONS = {"Read more": "/about-us/", "Resident Stories": "/community/meet-our-residents/videos/",
           "Browse all Articles": "/community/blog/"}
LEARN_MORE = ["/availability/", "/community/tours/virtual-tours/", "/living-options/overview/choosing-a-community/"]


def upload(name: str) -> dict:
    """{'id', 'url'} of a design image in the media library; uploaded once, found again by file name."""
    stem = os.path.splitext(name)[0].lower()
    found = requests.get(API + "media", auth=AUTH, params={"search": stem, "per_page": 50}, timeout=120).json()
    for m in found:
        if os.path.splitext(m["source_url"].rsplit("/", 1)[-1])[0].lower() in (stem, stem + "-scaled"):
            return {"id": m["id"], "url": m["source_url"]}
    with open(os.path.join(SAVED, name), "rb") as f:
        data = f.read()
    r = requests.post(API + "media", auth=AUTH, data=data, timeout=180, headers={
        "Content-Disposition": f'attachment; filename="{name}"',
        "Content-Type": mimetypes.guess_type(name)[0] or "application/octet-stream"})
    r.raise_for_status()
    print(f"  uploaded {name}")
    return {"id": r.json()["id"], "url": r.json()["source_url"]}


def design_images(markup: str) -> list:
    """(old address, old id) of every image the design uses."""
    found = {}
    for block in re.finditer(r'<!-- wp:(?:cover|media-text) (\{.*?\}) -->(.*?)<img[^>]*?src="([^"]+)"', markup, flags=re.S):
        m = re.search(r'"(?:id|mediaId)":(\d+)', block[1])
        if m:
            found[block[3]] = int(m[1])
    return list(found.items())


def swap_images(markup: str, images: dict) -> str:
    for (old_url, old_id), new in images.items():
        markup = markup.replace(old_url, new["url"])
        markup = re.sub(rf'"(id|mediaId)":{old_id}\b', rf'"\1":{new["id"]}', markup)
        markup = re.sub(rf"wp-image-{old_id}\b", f'wp-image-{new["id"]}', markup)
    return re.sub(r'"mediaLink":"[^"]*",', "", markup)


def videos(markup: str) -> str:
    """[ill_responsive_video] needs a plugin this site does not have: a normal YouTube embed instead."""
    def embed(m):
        url = m[1].strip()
        return (f'<!-- wp:embed {{"url":"{url}","type":"video","providerNameSlug":"youtube","className":"wp-embed-aspect-16-9 wp-has-aspect-ratio"}} -->\n'
                f'<figure class="wp-block-embed is-type-video is-provider-youtube wp-block-embed-youtube wp-embed-aspect-16-9 wp-has-aspect-ratio">'
                f'<div class="wp-block-embed__wrapper">\n{url}\n</div></figure>\n<!-- /wp:embed -->')
    return re.sub(r"<!-- wp:shortcode -->\s*\[ill_responsive_video\](.*?)\[/ill_responsive_video\]\s*<!-- /wp:shortcode -->",
                  embed, markup, flags=re.S)


def survey(markup: str) -> str:
    """The design pulls the survey from a WPCode snippet; here it is the same widget from the Roobrik table."""
    block, _ = embeds.expand_roobrik("[[FTJ_ROOBRIK|fullwidth_seniorliving]]")
    return re.sub(r"<!-- wp:shortcode -->\s*\[wpcode [^\]]*\]\s*<!-- /wp:shortcode -->", lambda m: block, markup)


def drop_filler(markup: str) -> str:
    """The four identical "asdf" wellness cards are unfinished filler in the design."""
    start = re.search(r'<!-- wp:group [^\n]*rgb\(251,249,241\) 0%,rgb\(255,255,255\) 100%\)"\}', markup)
    end = re.search(r'<!-- wp:group [^\n]*rgb\(251,249,241\) 49%', markup)
    if start and end and ">asdf<" in markup[start.start():end.start()]:
        markup = markup[:start.start()] + markup[end.start():]
    return markup


def links(markup: str) -> str:
    learn = iter(LEARN_MORE)

    def anchor(m):
        attrs = re.sub(r'\s*href="[^"]*"', "", m[1])
        text = m[2].strip()
        url = next(learn, "/") if text == "Learn more" else BUTTONS.get(text)
        return f'<a{attrs} href="{url}">{m[2]}</a>' if url else m[0]
    return re.sub(r'<a(\s[^>]*wp-block-button__link[^>]*)>(.*?)</a>', anchor, markup, flags=re.S)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--post", action="store_true")
    ap.add_argument("--overwrite", action="store_true")
    args = ap.parse_args()

    with open(DESIGN, encoding="utf-8") as f:
        design = f.read()
    there = wp_paths.index().get("/" + SLUG)
    if there and not args.overwrite:
        sys.exit(f"/{SLUG} already exists (ID {there['id']}); use --overwrite to replace it")

    markup = links(drop_filler(design))
    used = design_images(markup)
    missing = [n for n in [u.rsplit("/", 1)[-1] for u, _ in used] + [HERO] if not os.path.exists(os.path.join(SAVED, n))]
    if missing:
        sys.exit(f"images not found in {SAVED}: {missing}")
    if not args.post:
        print(f"would write /{SLUG} with {len(used)} images: {[u.rsplit('/', 1)[-1] for u, _ in used]}. Add --post.")
        return

    images = {(u, i): upload(u.rsplit("/", 1)[-1]) for u, i in used}
    markup = survey(videos(swap_images(markup, images)))
    left = sorted(set(re.findall(r"ftjones2stg[^\"')\s]*|\[(?:ill_|wpcode)[^\]]*\]", markup)))
    if left:
        sys.exit(f"still points at the staging site or a missing plugin: {left}")

    payload = {"title": TITLE, "slug": SLUG, "status": "draft", "template": "templates/tmpl_home.php",
               "content": markup, "featured_media": upload(HERO)["id"],
               "meta": {"slider_or_featured_image": "featured", "_slider_or_featured_image": "field_648a40f8ddcea"}}
    url = API + "pages" + (f"/{there['id']}" if there else "")
    r = requests.post(url, auth=AUTH, json=payload, timeout=180)
    r.raise_for_status()
    print(f"written /{SLUG} (ID {r.json()['id']}), draft")


if __name__ == "__main__":
    main()
